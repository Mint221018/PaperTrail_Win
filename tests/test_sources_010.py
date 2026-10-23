"""新来源验收：独立发现、发布失败恢复、精确DOI与完整原始引文，全部隔离无网络。"""

import io, json, tempfile, unittest
from contextlib import ExitStack
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from papertrail import auth, admin_store, discovery, enrichment_ops, crossref
from papertrail.store import connect
from papertrail.source_budget import DeferredRequest


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class SourcesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.db = self.root / "app.db"
        self.pid = "a" * 64
        self.patches = [
            patch("papertrail.discovery.project_root", return_value=self.root),
            patch("papertrail.crossref.project_root", return_value=self.root),
        ]
        for p in self.patches:
            p.start()
        with connect(self.db) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            enrichment_ops.initialize(db)
            db.execute(
                "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    self.pid,
                    "Machine learning example",
                    2025,
                    None,
                    "10.1000/example",
                    "[]",
                    None,
                    None,
                    None,
                    "https://openalex.org/W1",
                ),
            )

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.temp.cleanup()

    def test_crossref_originals_include_missing_doi_and_no_fake_titles(self):
        class Client:
            def open(client, url):
                return Response(
                    json.dumps(
                        {
                            "status": "ok",
                            "message": {
                                "DOI": "10.1000/example",
                                "title": ["Machine learning example"],
                                "abstract": "<jats:p>Text</jats:p>",
                                "reference": [
                                    {"unstructured": "Doe 2020, A useful reference"},
                                    {
                                        "article-title": "Other reference",
                                        "DOI": "10.1000/other",
                                    },
                                ],
                            },
                        }
                    ).encode()
                )

        result = crossref.supplement(self.db, self.pid, Client())
        self.assertEqual(result["state"], "complete")
        with connect(self.db) as db:
            page = crossref.reference_page(db, self.pid, 0, 1)
            self.assertEqual(page["total"], 2)
            self.assertIn("Doe", page["items"][0]["description"])
            self.assertEqual(
                crossref.reference_page(db, self.pid, 1, 1)["items"][0]["title"],
                "Other reference",
            )
            self.assertEqual(
                db.execute("SELECT abstract FROM papers").fetchone()[0], "Text"
            )
        crossref.supplement(self.db, self.pid, Client())
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM crossref_references").fetchone()[0], 2
            )

    def test_wrong_doi_and_wrong_title_do_not_attach_references(self):
        class Client:
            def open(client, url):
                return Response(
                    json.dumps(
                        {"status": "ok", "message": {"DOI": "10.1000/wrong"}}
                    ).encode()
                )

        with self.assertRaises(ValueError):
            crossref.supplement(self.db, self.pid, Client())

        class WrongTitle:
            def open(client, url):
                return Response(
                    json.dumps(
                        {
                            "status": "ok",
                            "message": {
                                "DOI": "10.1000/example",
                                "title": ["Unrelated space biology"],
                                "reference": [{}],
                            },
                        }
                    ).encode()
                )

        self.assertEqual(
            crossref.supplement(self.db, self.pid, WrongTitle())["state"],
            "needs_review",
        )
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_references").fetchone()[0], 0
            )

    def test_waiting_is_not_saved_as_empty_references(self):
        class Limited:
            def open(client, url):
                raise DeferredRequest("等待来源", 9999999999, "waiting_source")

        with self.assertRaises(DeferredRequest):
            crossref.supplement(self.db, self.pid, Limited())

    def test_snapshot_frozen_scope_pause_and_publish_retry(self):
        folder = self.root / "data/derived/dblp/fixture"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(
            json.dumps({"status": "complete", "records": 3})
        )
        (folder / "records.jsonl").write_text(
            "".join(
                json.dumps(
                    {
                        "title": t,
                        "venue": "Venue",
                        "source_record_id": "https://dblp.org/rec/" + str(i),
                    }
                )
                + "\n"
                for i, t in enumerate(
                    ("Machine learning one", "Other work", "Machine learning two")
                )
            )
        )
        with connect(self.db) as db:
            job = discovery.enqueue(
                db,
                None,
                {
                    "query": "machine learning",
                    "snapshot": "fixture",
                    "limit": 2,
                    "sources": [],
                },
            )
            self.assertEqual(
                discovery.enqueue(
                    db,
                    None,
                    {
                        "query": "machine learning",
                        "snapshot": "fixture",
                        "limit": 2,
                        "sources": [],
                    },
                )["id"],
                job["id"],
            )
        calls = []

        def publish(database, job):
            calls.append(job["offset"])
            if len(calls) == 1:
                raise OSError("isolated failure")
            return {"batch": "fixture"}

        worker = discovery.DiscoveryWorker(self.db, publisher=publish)
        worker.step()
        worker.step()
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT state FROM discovery_jobs").fetchone()[0], "failed"
            )
            discovery.control(db, job["id"], "resume")
        worker.step()
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT state FROM discovery_jobs").fetchone()[0], "complete"
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM discovery_pages").fetchone()[0], 1
            )
        self.assertEqual(calls, [3, 3])

    def test_api_invalid_empty_page_cannot_complete(self):
        with connect(self.db) as db:
            discovery.enqueue(
                db,
                None,
                {
                    "query": "machine learning",
                    "mode": "api",
                    "limit": 10,
                    "sources": [],
                },
            )

        class Client:
            def open(client, url):
                return Response(
                    json.dumps(
                        {
                            "result": {
                                "hits": {
                                    "@total": "10",
                                    "@sent": "0",
                                    "@first": "0",
                                    "hit": [],
                                }
                            }
                        }
                    ).encode()
                )

        discovery.DiscoveryWorker(self.db, Client()).step()
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT state FROM discovery_jobs").fetchone()[0], "failed"
            )

    def test_doi_only_reference_is_fetched_instead_of_negatively_cached_at_insertion(
        self,
    ):
        calls = []

        class Client:
            def open(client, url):
                calls.append(url)
                child = "other" in url
                message = (
                    {"DOI": "10.1000/other", "title": ["Resolved reference title"]}
                    if child
                    else {
                        "DOI": "10.1000/example",
                        "title": ["Machine learning example"],
                        "reference": [{"DOI": "10.1000/other"}],
                    }
                )
                return Response(
                    json.dumps({"status": "ok", "message": message}).encode()
                )

        crossref.supplement(self.db, self.pid, Client())
        self.assertEqual(len(calls), 2)
        with connect(self.db) as db:
            self.assertEqual(
                crossref.reference_page(db, self.pid)["items"][0]["title"],
                "Resolved reference title",
            )

    def test_api_single_hit_object_can_resume_to_next_page(self):
        with connect(self.db) as db:
            discovery.enqueue(
                db,
                None,
                {"query": "learning", "mode": "api", "limit": 2, "sources": []},
            )

        class Client:
            calls = 0

            def open(client, url):
                position = client.calls
                client.calls += 1
                hit = {
                    "info": {
                        "url": "https://dblp.org/rec/" + str(position),
                        "year": "2025",
                        "type": "Journal Articles",
                        "title": "Learning example",
                    }
                }
                return Response(
                    json.dumps(
                        {
                            "result": {
                                "hits": {
                                    "@total": "2",
                                    "@sent": "1",
                                    "@first": str(position),
                                    "hit": hit,
                                }
                            }
                        }
                    ).encode()
                )

        client = Client()
        worker = discovery.DiscoveryWorker(
            self.db, client, publisher=lambda db, job: {"batch": "fixture"}
        )
        worker.step()
        worker.step()
        worker.step()
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT state FROM discovery_jobs").fetchone()[0], "complete"
            )
            hits = [
                hit
                for row in db.execute(
                    "SELECT response FROM discovery_pages ORDER BY offset"
                )
                for hit in discovery.page_hits(json.loads(row[0]))
            ]
            self.assertEqual(len(hits), 2)
            self.assertTrue(all(discovery.adapt(hit, "fixture", "now") for hit in hits))
        self.assertEqual(client.calls, 2)

    def test_discovery_publish_reuses_doi_and_rolls_back_identity_conflict(self):
        # 仅隔离外部HDFS/Spark执行；实际发布事务、来源映射与去重规则照常运行。
        def process(inputs, output, report, catalog, **kwargs):
            Path(report).write_text(json.dumps({"rejected_records": 0}))

        def project(parquet, target, report):
            Path(target).touch()

        def job_for(records, query):
            return {"id": 1, "actor": None, "query": query, "sources": "[]"}

        def pages(records):
            with connect(self.db) as db:
                db.execute("DELETE FROM discovery_pages")
                db.execute(
                    "INSERT INTO discovery_pages VALUES(1,0,?)",
                    (
                        json.dumps(
                            {
                                "result": {
                                    "hits": {
                                        "hit": [{"_normalized": r} for r in records]
                                    }
                                }
                            }
                        ),
                    ),
                )

        first = {
            "source": "dblp",
            "batch_id": "fixture",
            "collected_at": "2026-10-23T00:00:00+00:00",
            "source_record_id": "https://dblp.org/rec/matched",
            "doi": "10.1000/example",
            "title": "Machine learning example",
            "year": 2025,
            "venue": "Venue",
            "authors": [],
        }
        with connect(self.db) as db:
            discovery.enqueue(
                db, None, {"query": "learning", "mode": "api", "sources": []}
            )
            db.execute("UPDATE papers SET abstract='Rich existing abstract'")
        with ExitStack() as stack:
            stack.enter_context(patch("papertrail.ingest.pilot.ensure_hdfs"))
            stack.enter_context(patch("papertrail.ingest.workflow.upload"))
            stack.enter_context(
                patch("papertrail.ingest.batch.process", side_effect=process)
            )
            stack.enter_context(
                patch("papertrail.ingest.batch.publish", side_effect=project)
            )
            stack.enter_context(
                patch(
                    "papertrail.discovery.hdfs_executable", return_value="fixture-hdfs"
                )
            )
            stack.enter_context(
                patch("subprocess.run", return_value=SimpleNamespace(returncode=1))
            )
            pages([first])
            for _ in range(2):
                result = discovery.publish(self.db, job_for([first], "learning"))
                self.assertEqual((result["added"], result["existing"]), (0, 1))
            with connect(self.db) as db:
                self.assertEqual(
                    db.execute("SELECT paper_id FROM source_paper_map").fetchone()[0],
                    self.pid,
                )
                self.assertEqual(
                    db.execute("SELECT abstract FROM papers").fetchone()[0],
                    "Rich existing abstract",
                )
                db.execute(
                    "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        "b" * 64,
                        "Other paper",
                        2025,
                        None,
                        "10.1000/other",
                        "[]",
                        None,
                        None,
                        None,
                        "https://dblp.org/rec/conflict",
                    ),
                )
            new = {
                **first,
                "source_record_id": "https://dblp.org/rec/new",
                "doi": "10.1000/new",
            }
            conflict = {**first, "source_record_id": "https://dblp.org/rec/conflict"}
            pages([new, conflict])
            with self.assertRaises(ValueError):
                discovery.publish(self.db, job_for([new, conflict], "conflict"))
            with connect(self.db) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM papers").fetchone()[0], 2
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM source_observations").fetchone()[
                        0
                    ],
                    1,
                )
