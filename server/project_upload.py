"""Receive a PDF on the site and hand it to a configured Razum intake service."""

from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import urlsplit
import json
import os


PATH = "/api/project-file"
MAX_BYTES = 25 * 1024 * 1024
ORIGIN = os.getenv("PROJECT_SITE_ORIGIN", "https://skadon.ru")
DESTINATION = urlsplit(os.getenv("RAZUM_UPLOAD_URL", ""))
TOKEN = os.getenv("RAZUM_UPLOAD_TOKEN", "")
READY = bool(
    TOKEN
    and DESTINATION.scheme == "https"
    and DESTINATION.hostname
    and DESTINATION.path.startswith("/")
    and not (DESTINATION.username or DESTINATION.password or DESTINATION.query or DESTINATION.fragment)
)
SLOTS = BoundedSemaphore(2)
RATE_LOCK = Lock()
RECENT = {}


def allowed(address):
    now = monotonic()
    with RATE_LOCK:
        expired = [key for key, stamp in RECENT.items() if now - stamp >= 15]
        for key in expired:
            del RECENT[key]
        if address in RECENT or len(RECENT) >= 30:
            return False
        RECENT[address] = now
        return True


def forward(document):
    connection = HTTPSConnection(DESTINATION.hostname, DESTINATION.port, timeout=25)
    try:
        connection.request("POST", DESTINATION.path, document, {
            "Authorization": "Bearer " + TOKEN,
            "Content-Type": "application/pdf",
            "Accept": "application/json",
            "Idempotency-Key": sha256(document).hexdigest(),
        })
        response = connection.getresponse()
        if response.status != 202:
            return False
        body = response.read(2049)
        if len(body) > 2048:
            return False
        result = json.loads(body)
        return isinstance(result, dict) and result.get("accepted") is True
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


class UploadHandler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *_args):
        pass

    def reply(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == PATH:
            self.reply(200, {"available": READY})
        else:
            self.reply(404, {"accepted": False})

    def do_POST(self):
        refused = {"accepted": False}
        if self.path != PATH:
            return self.reply(404, refused)
        if self.headers.get("Origin") != ORIGIN:
            return self.reply(403, refused)
        if not READY:
            return self.reply(503, refused)
        if self.headers.get_content_type() != "application/pdf":
            return self.reply(415, refused)
        try:
            size = int(self.headers["Content-Length"] or "")
        except ValueError:
            return self.reply(411, refused)
        if size < 1 or size > MAX_BYTES or self.headers.get("Transfer-Encoding"):
            return self.reply(413, refused)

        if not SLOTS.acquire(blocking=False):
            return self.reply(429, refused)
        try:
            address = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()
            if not allowed(address):
                return self.reply(429, refused)
            try:
                document = self.rfile.read(size)
            except TimeoutError:
                return self.reply(408, refused)
            if len(document) != size or not document.startswith(b"%PDF-"):
                return self.reply(415, refused)
            if not forward(document):
                return self.reply(502, refused)
            return self.reply(202, {"accepted": True})
        finally:
            SLOTS.release()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8788), UploadHandler).serve_forever()
