"""Start the local order splitter."""

import argparse
import csv
import json
import mimetypes
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .amazon import IMAGE_HOSTS, AmazonBridge
from .app import Splitter
from .discovery import Discovery


STATIC = Path(__file__).with_name("static")
MAX_UPLOAD = 16 * 1024 * 1024
ASSETS = {
    "/": "index.html",
    "/static/app.js": "app.js",
    "/static/styles.css": "styles.css",
}
IMAGE_SOURCES = " ".join(f"https://{host}" for host in IMAGE_HOSTS)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, app):
        self.app = app
        self.discovery = Discovery(app)
        super().__init__(("127.0.0.1", port), SplitterHandler)


class SplitterHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def send_body(self, status, body, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'self'; img-src 'self' {IMAGE_SOURCES}; "
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
        )
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, value):
        self.send_body(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json")

    def valid_request(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_json(403, {"error": "Open the app on its local address."})
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{host}":
            self.send_json(403, {"error": "This request must come from the local app."})
            return False
        return True

    def do_GET(self):
        if not self.valid_request():
            return
        url = urlsplit(self.path)
        try:
            if url.path in ASSETS:
                file = STATIC / ASSETS[url.path]
                self.send_body(200, file.read_bytes(), mimetypes.guess_type(file)[0] or "text/plain")
            elif url.path == "/api/state":
                self.send_json(200, self.server.app.state())
            elif url.path == "/api/status":
                self.send_json(200, self.server.app.bridge.status())
            elif url.path == "/api/batch/trim-preview":
                self.send_json(200, self.server.app.trim_preview())
            elif url.path == "/api/discovery":
                self.send_json(200, self.server.discovery.state())
            elif url.path in ("/api/report", "/api/export/items.csv", "/api/export/totals.csv"):
                filters = {key: values[0] for key, values in parse_qs(url.query, max_num_fields=12).items()}
                if url.path == "/api/report":
                    self.send_json(200, self.server.app.report(filters))
                else:
                    kind = "items" if url.path.endswith("items.csv") else "totals"
                    self.send_body(
                        200, self.server.app.export(kind, filters), "text/csv; charset=utf-8",
                        f"amazon-order-{kind}.csv",
                    )
            else:
                self.send_json(404, {"error": "Page not found."})
        except (ValueError, FileNotFoundError) as error:
            self.send_json(400, {"error": "This page is unavailable." if isinstance(error, FileNotFoundError) else str(error)})

    def do_POST(self):
        if not self.valid_request():
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Send a JSON request from the local app."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_UPLOAD:
                self.send_json(413, {"error": "Choose a CSV under 16 MB."})
                return
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Send a valid request from the local app.")
            if self.path == "/api/import/preview":
                self.send_json(200, self.server.app.preview_upload(payload))
            elif self.path == "/api/import":
                self.send_json(200, self.server.app.upload(payload))
            elif self.path == "/api/action":
                self.send_json(200, self.server.app.action(payload))
            elif self.path == "/api/batch/duplicates":
                self.send_json(200, self.server.app.find_duplicates(payload))
            elif self.path == "/api/discovery/start":
                self.send_json(200, self.server.discovery.start(payload))
            elif self.path == "/api/discovery/cancel":
                self.send_json(200, self.server.discovery.cancel())
            elif self.path == "/api/discovery/commit":
                self.send_json(200, self.server.discovery.commit(payload))
            else:
                self.send_json(404, {"error": "Action not found."})
        except (csv.Error, ValueError, RuntimeError) as error:
            self.send_json(400, {"error": str(error)})


def main():
    default_directory = Path.home() / "Library" / "Application Support" / "Amazon Order Splitter"
    parser = argparse.ArgumentParser(description="Run the Amazon order splitter on this Mac.")
    parser.add_argument("--port", type=int, default=8765, help="local port, default: 8765")
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("AMAZON_SPLITTER_DATA_DIR") or default_directory)
    parser.add_argument("--open", action="store_true", help="open the local page in your default browser")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    try:
        app = Splitter(args.data_dir.expanduser(), AmazonBridge(args.data_dir.expanduser()))
        with LocalServer(args.port, app) as server:
            url = f"http://127.0.0.1:{args.port}"
            print(f"Amazon Order Splitter is at {url}", flush=True)
            if args.open:
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except OSError as error:
        print(f"Could not start the local app: {error.strerror or error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
