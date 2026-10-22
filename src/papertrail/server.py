"""仅限本机的单用户研究工作台原型，正式多用户认证留待后续迭代。"""
import json
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import connect
from .search import PaperSearchService
from .details import paper_details, paper_references
from .local_documents import registered_pdf, byte_range


def make_handler(database_path, catalog_path=None, document_root=None):
    search_service = PaperSearchService(catalog_path)
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, value):
            payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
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
                **{"/static/" + name: (name, "text/javascript; charset=utf-8") for name in
                   ("app.js", "api.js", "ui.js", "prototype-model.js", "prototype-storage.js", "bibliography-export.js", "search-presentation.js", "paper-detail.js")},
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
                    if route.path == "/api/paper-file":
                        paper_id = query.get("id", [""])[0]
                        kind = query.get("kind", ["arxiv"])[0]
                        file = registered_pdf(database, paper_id, kind, root=document_root)
                        if file is None:
                            return self.reply(404, {"error": "本地PDF不存在、未就绪或校验失败"})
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
                        self.send_header("Content-Disposition", 'inline; filename="paper-' + paper_id[:12] + '-' + kind + '.pdf"')
                        self.send_header("Content-Length", str(end - start + 1))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", '"' + digest + '"')
                        self.send_header("Cache-Control", "private, no-cache")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-Frame-Options", "SAMEORIGIN")
                        if self.headers.get("Range"):
                            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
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
                    if route.path == "/api/paper-references":
                        return self.reply(200, paper_references(database, query.get("id", [""])[0], query.get("offset", ["0"])[0], query.get("limit", ["20"])[0]))
                    if route.path == "/api/papers":
                        filters = {key: values[0] for key, values in query.items()}
                        return self.reply(200, search_service.search(database, filters))
                    if route.path == "/api/paper-details":
                        result = paper_details(database, query.get("id", [""])[0], document_root)
                        return self.reply(200, result) if result else self.reply(404, {"error": "论文不存在"})
                    if route.path == "/api/trends":
                        row = database.execute("SELECT value FROM metadata WHERE key='report'").fetchone()
                        return self.reply(200, json.loads(row[0]) if row else {"trends": []})
                    if route.path == "/api/collections":
                        rows = database.execute("""
                            SELECT c.*,count(i.paper_id) AS paper_count FROM collections c
                            LEFT JOIN collection_items i ON c.id=i.collection_id GROUP BY c.id ORDER BY c.id
                        """).fetchall()
                        return self.reply(200, {"items": [dict(row) for row in rows]})
                    if route.path == "/api/collection-items":
                        collection_id = int(query.get("id", ["0"])[0])
                        rows = database.execute("""
                            SELECT p.*,i.added_at FROM collection_items i
                            JOIN papers p ON p.paper_id=i.paper_id WHERE i.collection_id=? ORDER BY i.added_at DESC
                        """, (collection_id,)).fetchall()
                        return self.reply(200, {"items": [search_service.enrich_paper(dict(row)) for row in rows]})
                self.reply(404, {"error": "接口不存在"})
            except ValueError:
                self.reply(400, {"error": "查询参数格式错误"})

        def do_POST(self):
            # 拒绝跨站表单/脚本写入本机工作台；仅接受同源JSON请求。
            expected = "http://" + self.headers.get("Host", "")
            if self.headers.get("Origin") not in (None, expected):
                return self.reply(403, {"error": "拒绝跨站写入"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.reply(415, {"error": "请使用JSON请求"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise ValueError
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError
                now = datetime.now(timezone.utc).isoformat()
                with connect(database_path) as database:
                    if self.path == "/api/collections":
                        name = data.get("name", "")
                        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                            raise ValueError
                        cursor = database.execute("INSERT INTO collections(name,created_at) VALUES(?,?)", (name.strip(), now))
                        database.commit()
                        return self.reply(201, {"id": cursor.lastrowid})
                    if self.path == "/api/collection-items":
                        collection_id = int(data["collection_id"])
                        paper_id = str(data["paper_id"])
                        # 从已入库论文中建立引用；不接受浏览器伪造整条论文元数据。
                        database.execute("INSERT OR IGNORE INTO collection_items VALUES(?,?,?)",
                                         (collection_id, paper_id, now))
                        database.commit()
                        return self.reply(200, {"saved": True})
                self.reply(404, {"error": "接口不存在"})
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self.reply(400, {"error": "请求参数格式错误"})
            except sqlite3.IntegrityError:
                self.reply(400, {"error": "论文或论文集不存在"})

    return Handler


def serve(database_path, port=8765):
    with connect(database_path):
        pass
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(database_path))
    print(f"PaperTrail本地工作台：http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
