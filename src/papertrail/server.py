"""仅限本机的单用户研究工作台原型，正式多用户认证留待后续迭代。"""
import json
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import connect


def make_handler(database_path):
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
                   ("app.js", "api.js", "ui.js", "prototype-model.js", "prototype-storage.js")},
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
                    if route.path == "/api/papers":
                        term = query.get("q", [""])[0].strip()[:200]
                        year = query.get("year", [""])[0]
                        venue = query.get("venue", [""])[0].strip()[:200]
                        # LIKE通配符也需转义；参数绑定只解决SQL注入，不能消除通配符歧义。
                        def pattern(text):
                            return "%" + text.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
                        conditions = ["(title LIKE ? ESCAPE '!' OR COALESCE(abstract,'') LIKE ? ESCAPE '!')"]
                        parameters = [pattern(term), pattern(term)]
                        if year:
                            conditions.append("year=?")
                            parameters.append(int(year))
                        if venue:
                            conditions.append("COALESCE(venue,'') LIKE ? ESCAPE '!'")
                            parameters.append(pattern(venue))
                        where = " AND ".join(conditions)
                        total = database.execute("SELECT count(*) FROM papers WHERE " + where, parameters).fetchone()[0]
                        rows = database.execute("SELECT * FROM papers WHERE " + where +
                            " ORDER BY year DESC,paper_id LIMIT 100", parameters).fetchall()
                        return self.reply(200, {"total": total, "items": [dict(row) for row in rows]})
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
                        return self.reply(200, {"items": [dict(row) for row in rows]})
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
