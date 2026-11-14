"""Start the managed search node and keep the public index usable behind SQLite."""

import logging
import os
import signal
import sqlite3
import subprocess
from threading import Thread
from time import monotonic

from .data_lifecycle import blocked
from .ingest.pilot import exclusive_run
from .opensearch_index import DEFAULT_URL, OpenSearchError, lock_path, rebuild, sync_batch
from .runtime import project_root
from .store import connect

LOGGER = logging.getLogger(__name__)
PROBE_INTERVAL = 30


class SearchWorker:
    """Prepare OpenSearch after HTTP is bound, then replay durable changes."""

    def __init__(self, database, node, stop_event):
        self.database = database
        self.node = node
        self.stop_event = stop_event
        self.next_check = 0

    def start(self):
        """Start one search worker and return its thread for service shutdown."""
        thread = Thread(target=self.loop, name="opensearch-sync", daemon=True)
        thread.start()
        return thread

    def start_local_node(self):
        """Reuse the standalone launcher and cancel its children on shutdown."""
        with subprocess.Popen(
            ["bash", str(project_root() / "scripts/opensearch-local.sh"), "start", "--background"],
            start_new_session=True,
        ) as process:
            deadline = monotonic() + 600  # The first Docker image download can be slow.
            while process.poll() is None:
                if self.stop_event.wait(0.25) or monotonic() >= deadline:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                        process.wait(timeout=2)
                    except ProcessLookupError:
                        pass
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    raise OpenSearchError("OpenSearch启动已停止或超时")
            if process.returncode:
                raise OpenSearchError("无法启动本机OpenSearch，请检查Docker状态")

    def check_node(self):
        """Identify the node before sending metadata. A custom address is operator-managed."""
        try:
            info = self.node.request("/", timeout=2)
        except OpenSearchError:
            if self.node.url != DEFAULT_URL:
                raise
            self.start_local_node()
            info = self.node.request("/", timeout=2)
        version = info.get("version")
        if not isinstance(version, dict) or version.get("distribution") != "opensearch":
            raise OpenSearchError("搜索端口未返回OpenSearch节点信息")

    def step(self):
        """Periodically repair missing generations; otherwise replay a bounded write batch."""
        if monotonic() >= self.next_check:
            with connect(self.database) as db:
                if blocked(db):
                    return 0
            self.check_node()
            result = rebuild(
                self.database, self.node, only_if_missing=True, stop_event=self.stop_event,
                progress=lambda count: LOGGER.warning("OpenSearch已索引%s篇论文，页面可继续使用。", count),
            )
            if result:
                LOGGER.warning("OpenSearch索引已就绪，共%s篇论文。", result["papers"])
            elif self.next_check == 0:
                LOGGER.info("复用现有OpenSearch索引。")
            self.next_check = monotonic() + PROBE_INTERVAL
        with exclusive_run(lock_path(self.database)):
            return sync_batch(self.database, self.node)

    def loop(self):
        """Leave search in SQLite while Docker, the node or the index recovers."""
        previous_error = None
        while not self.stop_event.is_set():
            try:
                count = self.step()
            except (RuntimeError, ValueError, sqlite3.Error, OSError) as error:
                if self.stop_event.is_set():
                    return
                message = str(error)
                if message != previous_error:
                    LOGGER.warning("OpenSearch暂缓，将自动重试：%s", message)
                    previous_error = message
                # A write failure can indicate that the active index just disappeared.
                self.next_check = 0
                self.stop_event.wait(15)
                continue
            previous_error = None
            if not count:
                self.stop_event.wait(2)
