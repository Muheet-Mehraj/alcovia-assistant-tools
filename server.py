"""Local HTTP adapter for the assignment's trusted identity contract."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from catalog import tools
from service import Service


class Handler(BaseHTTPRequestHandler):
    def reply(self, value, status=200):
        payload = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if urlsplit(self.path).path == "/tools":
            return self.reply(list(tools.values()))
        self.reply(
            {"ok": False, "error": {"code": "not_found", "message": "Unknown endpoint."}}, 404
        )

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            if path == "/reset":
                self.server.service.reset()
                return self.reply({"ok": True, "data": {}})
            if not path.startswith("/tools/"):
                return self.reply(
                    {"ok": False, "error": {"code": "not_found", "message": "Unknown endpoint."}},
                    404,
                )
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 65536:
                raise ValueError
            body = json.loads(self.rfile.read(size).decode("utf8"))
            result = self.server.service.call(path[7:], body)
        except (ValueError, RecursionError):
            result = {
                "ok": False,
                "error": {"code": "invalid_request", "message": "Send valid JSON up to 64 KiB."},
            }
        except OSError:
            return self.reply(
                {
                    "ok": False,
                    "error": {
                        "code": "invalid_request",
                        "message": "Storage unavailable. Check the journal before retrying.",
                    },
                },
                503,
            )
        self.reply(result)


def make_server(service, port=8000):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.service = service
    return server


if __name__ == "__main__":
    with make_server(Service(), int(os.environ.get("PORT", "8000"))) as server:
        print(f"Listening on http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
