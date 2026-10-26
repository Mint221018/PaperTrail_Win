"""本机研究工作台：公共检索、账户隔离、管理员审核和持久化后台更新任务。"""

import json
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import connect
from . import auth, admin_store, admin_service, key_service
from .search import PaperSearchService
from .details import paper_details, paper_references
from .local_documents import registered_pdf, byte_range


def make_handler(
    database_path, catalog_path=None, document_root=None, enforce_auth=True
):
    # 测试兼容旧的匿名单用户夹具；正常serve始终启用身份隔离。
    with connect(database_path) as db:
        auth.initialize(db)
        admin_store.initialize(db)
    search_service = PaperSearchService(catalog_path)

    class Handler(BaseHTTPRequestHandler):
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
                    )
                },
                "/static/theme.css": ("theme.css", "text/css; charset=utf-8"),
            }
            if route.path in assets:
                filename, mime = assets[route.path]
                payload = (Path(__file__).parent / "static" / filename).read_bytes()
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
                        return self.reply(
                            200, admin_service.get(database, user, route.path, query)
                        )
                    if (
                        enforce_auth
                        and route.path in ("/api/collections", "/api/collection-items")
                        and not user
                    ):
                        raise auth.AccessError()
                    from .data_lifecycle import blocked

                    if route.path in (
                        "/api/papers",
                        "/api/paper-details",
                        "/api/paper-file",
                        "/api/paper-references",
                        "/api/paper-crossref-references",
                        "/api/trends",
                        "/api/collection-items",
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
                    if route.path == "/api/papers":
                        filters = {key: values[0] for key, values in query.items()}
                        return self.reply(200, search_service.search(database, filters))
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
                    if route.path == "/api/collections":
                        rows = database.execute(
                            """
                            SELECT c.*,count(i.paper_id) AS paper_count FROM collections c
                            LEFT JOIN collection_items i ON c.id=i.collection_id
                            """
                            + (" WHERE c.owner_id=?" if enforce_auth else "")
                            + " GROUP BY c.id ORDER BY c.id",
                            (user["id"],) if enforce_auth else (),
                        ).fetchall()
                        return self.reply(200, {"items": [dict(row) for row in rows]})
                    if route.path == "/api/collection-items":
                        collection_id = int(query.get("id", ["0"])[0])
                        if enforce_auth:
                            auth.own_collection(database, collection_id, user)
                        rows = database.execute(
                            """
                            SELECT p.*,i.added_at FROM collection_items i
                            JOIN papers p ON p.paper_id=i.paper_id WHERE i.collection_id=? ORDER BY i.added_at DESC
                        """,
                            (collection_id,),
                        ).fetchall()
                        return self.reply(
                            200,
                            {
                                "items": [
                                    search_service.enrich_paper(
                                        admin_store.effective_paper(
                                            database, dict(row)
                                        ),
                                        database=database,
                                    )
                                    for row in rows
                                ]
                            },
                        )
                self.reply(404, {"error": "接口不存在"})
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
                if not 0 < length <= 40000:
                    raise ValueError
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

                    require_idle(database)
                    if self.path == "/api/collections":
                        name = data.get("name", "")
                        if (
                            not isinstance(name, str)
                            or not 1 <= len(name.strip()) <= 100
                        ):
                            raise ValueError
                        cursor = database.execute(
                            "INSERT INTO collections(name,created_at,owner_id) VALUES(?,?,?)",
                            (name.strip(), now, user["id"] if user else None),
                        )
                        database.commit()
                        return self.reply(201, {"id": cursor.lastrowid})
                    if self.path == "/api/collection-items":
                        collection_id = int(data["collection_id"])
                        if enforce_auth:
                            auth.own_collection(database, collection_id, user)
                        paper_id = str(data["paper_id"])
                        # 从已入库论文中建立引用；不接受浏览器伪造整条论文元数据。
                        database.execute(
                            "INSERT OR IGNORE INTO collection_items VALUES(?,?,?)",
                            (collection_id, paper_id, now),
                        )
                        database.commit()
                        return self.reply(200, {"saved": True})
                self.reply(404, {"error": "接口不存在"})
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
    handler = make_handler(database_path, enforce_auth=True)
    worker = UpdateWorker(database_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    worker.start()
    print(f"PaperTrail本地工作台：http://127.0.0.1:{port}", flush=True)
    if credential:
        print("本机初始管理员登录信息：" + str(credential.resolve()), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop_event.set()
        server.server_close()
