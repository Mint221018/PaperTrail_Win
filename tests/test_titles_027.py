"""多语言题名、重复发布及可读身份失败；仅使用小型临时SQLite夹具。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from papertrail import auth, admin_store
from papertrail.adapters.openalex import normalize
from papertrail.admin_tasks import UpdateWorker
from papertrail.ingest.publication import title_matches
from papertrail.paper_model import PaperIdentityConflict
from papertrail.paper_repository import merge_source
from papertrail.store import connect

TITLES = [
    "基于点云数据的三维目标检测技术研究进展",
    "تأثير منصات التواصل الاجتماعي على أجندة القائم بالاتصال في القنوات التلفزيونية الأردنية",
    "Цифровые потребности студентов российских ВУЗов",
    "КІБЕРБЕЗПЕКА В СФЕРІ МОРСЬКОГО СПОЛУЧЕННЯ",
]


class MultilingualTitlesTests(unittest.TestCase):
    def test_identical_real_failure_titles_all_match(self):
        for title in TITLES:
            with self.subTest(title=title):
                self.assertTrue(title_matches(title, title))

    def test_layout_normalization_and_pdf_first_page_boundary(self):
        self.assertTrue(title_matches(TITLES[0], "会议论文\n基于点云数据的三维目标\n检测技术研究进展\n作者甲"))
        self.assertTrue(title_matches("ＡＩ：基于点云的数据分析", "AI: 基于点云的数据分析"))
        self.assertTrue(title_matches("Évaluation des modèles", "ÉVALUATION DES MODÈLES"))
        self.assertFalse(title_matches(TITLES[0], "另一篇研究论文\f" + TITLES[0]))

    def test_wrong_titles_remain_conflicts_and_english_rule_remains(self):
        self.assertFalse(title_matches(TITLES[0], "关于操作系统与存储管理的研究"))
        self.assertFalse(title_matches(TITLES[2], TITLES[3]))
        self.assertTrue(title_matches("Machine learning methods", "Learning methods for machine prediction"))
        self.assertFalse(title_matches("Machine learning methods", "Unrelated quantum gravity"))
        for title, text in [("", ""), ("---", "---"), (None, "text"), ("Study", None)]:
            self.assertFalse(title_matches(title, text))


class IdentityRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt027-unit-")
        self.database = Path(self.temp.name) / "isolated.db"
        self.env = patch.dict(os.environ, {
            "PAPERTRAIL_PROJECT_ROOT": self.temp.name,
            "OPENALEX_API_KEY": "test-only",
        })
        self.env.start()
        with connect(self.database) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            actor = auth.create_account(db, "fixture", "test-only-password", "admin")["id"]
            plan = admin_store.create_plan(db, 1702, "2023-01-01")
            admin_store.enqueue(db, plan["id"], actor, start="2023-01-01", end="2023-01-01")

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def record(self, index, title):
        return {
            "source": "openalex",
            "source_record_id": "https://openalex.org/W" + str(index),
            "batch_id": "fixture",
            "collected_at": "2026-10-25T00:00:00+00:00",
            "title": title,
            "year": 2023,
            "doi": "10.1000/fixture-" + str(index),
        }

    def test_repeated_multilingual_observations_are_idempotent(self):
        with connect(self.database) as db:
            for index, title in enumerate(TITLES):
                row = self.record(index, title)
                first = merge_source(db, row)
                repeated = merge_source(db, {**row, "batch_id": "replay"})
                self.assertTrue(first["added"])
                self.assertFalse(repeated["added"])
                self.assertEqual(first["paper_id"], repeated["paper_id"])
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 4)
            self.assertEqual(db.execute("select count(*) from paper_observations").fetchone()[0], 4)

    def test_actual_wrong_title_still_aborts_without_overwrite(self):
        raw = self.record(1, TITLES[0])
        with connect(self.database) as db:
            merge_source(db, raw)
        with self.assertRaises(PaperIdentityConflict):
            with connect(self.database) as db:
                merge_source(db, {**raw, "title": "关于操作系统与存储管理的研究"})
        with connect(self.database) as db:
            self.assertEqual(db.execute("select title from papers").fetchone()[0], TITLES[0])

    def test_identity_failure_is_actionable_and_keeps_coverage_unconfirmed(self):
        reason = "相同标识的题名明显冲突，原始批次保留待核对"
        with connect(self.database) as db:
            db.execute("update sync_jobs set state='processing',resume_state='processing'")
        worker = UpdateWorker(self.database)
        with patch.object(worker, "publish", side_effect=PaperIdentityConflict(reason)):
            worker.step()
        with connect(self.database) as db:
            row = db.execute("select state,message,publish_rowid from sync_jobs").fetchone()
            self.assertEqual(row["state"], "failed")
            self.assertEqual(row["message"], "论文身份核对未通过：" + reason)
            self.assertEqual(row["publish_rowid"], 0)
            self.assertIsNone(db.execute("select completed_day from sync_plans").fetchone()[0])

    def test_uncontrolled_valueerror_is_not_echoed_to_browser(self):
        with connect(self.database) as db:
            db.execute("update sync_jobs set state='processing',resume_state='processing'")
        worker = UpdateWorker(self.database)
        with patch.object(worker, "publish", side_effect=ValueError("untrusted-secret-like-content")):
            worker.step()
        with connect(self.database) as db:
            message = db.execute("select message from sync_jobs").fetchone()[0]
            self.assertIn("ValueError", message)
            self.assertNotIn("untrusted-secret-like-content", message)
