"""A small local web server: the page, and a JSON API that other programs can use too.

API (all GET unless noted):
  /api/tables                                  tables, row counts, columns, where each came from
  /api/rows?table=&filters=&search=&sort=&desc=&page=   one page of rows (filters: JSON list)
  /api/facet?table=&column=&filters=&search=   the most common values of a column
  /api/profile?table=                          a profile of every column
  /api/query?sql=                              a read-only SQL query
  /api/export?table=|sql=&format=csv|json      the same as a download
  POST /api/ask {question, service, key}       a question in plain language, turned into SQL and run
"""
import csv
import io
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import ask
from .workspace import WorkspaceError

STATIC = Path(__file__).with_name("static")


def make_handler(workspace):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, kind="application/json; charset=utf-8", headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in ("/", "/index.html"):
                    return self.send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                filters = json.loads(q.get("filters", "[]"))
                with lock:
                    if url.path == "/api/tables":
                        return self.send(200, workspace.tables())
                    if url.path == "/api/rows":
                        return self.send(200, workspace.rows(q["table"], filters, q.get("search", ""), q.get("sort"),
                                                             q.get("desc") == "1", q.get("page", 1)))
                    if url.path == "/api/facet":
                        return self.send(200, workspace.facet(q["table"], q["column"], filters, q.get("search", "")))
                    if url.path == "/api/profile":
                        return self.send(200, workspace.profile(q["table"]))
                    if url.path == "/api/query":
                        return self.send(200, workspace.query(q["sql"]))
                    if url.path == "/api/export":
                        if "sql" in q:
                            result, name = workspace.query(q["sql"], limit=1_000_000), "query"
                        else:
                            result = workspace.rows(q["table"], filters, q.get("search", ""), q.get("sort"),
                                                    q.get("desc") == "1", 1, size=10_000_000)
                            name = q["table"]
                        return self.export(result, name, q.get("format", "csv"))
                return self.send(404, {"error": "not found"})
            except (WorkspaceError, ask.AskError) as error:
                return self.send(400, {"error": str(error)})
            except (KeyError, ValueError) as error:
                return self.send(400, {"error": f"bad request: {error}"})

        def do_POST(self):
            if urlparse(self.path).path != "/api/ask":
                return self.send(404, {"error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with lock:
                    sql = ask.to_sql(workspace, body.get("question", ""), body.get("service", "Gemini"), body.get("key", ""))
                    try:
                        result = workspace.query(sql)
                    except WorkspaceError as error:
                        return self.send(200, {"sql": sql, "error": str(error)})
                return self.send(200, {"sql": sql, **result})
            except (WorkspaceError, ask.AskError) as error:
                return self.send(400, {"error": str(error)})

        def export(self, result, name, fmt):
            if fmt == "json":
                data = json.dumps([dict(zip(result["columns"], r)) for r in result["rows"]], ensure_ascii=False,
                                  default=str, indent=1).encode()
                kind = "application/json"
            else:
                out = io.StringIO()
                writer = csv.writer(out)
                writer.writerow(result["columns"])
                writer.writerows(result["rows"])
                data, kind, fmt = ("﻿" + out.getvalue()).encode(), "text/csv; charset=utf-8", "csv"
            safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
            return self.send(200, data, kind, {"Content-Disposition": f'attachment; filename="{safe}.{fmt}"'})

    return Handler


def serve(workspace, port=8765, open_browser=True):
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(workspace))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"tablescope is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
