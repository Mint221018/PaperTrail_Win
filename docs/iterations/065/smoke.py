"""Isolated local NameNode/DataNode and real production topic-worker smoke test."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
from xml.etree.ElementTree import Element, SubElement, ElementTree

from papertrail import admin_store, auth, collection_repository
from papertrail.runtime import hdfs_executable, project_root
from papertrail.store import connect
from papertrail.topic_materials import is_project_work_order
from papertrail.topic_semantic import SEMANTIC_ALGORITHM
from papertrail.topic_service import TopicService
from papertrail.topic_worker import TopicWorker


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def conf(path, properties):
    root = Element("configuration")
    for k, v in properties.items():
        prop = SubElement(root, "property")
        SubElement(prop, "name").text = k
        SubElement(prop, "value").text = v
    ElementTree(root).write(path, encoding="utf-8")


def run(corpus, destination):
    original = project_root()
    # Resolve these settings before changing the isolated application's root.
    for key in ("PAPERTRAIL_TOPIC_ENCODER_PYTHON", "PAPERTRAIL_TOPIC_MODEL_CACHE"):
        value = Path(os.environ[key]).expanduser()
        if not value.is_absolute():
            os.environ[key] = str(original / value)
    hdfs = hdfs_executable()
    with TemporaryDirectory(prefix="papertrail-semantic-e2e-") as temporary, ExitStack() as stack:
        root = Path(temporary)
        config = root / "config"
        config.mkdir()
        app = root / "验收 项目"
        app.mkdir()
        url = f"hdfs://127.0.0.1:{free_port()}"
        conf(config / "core-site.xml", {"fs.defaultFS": url})
        conf(config / "hdfs-site.xml", {
            "dfs.namenode.name.dir": (root / "name").as_uri(),
            "dfs.datanode.data.dir": (root / "data").as_uri(),
            "dfs.namenode.http-address": "127.0.0.1:0",
            "dfs.datanode.address": "127.0.0.1:0",
            "dfs.datanode.ipc.address": "127.0.0.1:0",
            "dfs.datanode.http.address": "127.0.0.1:0",
            "dfs.datanode.hostname": "127.0.0.1",
            "dfs.client.use.datanode.hostname": "true",
            "dfs.replication": "1",
            "dfs.namenode.safemode.min.datanodes": "1",
            "dfs.namenode.safemode.extension": "0",
        })
        os.environ.update(PAPERTRAIL_PROJECT_ROOT=str(app), HADOOP_CONF_DIR=str(config),
                          PAPERTRAIL_HDFS_ROOT=url+"/isolated-topic-smoke", HADOOP_HEAPSIZE_MAX="512")
        # Format only the fresh, explicitly configured temp NameNode.
        with (root / "format.log").open("w") as log:
            subprocess.run([hdfs, "namenode", "-format", "-nonInteractive"],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)

        def stop(process):
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)

        for service in ("namenode", "datanode"):
            log = stack.enter_context((root / f"{service}.log").open("w"))
            process = subprocess.Popen([hdfs, service], stdout=log, stderr=subprocess.STDOUT)
            stack.callback(stop, process)
        for _ in range(20):
            probe = subprocess.run([hdfs, "dfsadmin", "-safemode", "get"],
                                   capture_output=True, text=True, timeout=10)
            if probe.returncode == 0 and "Safe mode is OFF" in probe.stdout:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Temporary HDFS failed to start")

        normal, orders = [], []
        with corpus.open() as stream:
            for line in stream:
                row = json.loads(line)
                if is_project_work_order(row["title"],row.get("abstract")):
                    if len(orders) < 2:
                        orders.append(row)
                elif len(normal) < 298:
                    normal.append(row)
                if len(normal) == 298 and len(orders) == 2:
                    break
        assert len(normal) == 298 and len(orders) == 2
        db_path = app / "data/app/library.db"
        with connect(db_path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            collection_repository.initialize(db)
            admin = auth.create_account(db,"semantic065","test-semantic-065",role="admin")
            user = auth.create_account(db,"reader065","test-reader-065")
            for row in normal + orders:
                db.execute("INSERT INTO papers(paper_id,title,year,authors,abstract,topic,source_record_id) VALUES(?,?,?,?,?,?,?)",
                           (row["paper_id"],row["title"],row["year"],"[]",
                            row.get("abstract"),row["source_topic"],"https://example.org/"+row["paper_id"]))
            service = TopicService(db,admin)
            assert service.settings()["semantic_topics_available"]
            job = service.create(dict(name="真实语义主题验收",k=6,algorithm=SEMANTIC_ALGORITHM,
                                      year_from=2026,year_to=2026,sample_size=300,
                                      request_token="semantic-065-generate"))
        worker = TopicWorker(db_path)
        assert worker.step() and worker.step()
        with connect(db_path) as db:
            service = TopicService(db,admin)
            detail = service.detail(job["id"])
            if detail["job"]["state"] != "ready":
                logs = list((app / "data/analysis").glob("*/*/attempt-*/spark.log"))
                if logs:
                    destination.with_suffix(".log").write_bytes(logs[-1].read_bytes())
                raise AssertionError(detail["job"]["error"])
            report = detail["job"]["report"]
            assert report["algorithm"] == SEMANTIC_ALGORITHM
            assert report["usable_count"] == 298 and report["excluded_work_orders"] == 2
            assert len(detail["topics"]) == 6
            assert sum(topic["member_count"] for topic in detail["topics"]) == 298
            service.publish(dict(id=job["id"],expected_revision=detail["series"]["revision"],
                                 action="publish",request_token="semantic-065-publish",
                                 review_note="隔离验证核对了主题成员、代表论文和年度统计"))
        with connect(db_path) as db:
            service = TopicService(db,user)
            topics = detail["topics"]
            first = service.members(job["series_id"],job["id"],topics[0]["topic_no"])
            assert first["total"] == topics[0]["member_count"]
            assert first["items"]
        destination.write_text(json.dumps(dict(
            ready=True, test_only_published=True, user_members_read=True,
            input_count=300, usable_count=298, excluded_work_orders=2,
            actual_groups=report["k_actual"], annual=report["annual"]["years"],
            encoder=report["encoder"], spark=report["spark_version"],
            temporary_hdfs=True, local_path_has_spaces_and_chinese=True,
        ), ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    import sys
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
