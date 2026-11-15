"""Startup routing and recovery, using a small temporary SQLite library."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from papertrail import admin_store, auth
from papertrail.opensearch_index import DEFAULT_URL, SCHEMA, OpenSearchError, configured, initialize, rebuild
from papertrail.opensearch_worker import SearchWorker
from papertrail.store import connect


class StartupTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.database = Path(root.name) / "test.db"
        with connect(self.database) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            initialize(db)
        self.node = Mock(url=DEFAULT_URL)
        self.stop = Event()
        self.worker = SearchWorker(self.database, self.node, self.stop)

    def test_default_can_be_overridden_or_disabled(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(configured().url, DEFAULT_URL)
            with patch.dict("os.environ", {"PAPERTRAIL_OPENSEARCH_URL": "http://127.0.0.1:19999"}):
                self.assertEqual(configured().url, "http://127.0.0.1:19999")
            with patch.dict("os.environ", {"PAPERTRAIL_OPENSEARCH_ENABLED": "0"}):
                self.assertIsNone(configured())

    def test_start_only_the_managed_node_when_unreachable(self):
        distribution = {"version": {"distribution": "opensearch"}}
        self.node.request.side_effect = [OpenSearchError("offline"), distribution]
        with patch.object(self.worker, "start_local_node") as start:
            self.worker.check_node()
            start.assert_called_once()
            self.node.url = "http://127.0.0.1:19999"
            self.node.request.side_effect = OpenSearchError("offline")
            with self.assertRaises(OpenSearchError):
                self.worker.check_node()
            self.assertEqual(start.call_count, 1)

    def test_verified_current_generation_skips_rebuild(self):
        with connect(self.database) as db:
            db.execute("UPDATE os_index_state SET active='existing',schema_version=?", (SCHEMA,))
        self.node.exists.return_value = True
        self.assertIsNone(rebuild(self.database, self.node, only_if_missing=True))
        self.node.exists.assert_called_once_with("/existing")
        self.node.request.assert_not_called()

    def test_missing_generation_is_rebuilt_and_activated(self):
        with connect(self.database) as db:
            db.execute("UPDATE os_index_state SET active='missing',schema_version=?", (SCHEMA,))
        self.node.exists.return_value = False

        def reply(path, *args, **kwargs):
            if path.endswith("/_refresh"):
                return {"_shards": {"failed": 0}}
            if path.endswith("/_count"):
                return {"count": 0}
            return {}

        self.node.request.side_effect = reply
        result = rebuild(self.database, self.node, only_if_missing=True, stop_event=self.stop)
        self.assertEqual(result["papers"], 0)
        with connect(self.database) as db:
            self.assertEqual(db.execute("SELECT active FROM os_index_state WHERE id=1").fetchone()[0], result["index"])
        self.node.exists.assert_called_once_with("/missing")

    def test_stop_before_rebuild_does_not_call_node(self):
        self.stop.set()
        with self.assertRaises(InterruptedError):
            rebuild(self.database, self.node, only_if_missing=True, stop_event=self.stop)
        self.node.request.assert_not_called()
