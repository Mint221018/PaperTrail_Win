"""研究分支与合并验收；全部使用独立临时库，不触碰正式数据或外部来源。"""

import json
import sqlite3
import unittest
from unittest.mock import patch
import test_collections_034 as fixtures
from papertrail.store import connect
from papertrail import auth, collection_repository
from papertrail.collection_service import CollectionService, CollectionConflict
from papertrail.collection_history_service import CollectionHistoryService
from papertrail.collection_branch_service import CollectionBranchService
from papertrail.collection_merge import common_base


class BranchTests(unittest.TestCase):
    setUp = fixtures.CollectionTests.setUp
    tearDown = fixtures.CollectionTests.tearDown

    def run_service(self, kind, method, *args, user=None, **kwargs):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            cls = {
                "c": CollectionService,
                "h": CollectionHistoryService,
                "b": CollectionBranchService,
            }[kind]
            return getattr(cls(db, user or self.a), method)(*args, **kwargs)

    def setup_collection(self):
        c = self.run_service(
            "c", "create", dict(name="分支研究集", question="共同研究问题", scope="AI")
        )["collection"]
        self.cid = c["id"]
        self.serial = 0
        self.add("p0")
        self.add("p1")
        self.root = self.save()
        self.main = self.current()["active_branch_id"]
        return self.current()

    def current(self):
        return self.run_service("c", "owned", self.cid)

    def token(self):
        self.serial += 1
        return "branch-test-" + str(self.serial)

    def payload(self, **extra):
        return dict(
            collection_id=self.cid,
            expected_revision=self.current()["revision"],
            request_token=self.token(),
            **extra,
        )

    def add(self, pid):
        c = self.current()
        return self.run_service(
            "c",
            "add",
            dict(
                collection_id=self.cid,
                paper_id=pid,
                expected_branch_id=c["active_branch_id"],
                expected_branch_generation=c["branch_generation"],
            ),
        )

    def note(self, pid, note, version=None):
        return self.run_service(
            "c", "change_entry", self.payload(paper_id=pid, reason=note, selected_version=version)
        )

    def remove(self, pid):
        return self.run_service("c", "change_entry", self.payload(paper_id=pid, action="remove"))

    def save(self, message="研究阶段"):
        return self.run_service("h", "save", self.payload(message=message))["commit"]

    def create_branch(self, name="方向A", commit=None, checkout=True):
        return self.run_service(
            "b",
            "create",
            self.payload(name=name, commit_id=(commit or self.root)["id"], checkout=checkout),
        )["branch_id"]

    def switch(self, bid):
        return self.run_service("b", "switch", self.payload(branch_id=bid))

    def preview(self, bid):
        return self.run_service("b", "preview", self.cid, bid)

    def merge_payload(self, preview, resolutions=None):
        return self.payload(
            source_branch_id=preview["source"]["id"],
            preview_token=preview["preview_token"],
            resolutions=resolutions or {},
            message="合并研究结果",
        )

    def papers(self):
        return self.run_service("c", "workspace", self.cid)["items"]

    def get_note(self, pid):
        return next(p["entry_reason"] for p in self.papers() if p["paper_id"] == pid)

    def test_branch_switch_roundtrip_preserves_unsaved_notes_and_scope(self):
        self.setup_collection()
        self.note("p0", "主线未提交笔记")
        branch = self.create_branch()
        self.assertEqual(self.get_note("p0"), "")
        self.note("p0", "方向A未提交笔记")
        self.add("p2")
        c = self.current()
        self.run_service(
            "c", "edit", self.payload(name=c["name"], question="方向A问题", scope="方向A范围")
        )
        self.switch(self.main)
        self.assertEqual(self.get_note("p0"), "主线未提交笔记")
        self.assertEqual(len(self.papers()), 2)
        self.assertEqual(self.current()["question"], "共同研究问题")
        self.switch(branch)
        self.assertEqual(self.get_note("p0"), "方向A未提交笔记")
        self.assertEqual(len(self.papers()), 3)
        self.assertEqual(self.current()["scope"], "方向A范围")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM collection_branch_items WHERE branch_id=?", (branch,)
                ).fetchone()[0],
                0,
            )
        self.assertEqual(self.run_service("h", "list", self.cid)["total"], 1)

    def test_collection_name_shared_and_stage_numbers_unique(self):
        self.setup_collection()
        branch = self.create_branch()
        self.note("p0", "A")
        a = self.save()
        self.switch(self.main)
        c = self.current()
        self.run_service(
            "c", "edit", self.payload(name="共用的新名称", question=c["question"], scope=c["scope"])
        )
        m = self.save()
        self.assertNotEqual(a["number"], m["number"])
        self.switch(branch)
        self.assertEqual(self.current()["name"], "共用的新名称")
        self.assertEqual(
            [p["id"] for p in self.run_service("h", "list", self.cid)["items"]],
            [a["id"], self.root["id"]],
        )

    def test_stale_workspace_and_search_context_cannot_write_other_branch(self):
        self.setup_collection()
        old = self.current()
        branch = self.create_branch()
        with self.assertRaises(CollectionConflict):
            self.run_service(
                "c",
                "change_entry",
                dict(
                    collection_id=self.cid,
                    paper_id="p0",
                    expected_revision=old["revision"],
                    reason="旧标签页",
                ),
            )
        with self.assertRaises(CollectionConflict):
            self.run_service(
                "c",
                "add",
                dict(
                    collection_id=self.cid,
                    paper_id="p2",
                    expected_branch_id=old["active_branch_id"],
                ),
            )
        with self.assertRaises(CollectionConflict):
            self.run_service("c", "add", dict(collection_id=self.cid, paper_id="p2"))
        self.switch(self.main)
        with self.assertRaises(CollectionConflict):
            self.run_service(
                "c",
                "add",
                dict(
                    collection_id=self.cid,
                    paper_id="p2",
                    expected_branch_id=self.main,
                    expected_branch_generation=old["branch_generation"],
                ),
            )
        self.assertEqual(len(self.papers()), 2)

    def test_create_switch_idempotency_and_owner_isolation(self):
        self.setup_collection()
        data = self.payload(name="方向A", commit_id=self.root["id"], checkout=True)
        first = self.run_service("b", "create", data)
        self.assertEqual(self.run_service("b", "create", data), first)
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 2)
        with self.assertRaises(CollectionConflict):
            self.run_service("b", "create", {**data, "name": "不同意图"})
        with self.assertRaises(auth.AccessError):
            self.run_service("b", "list", self.cid, user=self.b)
        other = self.run_service("c", "create", dict(name="另一个集合"))["collection"]
        with self.assertRaises(auth.AccessError):
            self.run_service(
                "b",
                "switch",
                dict(
                    collection_id=other["id"],
                    expected_revision=other["revision"],
                    request_token="outside-switch",
                    branch_id=first["branch_id"],
                ),
            )
        with self.assertRaises(ValueError):
            self.create_branch("方向A")

    def test_fast_forward_then_repeat_does_not_duplicate(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A新备注")
        saved = self.save()
        self.switch(self.main)
        preview = self.preview(a)
        self.assertEqual(preview["mode"], "fast_forward")
        self.assertEqual(preview["conflict_count"], 0)
        data = self.merge_payload(preview)
        first = self.run_service("b", "merge", data)
        self.assertEqual(first["commit"]["id"], saved["id"])
        self.assertEqual(self.get_note("p0"), "A新备注")
        self.assertEqual(self.run_service("b", "merge", data), first)
        preview = self.preview(a)
        self.assertEqual(preview["mode"], "up_to_date")
        self.assertFalse(self.run_service("b", "merge", self.merge_payload(preview))["changed"])
        self.assertEqual(self.run_service("h", "list", self.cid)["total"], 2)

    def test_independent_fields_merge_and_second_parent_reachability(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "来自A")
        a_commit = self.save()
        self.switch(self.main)
        self.note("p1", "来自主线")
        main_commit = self.save()
        preview = self.preview(a)
        self.assertEqual(preview["mode"], "merge")
        self.assertEqual(preview["conflict_count"], 0)
        result = self.run_service("b", "merge", self.merge_payload(preview))
        self.assertEqual(result["commit"]["parent_id"], main_commit["id"])
        self.assertEqual(result["commit"]["merge_parent_id"], a_commit["id"])
        self.assertEqual(self.get_note("p0"), "来自A")
        self.assertEqual(self.get_note("p1"), "来自主线")
        self.assertEqual(self.run_service("h", "list", self.cid)["total"], 4)
        self.switch(a)
        self.note("p0", "A继续研究")
        new_a = self.save()
        self.switch(self.main)
        preview = self.preview(a)
        self.assertEqual(preview["base"]["id"], a_commit["id"])
        self.assertEqual(preview["conflict_count"], 0)
        self.run_service("b", "merge", self.merge_payload(preview))
        self.assertEqual(self.get_note("p0"), "A继续研究")
        self.assertEqual(self.get_note("p1"), "来自主线")

    def test_conflicting_notes_require_resolution_and_custom_note_is_saved(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A观点")
        self.save()
        self.switch(self.main)
        self.note("p0", "主线观点")
        self.save()
        preview = self.preview(a)
        self.assertEqual(preview["conflict_count"], 1)
        conflict = preview["conflicts"][0]
        self.assertEqual(conflict["field"], "note")
        with self.assertRaises(ValueError):
            self.run_service("b", "merge", self.merge_payload(preview))
        data = self.merge_payload(
            preview, {conflict["id"]: dict(choice="custom", value="综合两边的观点")}
        )
        before = self.run_service("h", "list", self.cid)["total"]
        checked = self.run_service("b", "check", data)
        self.assertEqual(checked["unresolved_count"], 0)
        self.assertEqual(self.run_service("h", "list", self.cid)["total"], before)
        self.run_service("b", "merge", data)
        self.assertEqual(self.get_note("p0"), "综合两边的观点")

    def test_version_choice_is_atomic_and_cannot_be_fabricated(self):
        self.setup_collection()
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO paper_version_files VALUES('p0','arxiv',?,'v3','data/test.pdf',NULL,'now')",
                ("c" * 64,),
            )
            versions = CollectionService(db, self.a).versions("p0")
        a = self.create_branch()
        self.note("p0", "", versions[0]["id"])
        self.save()
        self.switch(self.main)
        self.note("p0", "", versions[1]["id"])
        self.save()
        preview = self.preview(a)
        conflict = preview["conflicts"][0]
        self.assertEqual(conflict["field"], "version")
        self.assertFalse(conflict["custom_allowed"])
        with self.assertRaises(ValueError):
            self.run_service(
                "b",
                "check",
                self.merge_payload(
                    preview, {conflict["id"]: dict(choice="custom", value="随便v9")}
                ),
            )
        self.run_service(
            "b", "merge", self.merge_payload(preview, {conflict["id"]: dict(choice="base")})
        )
        self.assertIsNone(
            next(p["selected_version"] for p in self.papers() if p["paper_id"] == "p0")
        )

    def test_delete_against_unchanged_automatically_removes(self):
        self.setup_collection()
        a = self.create_branch()
        self.remove("p0")
        self.save()
        self.switch(self.main)
        self.note("p1", "主线独立编辑")
        self.save()
        preview = self.preview(a)
        self.assertEqual(preview["conflict_count"], 0)
        self.assertEqual(preview["counts"]["removed"], 1)
        self.run_service("b", "merge", self.merge_payload(preview))
        self.assertEqual({p["paper_id"] for p in self.papers()}, {"p1"})

    def test_delete_vs_edit_is_membership_conflict(self):
        self.setup_collection()
        a = self.create_branch()
        self.remove("p0")
        self.save()
        self.switch(self.main)
        self.note("p0", "不能自动丢弃的笔记")
        self.save()
        preview = self.preview(a)
        c = preview["conflicts"][0]
        self.assertEqual(c["field"], "membership")
        self.assertIsNone(c["theirs"])
        self.run_service("b", "merge", self.merge_payload(preview, {c["id"]: dict(choice="ours")}))
        self.assertEqual(self.get_note("p0"), "不能自动丢弃的笔记")
        self.assertEqual(self.preview(a)["mode"], "up_to_date")

    def test_unsaved_current_is_protected_before_merge(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A")
        self.save()
        self.switch(self.main)
        self.note("p1", "主线未提交")
        preview = self.preview(a)
        self.assertTrue(preview["will_preserve_current"])
        result = self.run_service("b", "merge", self.merge_payload(preview))
        self.assertIsNotNone(result["preserved"])
        self.assertEqual(result["commit"]["parent_id"], result["preserved"]["id"])
        snap = self.run_service("h", "snapshot", self.cid, result["preserved"]["id"])
        self.assertEqual(
            next(p["entry_reason"] for p in snap["items"] if p["paper_id"] == "p1"), "主线未提交"
        )

    def test_unsaved_source_must_be_saved_before_merging(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "来源未提交")
        self.switch(self.main)
        with self.assertRaisesRegex(ValueError, "先切换"):
            self.preview(a)
        self.switch(a)
        self.save()
        self.switch(self.main)
        self.assertEqual(self.preview(a)["conflict_count"], 0)

    def test_preview_source_change_rejects_old_resolution_before_parsing(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A")
        self.save()
        self.switch(self.main)
        self.note("p0", "主线")
        self.save()
        preview = self.preview(a)
        data = self.merge_payload(preview, {preview["conflicts"][0]["id"]: dict(choice="ours")})
        with connect(self.path) as db:
            db.execute("UPDATE collection_branches SET updated='模拟来源已改变' WHERE id=?", (a,))
        with self.assertRaises(CollectionConflict):
            self.run_service("b", "check", data)
        with self.assertRaises(CollectionConflict):
            self.run_service("b", "merge", data)

    def test_missing_public_members_block_switch_atomically(self):
        self.setup_collection()
        a = self.create_branch()
        self.add("p2")
        self.switch(self.main)
        with connect(self.path) as db:
            db.execute("DELETE FROM papers WHERE paper_id='p2'")
        with self.assertRaisesRegex(ValueError, "先在数据管理中恢复"):
            self.switch(a)
        self.assertEqual(self.current()["active_branch_id"], self.main)
        self.assertEqual(len(self.papers()), 2)
        b = next(b for b in self.run_service("b", "list", self.cid)["items"] if b["id"] == a)
        self.assertEqual(b["missing_count"], 1)

    def test_merge_transaction_failure_rolls_back_protection_and_members(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A")
        self.save()
        self.switch(self.main)
        self.note("p1", "未提交")
        preview = self.preview(a)
        data = self.merge_payload(preview)
        before = self.run_service("h", "list", self.cid)["total"]
        with patch(
            "papertrail.collection_history_repository.CollectionHistoryRepository.restore_workspace",
            side_effect=RuntimeError("模拟中断"),
        ):
            with self.assertRaises(RuntimeError):
                self.run_service("b", "merge", data)
        self.assertEqual(self.run_service("h", "list", self.cid)["total"], before)
        self.assertEqual(self.get_note("p1"), "未提交")
        self.assertTrue(self.run_service("b", "merge", data)["changed"])

    def test_conflicts_are_paged_and_unknown_choices_rejected(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A0")
        self.note("p1", "A1")
        self.save()
        self.switch(self.main)
        self.note("p0", "M0")
        self.note("p1", "M1")
        self.save()
        first = self.run_service("b", "preview", self.cid, a, 0, 1)
        second = self.run_service("b", "preview", self.cid, a, 1, 1)
        self.assertEqual(first["conflict_count"], 2)
        self.assertEqual(first["preview_token"], second["preview_token"])
        self.assertNotEqual(first["conflicts"][0]["id"], second["conflicts"][0]["id"])
        with self.assertRaises(ValueError):
            self.run_service(
                "b", "check", self.merge_payload(first, {"unknown": dict(choice="ours")})
            )

    def test_multiple_merge_bases_are_not_arbitrarily_picked(self):
        graph = {"a": (), "b": ("a",), "c": ("a",), "d": ("b", "c"), "e": ("c", "b")}
        with self.assertRaisesRegex(ValueError, "多个共同起点"):
            common_base(graph, "d", "e")

    def test_same_paper_note_and_version_changes_auto_combine(self):
        self.setup_collection()
        with connect(self.path) as db:
            version = CollectionService(db, self.a).versions("p0")[0]["id"]
        a = self.create_branch()
        self.note("p0", "A的阅读要点")
        self.save()
        self.switch(self.main)
        self.note("p0", "", version)
        self.save()
        preview = self.preview(a)
        self.assertEqual(preview["conflict_count"], 0)
        self.run_service("b", "merge", self.merge_payload(preview))
        paper = next(p for p in self.papers() if p["paper_id"] == "p0")
        self.assertEqual(paper["entry_reason"], "A的阅读要点")
        self.assertEqual(paper["selected_version"], version)

    def test_public_metadata_correction_is_not_a_branch_conflict(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "A的笔记")
        old = self.save()
        self.switch(self.main)
        with connect(self.path) as db:
            db.execute("UPDATE papers SET title='当前正确的题名' WHERE paper_id='p0'")
        self.note("p1", "主线笔记")
        self.save()
        preview = self.preview(a)
        self.assertEqual(preview["conflict_count"], 0)
        result = self.run_service("b", "merge", self.merge_payload(preview))
        new = self.run_service("h", "snapshot", self.cid, result["commit"]["id"])
        self.assertEqual(
            next(p["title"] for p in new["items"] if p["paper_id"] == "p0"), "当前正确的题名"
        )
        old_snapshot = self.run_service("h", "snapshot", self.cid, old["id"])
        self.assertEqual(
            next(p["title"] for p in old_snapshot["items"] if p["paper_id"] == "p0"), "Paper 0"
        )

    def test_same_added_paper_is_deduplicated_with_explicit_note_conflict(self):
        self.setup_collection()
        a = self.create_branch()
        self.add("p2")
        self.note("p2", "A新增备注")
        self.save()
        self.switch(self.main)
        self.add("p2")
        self.note("p2", "主线新增备注")
        self.save()
        preview = self.preview(a)
        self.assertEqual(preview["conflict_count"], 1)
        self.run_service(
            "b",
            "merge",
            self.merge_payload(preview, {preview["conflicts"][0]["id"]: dict(choice="theirs")}),
        )
        self.assertEqual(len(self.papers()), 3)
        self.assertEqual(self.get_note("p2"), "A新增备注")

    def test_linear_history_upgrade_keeps_original_snapshots(self):
        self.setup_collection()
        with connect(self.path) as db:
            for table in [
                "collection_commit_links",
                "collection_branch_active",
                "collection_branch_items",
                "collection_branches",
            ]:
                db.execute("DROP TABLE " + table)
        backup = collection_repository.migrate(self.path)
        self.assertTrue(backup)
        self.assertEqual(self.run_service("h", "list", self.cid)["head"]["id"], self.root["id"])
        self.assertEqual(self.run_service("h", "snapshot", self.cid, self.root["id"])["total"], 2)
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 1)
        self.assertIsNone(collection_repository.migrate(self.path))

    def test_http_branch_merge_routes_and_replay(self):
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        import threading
        from papertrail.server import make_handler

        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "HTTP来源笔记")
        self.save()
        self.switch(self.main)
        _, token = auth.login(self.path, "alice", "sample-password-034")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, data=None, logged=True):
            headers = {"Content-Type": "application/json"}
            if logged:
                headers["Cookie"] = "papertrail_session=" + token
            with urlopen(
                Request(
                    "http://127.0.0.1:" + str(server.server_port) + path,
                    data=None if data is None else json.dumps(data).encode(),
                    headers=headers,
                )
            ) as res:
                return json.load(res)

        try:
            route = "/api/collection-branches?id=" + str(self.cid)
            with self.assertRaises(HTTPError) as e:
                request(route, logged=False)
            self.assertEqual(e.exception.code, 401)
            self.assertEqual(len(request(route)["items"]), 2)
            preview = request(
                "/api/collection-branches/preview?id=" + str(self.cid) + "&source=" + a
            )
            data = self.merge_payload(preview)
            self.assertEqual(request("/api/collection-branches/check", data)["unresolved_count"], 0)
            result = request("/api/collection-branches/merge", data)
            self.assertEqual(result["mode"], "fast_forward")
            self.assertEqual(request("/api/collection-branches/merge", data), result)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_graph_scope_all_includes_unmerged_and_preserves_permissions(self):
        self.setup_collection()
        branch = self.create_branch()
        self.note('p0','分支独立整理')
        commit = self.save()
        self.switch(self.main)
        active=self.run_service('h','list',self.cid)
        all_rows=self.run_service('h','list',self.cid,scope='all',limit=1)
        self.assertEqual(active['total'],1)
        self.assertEqual(all_rows['total'],2)
        self.assertEqual(all_rows['items'][0]['id'],commit['id'])
        self.assertEqual(all_rows['items'][0]['created_branch_id'],branch)
        self.assertTrue(any(b['id']==branch and b['head_id']==commit['id'] for b in all_rows['branches']))
        with self.assertRaises(Exception):self.run_service('h','list',self.cid,scope='all',user=self.b)
        with self.assertRaises(ValueError):self.run_service('h','list',self.cid,scope='invalid')
