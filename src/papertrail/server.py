"""本机研究工作台：公共检索、账户隔离、管理员审核和持久化后台更新任务。"""

import json
import logging
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import connect
from . import auth, admin_store, admin_service, key_service
from .search import PaperSearchService
from .details import paper_details, paper_references
from .paper_classifier import ClassifierUnavailable, PaperClassifier
from .local_documents import registered_pdf, byte_range
from .collection_service import CollectionService, CollectionConflict
from .collection_repository import migrate as migrate_collections
from .collection_history_service import CollectionHistoryService
from .collection_branch_service import CollectionBranchService


def make_handler(
    database_path, catalog_path=None, document_root=None, enforce_auth=True, *, opensearch=None
):
    # 测试兼容旧的匿名单用户夹具；正常serve始终启用身份隔离。
    with connect(database_path) as db:
        auth.initialize(db)
        admin_store.initialize(db)
        if opensearch is not None:
            from .opensearch_index import initialize
            initialize(db)
    migration_backup = migrate_collections(database_path)
    search_service = PaperSearchService(catalog_path, opensearch=opensearch, database_path=database_path)

    classifier = PaperClassifier()

    class Handler(BaseHTTPRequestHandler):
        collection_migration_backup = migration_backup

        def reply(self, status, value, cookie=None):
            payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            route = urlsplit(self.path)
            query = parse_qs(route.query)
            # 只公开原型需要的白名单资源，不将静态目录映射为任意文件读取。
            assets = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/prototype": ("index.html", "text/html; charset=utf-8"),
                "/legacy": ("legacy.html", "text/html; charset=utf-8"),
                **{
                    "/static/" + name: (name, "text/javascript; charset=utf-8")
                    for name in (
                        "app.js",
                        "api.js",
                        "ui.js",
                        "prototype-model.js",
                        "prototype-storage.js",
                        "bibliography-export.js",
                        "search-presentation.js",
                        "paper-detail.js",
                        "admin.js",
                        "admin-center.js",
                        "admin-history.js",
                        "data-management.js",
                        "enrichment-panel.js",
                        "discovery-panel.js",
                        "account.js",
                        "key-settings.js",
                        "collection-workspace.js",
                        "collection-history.js",
                        "history-graph.js",
                        "collection-branches.js",
                        "search-controls.js",
                        "search-suggestions.js",
                        "pagination.js",
                        "search-highlight.js",
                        "citation-graph.js",
                        "citation-view.js",
                        "citation-expand.js",
                        "citation-live.js",
                        "admission.js",
                        "citation-tasks.js",
                        "vendor/cytoscape.esm.min.mjs",
                        "topic-admin.js",
                        "topic-ui.js",
                        "naming-admin.js",
                        "system-collections.js",
                        "hotspots.js",
                        "research-charts.js",
                    )
                },
                "/static/theme.css": ("theme.css", "text/css; charset=utf-8"),
                "/static/explore-workbench/explore.js": (
                    "explore-workbench/explore.js", "text/javascript; charset=utf-8"
                ),
                "/static/explore-workbench/map-3d.js": (
                    "explore-workbench/map-3d.js", "text/javascript; charset=utf-8"
                ),
                "/static/explore-workbench/explore.css": (
                    "explore-workbench/explore.css", "text/css; charset=utf-8"
                ),
                "/static/collection-workbench/collections.js": (
                    "collection-workbench/collections.js", "text/javascript; charset=utf-8"
                ),
                "/static/collection-workbench/collections.css": (
                    "collection-workbench/collections.css", "text/css; charset=utf-8"
                ),
                "/static/search-workbench/workbench.js": (
                    "search-workbench/workbench.js", "text/javascript; charset=utf-8"
                ),
                "/static/search-workbench/workbench.css": (
                    "search-workbench/workbench.css", "text/css; charset=utf-8"
                ),
            }
            if route.path in assets:
                filename, mime = assets[route.path]
                try:
                    payload = (Path(__file__).parent / "static" / filename).read_bytes()
                except FileNotFoundError:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(payload)
                return
            try:
                with connect(database_path) as database:
                    user = auth.current_user(
                        database, self.headers.get("Cookie"), required=False
                    )
                    if route.path == "/api/me":
                        return self.reply(
                            200, {"user": user, "authentication_required": enforce_auth}
                        )
                    if route.path.startswith("/api/admin/naming/"):
                        from .naming_api import get
                        return self.reply(200, get(database_path, user, route.path, query))
                    if route.path == "/api/settings/openalex":
                        if not user:
                            raise auth.AccessError()
                        return self.reply(
                            200, key_service.settings(database_path, user)
                        )
                    if (
                        route.path.startswith("/api/admin/")
                        or route.path == "/api/feedback"
                    ):
                        if not user:
                            raise auth.AccessError()
                        if route.path.startswith("/api/admin/topics/") or route.path == "/api/admin/data-papers":
                            database.execute("BEGIN")
                        return self.reply(
                            200, admin_service.get(database, user, route.path, query)
                        )
                    if (
                        enforce_auth
                        and (
                            route.path
                            in (
                                "/api/collections",
                                "/api/collection-items",
                                "/api/collection-workspace",
                            )
                            or route.path.startswith("/api/collection-history")
                            or route.path.startswith("/api/collection-branches")
                        )
                        and not user
                    ):
                        raise auth.AccessError()
                    from .data_lifecycle import blocked

                    if route.path in (
                        "/api/papers",
                        "/api/search-suggestions",
                        "/api/citation-graph",
                        "/api/paper-details",
                        "/api/paper-classification",
                        "/api/paper-file",
                        "/api/paper-references",
                        "/api/paper-crossref-references",
                        "/api/trends",
                        "/api/system-collections",
                        "/api/system-collection",
                        "/api/system-hotspots",
                        "/api/system-paper-landscape",
                        "/api/collection-items",
                        "/api/collection-workspace",
                    ) and blocked(database):
                        return self.reply(
                            503,
                            {
                                "error": "论文数据正在整理，请在数据管理页完成或恢复操作后查看"
                            },
                        )
                    if route.path == "/api/paper-file":
                        paper_id = query.get("id", [""])[0]
                        kind = query.get("kind", ["arxiv"])[0]
                        file = registered_pdf(
                            database, paper_id, kind, root=document_root
                        )
                        if file is None:
                            return self.reply(
                                404, {"error": "本地PDF不存在、未就绪或校验失败"}
                            )
                        path, digest = file
                        size = path.stat().st_size
                        try:
                            start, end = byte_range(self.headers.get("Range"), size)
                        except ValueError:
                            self.send_response(416)
                            self.send_header("Content-Range", "bytes */" + str(size))
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        self.send_response(206 if self.headers.get("Range") else 200)
                        self.send_header("Content-Type", "application/pdf")
                        self.send_header(
                            "Content-Disposition",
                            'inline; filename="paper-'
                            + paper_id[:12]
                            + "-"
                            + kind
                            + '.pdf"',
                        )
                        self.send_header("Content-Length", str(end - start + 1))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", '"' + digest + '"')
                        self.send_header("Cache-Control", "private, no-cache")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-Frame-Options", "SAMEORIGIN")
                        if self.headers.get("Range"):
                            self.send_header(
                                "Content-Range", f"bytes {start}-{end}/{size}"
                            )
                        self.end_headers()
                        try:
                            with path.open("rb") as stream:
                                stream.seek(start)
                                remaining = end - start + 1
                                while remaining:
                                    block = stream.read(min(1024 * 1024, remaining))
                                    if not block:
                                        break
                                    self.wfile.write(block)
                                    remaining -= len(block)
                        except (BrokenPipeError, ConnectionResetError):
                            pass  # PDF阅读器可能取消旧的范围请求，取消不影响源文件。
                        return
                    if route.path == "/api/paper-crossref-references":
                        from .crossref import reference_page

                        return self.reply(
                            200,
                            reference_page(
                                database,
                                query.get("id", [""])[0],
                                query.get("offset", ["0"])[0],
                                query.get("limit", ["20"])[0],
                            ),
                        )
                    if route.path in (
                        "/api/admission-requests",
                        "/api/admission-request",
                    ):
                        from .admission_service import AdmissionService

                        database.execute("BEGIN")
                        service = AdmissionService(database, user)
                        return self.reply(
                            200,
                            (
                                service.rows()
                                if route.path == "/api/admission-requests"
                                else service.detail(query.get("id", [""])[0])
                            ),
                        )
                    if route.path in ("/api/citation-jobs", "/api/citation-job"):
                        from .citation_tasks import CitationTaskService

                        database.execute("BEGIN")
                        tasks = CitationTaskService(database, user)
                        return self.reply(
                            200,
                            (
                                tasks.list()
                                if route.path == "/api/citation-jobs"
                                else tasks.detail(
                                    query.get("id", [""])[0],
                                    query.get("offset", [0])[0],
                                )
                            ),
                        )
                    if route.path == "/api/citation-graph":
                        from .citation_service import CitationGraphService

                        database.execute("BEGIN")
                        return self.reply(
                            200,
                            CitationGraphService(database, user, enforce_auth).graph(
                                {k: v[0] for k, v in query.items()}
                            ),
                        )
                    if route.path == "/api/paper-references":
                        return self.reply(
                            200,
                            paper_references(
                                database,
                                query.get("id", [""])[0],
                                query.get("offset", ["0"])[0],
                                query.get("limit", ["20"])[0],
                            ),
                        )
                    if route.path == "/api/system-hotspots":
                        from .hotspot_service import HotspotService

                        database.execute("BEGIN")
                        return self.reply(
                            200,
                            HotspotService(database, user).statistics(
                                {key: values[0] for key, values in query.items()}
                            ),
                        )
                    if route.path == "/api/system-paper-landscape":
                        from .paper_landscape import paper_landscape

                        database.execute("BEGIN")
                        return self.reply(200, paper_landscape(
                            database, user, {key: values[0] for key, values in query.items()},
                        ))
                    if route.path in (
                        "/api/system-collections",
                        "/api/system-collection",
                    ):
                        from .topic_service import TopicService

                        database.execute("BEGIN")
                        topics = TopicService(database, user)
                        if route.path == "/api/system-collections":
                            context = {key: query[key][0] for key in ("series", "release", "stats_run") if key in query}
                            return self.reply(200, topics.catalog(context if context.get("release") else None))
                        value = lambda key, default=None: query.get(key, [default])[0]
                        return self.reply(
                            200,
                            topics.members(
                                value("series"),
                                value("release"),
                                value("topic"),
                                value("offset", 0),
                                value("limit", 20),
                                filters={k: v[0] for k, v in query.items()},
                            ),
                        )
                    if route.path == "/api/search-suggestions":
                        from .search_suggestions import suggestions

                        database.execute("BEGIN")
                        node = None if query.get("backend", [""])[0] == "sqlite" else opensearch
                        return self.reply(200, suggestions(
                            database, node, database_path, query.get("q", [""])[0],
                            query.get("kind", ["title"])[0],
                        ))
                    if route.path == "/api/papers":
                        # 总数、当前页和分类读取同一快照，避免采集发布时本页统计自相矛盾。
                        database.execute("BEGIN")
                        filters = {key: values[0] for key, values in query.items()}
                        return self.reply(200, search_service.search(database, filters))
                    if route.path == "/api/paper-classification":
                        row = database.execute(
                            "SELECT * FROM papers WHERE paper_id=?", (query.get("id", [""])[0],)
                        ).fetchone()
                        if row is None:
                            return self.reply(404, {"error": "论文不存在"})
                        paper = admin_store.effective_paper(database, dict(row))
                        try:
                            prediction = classifier.predict(paper.get("title"), paper.get("abstract"))
                        except ClassifierUnavailable as error:
                            return self.reply(503, {"error": str(error)})
                        except ValueError as error:
                            return self.reply(422, {"error": str(error)})
                        return self.reply(200, prediction)
                    if route.path == "/api/paper-details":
                        result = paper_details(
                            database, query.get("id", [""])[0], document_root
                        )
                        return (
                            self.reply(200, result)
                            if result
                            else self.reply(404, {"error": "论文不存在"})
                        )
                    if route.path == "/api/trends":
                        row = database.execute(
                            "SELECT value FROM metadata WHERE key='report'"
                        ).fetchone()
                        return self.reply(
                            200, json.loads(row[0]) if row else {"trends": []}
                        )
                    if route.path.startswith("/api/collection-branches"):
                        database.execute("BEGIN")
                        branches = CollectionBranchService(database, user, enforce_auth)
                        identity = query.get("id", [None])[0]
                        if route.path == "/api/collection-branches":
                            result = branches.list(identity)
                        elif route.path == "/api/collection-branches/delete-preview":
                            result = branches.delete_preview(
                                identity, query.get("branch", [None])[0]
                            )
                        elif route.path == "/api/collection-branches/preview":
                            result = branches.preview(
                                identity,
                                query.get("source", [None])[0],
                                query.get("offset", [0])[0],
                                query.get("limit", [20])[0],
                            )
                        else:
                            return self.reply(404, {"error": "接口不存在"})
                        return self.reply(200, result)
                    if route.path == "/api/collections/delete-preview":
                        database.execute("BEGIN")
                        return self.reply(200, CollectionService(
                            database, user, enforce_auth
                        ).delete_preview(query.get("id", [None])[0]))
                    if route.path.startswith("/api/collection-history"):
                        database.execute("BEGIN")
                        history = CollectionHistoryService(database, user, enforce_auth)
                        identity = query.get("id", [None])[0]
                        offset, limit = (
                            query.get("offset", [0])[0],
                            query.get("limit", [20])[0],
                        )
                        commit_id = query.get("commit", [None])[0]
                        if route.path == "/api/collection-history":
                            result = history.list(identity, offset, limit, query.get("scope", ["active"])[0])
                        elif route.path == "/api/collection-history/snapshot":
                            if query.get("all", ["0"])[0] not in ("0", "1"):
                                raise ValueError("导出范围参数无效")
                            result = history.snapshot(
                                identity,
                                commit_id,
                                offset,
                                limit,
                                query.get("all", ["0"])[0] == "1",
                            )
                        elif route.path == "/api/collection-history/compare":
                            result = history.compare(
                                identity,
                                commit_id,
                                query.get("to", ["current"])[0],
                                offset,
                                limit,
                            )
                        elif route.path == "/api/collection-history/restore-preview":
                            result = history.restore_preview(identity, commit_id)
                        else:
                            return self.reply(404, {"error": "接口不存在"})
                        # 历史书目是固定数据，绝不能再叠加当前审核修订或检索投影。
                        return self.reply(200, result)
                    if route.path in (
                        "/api/collections",
                        "/api/collection-items",
                        "/api/collection-workspace",
                    ):
                        # 一个读取事务固定页头修订、成员和版本依据，避免响应混入两个时刻。
                        database.execute("BEGIN")
                        service = CollectionService(database, user, enforce_auth)
                        if route.path == "/api/collections":
                            result = service.list()
                        elif route.path == "/api/collection-workspace":
                            result = service.workspace(
                                query.get("id", [None])[0],
                                query.get("offset", [0])[0],
                                query.get("limit", [20])[0],
                                query.get("expected_revision", [None])[0],
                            )
                        else:
                            result = service.all_items(query.get("id", [None])[0])
                        if "items" in result and route.path != "/api/collections":
                            result["items"] = search_service.enrich_papers(
                                [admin_store.effective_paper(database, row) for row in result["items"]],
                                database,
                            )
                        return self.reply(200, result)
                self.reply(404, {"error": "接口不存在"})
            except CollectionConflict as error:
                self.reply(409, {"error": str(error), "code": "workspace_conflict"})
            except auth.AccessError as error:
                self.reply(error.status, {"error": str(error)})
            except ValueError as error:
                self.reply(400, {"error": str(error) or "查询参数格式错误"})
            except sqlite3.OperationalError as error:
                from .store import locked

                self.reply(
                    503 if locked(error) else 500,
                    {
                        "error": (
                            "本地数据库正在处理其他写入，请稍后重试"
                            if locked(error)
                            else "本地数据库处理失败，请查看管理员记录"
                        )
                    },
                )

        def do_POST(self):
            # 拒绝跨站表单/脚本写入本机工作台；仅接受同源JSON请求。
            expected = "http://" + self.headers.get("Host", "")
            if self.headers.get("Origin") not in (None, expected):
                return self.reply(403, {"error": "拒绝跨站写入"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.reply(415, {"error": "请使用JSON请求"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                maximum = (
                    4 * 1024 * 1024
                    if self.path
                    in (
                        "/api/collection-branches/check",
                        "/api/collection-branches/merge",
                    )
                    else 40000
                )
                if not 0 < length <= maximum:
                    raise ValueError("请求内容超出允许大小，请缩短自定义内容后重试")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError
                now = datetime.now(timezone.utc).isoformat()
                if self.path == "/api/login":
                    user, token = auth.login(
                        database_path, data.get("username"), data.get("password")
                    )
                    return self.reply(
                        200,
                        {"user": user},
                        "papertrail_session="
                        + token
                        + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200",
                    )
                if self.path == "/api/collection-description/generate":
                    from .collection_description import generate

                    return self.reply(200, generate(database_path, self.headers.get("Cookie"), data))
                with connect(database_path) as database:
                    if self.path == "/api/register":
                        user = auth.create_account(
                            database, data.get("username"), data.get("password")
                        )
                        database.commit()
                        return self.reply(201, {"user": user})
                    user = auth.current_user(
                        database, self.headers.get("Cookie"), required=enforce_auth
                    )
                    if self.path == "/api/logout":
                        if user:
                            database.execute(
                                "DELETE FROM sessions WHERE user_id=?", (user["id"],)
                            )
                        database.commit()
                        return self.reply(
                            200,
                            {"saved": True},
                            "papertrail_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0",
                        )
                    if self.path.startswith("/api/admin/naming/"):
                        from .naming_api import post
                        return self.reply(200, post(database_path, user, self.path, data))
                    if self.path == "/api/settings/openalex":
                        if not user:
                            raise auth.AccessError()
                        return self.reply(
                            200, key_service.change(database_path, user, data)
                        )
                    if (
                        self.path.startswith("/api/admin/")
                        or self.path == "/api/feedback"
                    ):
                        if not user:
                            raise auth.AccessError()
                        database.execute("BEGIN IMMEDIATE")
                        result = admin_service.post(database, user, self.path, data)
                        database.commit()
                        return self.reply(200, result)
                    from .data_lifecycle import require_idle

                    if self.path == "/api/system-collections/adopt":
                        from .topic_service import TopicService

                        database.execute("BEGIN IMMEDIATE")
                        result = TopicService(database, user).adopt(data)
                        database.commit()
                        return self.reply(200, result)
                    require_idle(database)
                    if self.path in (
                        "/api/admission-requests",
                        "/api/admission-control",
                    ):
                        from .admission_service import AdmissionService

                        database.execute("BEGIN IMMEDIATE")
                        service = AdmissionService(database, user)
                        result = (
                            service.create(data)
                            if self.path == "/api/admission-requests"
                            else service.control(data)
                        )
                        database.commit()
                        return self.reply(200, result)
                    if self.path in (
                        "/api/citation-jobs",
                        "/api/citation-jobs/control",
                    ):
                        from .citation_tasks import CitationTaskService

                        database.execute("BEGIN IMMEDIATE")
                        tasks = CitationTaskService(database, user)
                        result = (
                            tasks.create(data)
                            if self.path == "/api/citation-jobs"
                            else tasks.control(data)
                        )
                        database.commit()
                        return self.reply(200, result)
                    if self.path in (
                        "/api/collection-branches/create",
                        "/api/collection-branches/switch",
                        "/api/collection-branches/delete",
                        "/api/collection-branches/check",
                        "/api/collection-branches/merge",
                    ):
                        database.execute(
                            "BEGIN"
                            if self.path.endswith("/check")
                            else "BEGIN IMMEDIATE"
                        )
                        require_idle(database)
                        branches = CollectionBranchService(database, user, enforce_auth)
                        method = {
                            "/api/collection-branches/create": "create",
                            "/api/collection-branches/switch": "switch",
                            "/api/collection-branches/delete": "delete",
                            "/api/collection-branches/check": "check",
                            "/api/collection-branches/merge": "merge",
                        }[self.path]
                        result = getattr(branches, method)(data)
                        database.commit()
                        return self.reply(200, result)
                    if self.path in (
                        "/api/collection-history/save",
                        "/api/collection-history/restore",
                    ):
                        database.execute("BEGIN IMMEDIATE")
                        require_idle(database)
                        history = CollectionHistoryService(database, user, enforce_auth)
                        result = (
                            history.save(data)
                            if self.path.endswith("/save")
                            else history.restore(data)
                        )
                        database.commit()
                        return self.reply(200, result)
                    if self.path in (
                        "/api/collections",
                        "/api/collection-items",
                        "/api/collection-workspace",
                        "/api/collection-entry",
                        "/api/collections/delete",
                    ):
                        # 先取得写槽，再核对权限和修订；整个事务只访问本地结构化数据。
                        database.execute("BEGIN IMMEDIATE")
                        require_idle(database)
                        service = CollectionService(database, user, enforce_auth)
                        if self.path == "/api/collections":
                            result, status = service.create(data), 201
                        elif self.path == "/api/collections/delete":
                            result, status = service.delete(data), 200
                        elif self.path == "/api/collection-items":
                            result, status = service.add(data), 200
                        elif self.path == "/api/collection-workspace":
                            result, status = service.edit(data), 200
                        else:
                            result, status = service.change_entry(data), 200
                        database.commit()
                        return self.reply(status, result)
                self.reply(404, {"error": "接口不存在"})
            except CollectionConflict as error:
                self.reply(409, {"error": str(error), "code": "workspace_conflict"})
            except auth.AccessError as error:
                self.reply(error.status, {"error": str(error)})
            except ValueError as error:
                self.reply(400, {"error": str(error) or "请求参数格式错误"})
            except (KeyError, TypeError):
                self.reply(400, {"error": "请求参数格式错误"})
            except sqlite3.OperationalError as error:
                from .store import locked

                return self.reply(
                    503 if locked(error) else 500,
                    {
                        "error": (
                            "本地数据库正在处理其他写入，请稍后重试"
                            if locked(error)
                            else "本地数据库处理失败，请查看管理员记录"
                        )
                    },
                )
            except sqlite3.IntegrityError:
                self.reply(400, {"error": "记录不存在或名称已被使用"})

    return Handler


def serve(database_path, port=8765):
    from .admin_tasks import UpdateWorker

    credential = auth.bootstrap(database_path)
    from .opensearch_index import configured
    from .opensearch_worker import SearchWorker

    try:
        node = configured()
    except ValueError as error:
        logging.warning("OpenSearch配置无效，使用SQLite：%s", error)
        node = None
    handler = make_handler(database_path, enforce_auth=True, opensearch=node)
    if handler.collection_migration_backup:
        print("集合结构升级前备份：" + handler.collection_migration_backup, flush=True)
    worker = UpdateWorker(database_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    worker.start()
    from .search_index import SearchIndexWorker

    index_worker = SearchIndexWorker(database_path, worker.stop_event)
    index_worker.start()
    search_sync = SearchWorker(database_path, node, worker.stop_event).start() if node else None
    from .citation_worker import CitationWorker

    citation_worker = CitationWorker(database_path, worker.stop_event)
    citation_worker.start()
    from .naming_worker import NamingWorker

    naming_worker = NamingWorker(database_path, worker.stop_event)
    naming_worker.start()
    print(f"PaperTrail本地工作台：http://127.0.0.1:{port}", flush=True)
    if credential:
        print("本机初始管理员登录信息：" + str(credential.resolve()), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop_event.set()
        # 给独立Spark进程组留出取消与退出时间，避免服务退出后遗留Java进程。
        if worker.thread:
            worker.thread.join(timeout=20)
        if search_sync:
            search_sync.join(timeout=5)
        if index_worker.thread:
            index_worker.thread.join(timeout=12)
        if citation_worker.thread:
            citation_worker.thread.join(timeout=20)
        if naming_worker.thread:
            naming_worker.thread.join(timeout=45)
        server.server_close()
