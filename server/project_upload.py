"""Bounded upload queue. The private Razum worker pulls over the site's HTTPS."""
from contextlib import closing
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from time import time
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile
import json
import os
import re
import sqlite3
import mail_delivery
import site_applications

PATH = "/api/project-file"
ORIGIN = os.getenv("PROJECT_SITE_ORIGIN", "https://skadon.ru")
TOKEN = os.getenv("RAZUM_UPLOAD_TOKEN", "").encode()
DATABASE = Path(os.getenv("STATE_DIRECTORY", "/var/lib/skadon-upload")) / "queue.sqlite"
MAX_BYTES = 25_000_000  # Allows for MIME encoding within the mailbox's 35 MB message limit.
MAX_QUEUE_BYTES = 400 * 1024 * 1024
MAIL_ENABLED = os.getenv("PROJECT_MAIL_ENABLED") == "1"
APPLICATIONS_ENABLED = os.getenv("SITE_APPLICATIONS_ENABLED") == "1"
SLOTS = BoundedSemaphore(2)
THROTTLE = Lock()
RECENT = {}
ID = re.compile(r"[0-9a-f]{32}\Z")
TYPES = {"pdf", "jpg", "jpeg", "png", "webp", "heic", "heif", "doc", "docx", "xls", "xlsx"}


def connect():
    database = sqlite3.connect(DATABASE, timeout=8)
    database.execute("PRAGMA secure_delete=ON")
    return database


def initialize():
    DATABASE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with closing(connect()) as database, database:
        database.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, extension TEXT NOT NULL, digest TEXT NOT NULL,
                created REAL NOT NULL, state TEXT NOT NULL, payload BLOB, metadata TEXT
            );
            CREATE TABLE IF NOT EXISTS worker (slot INTEGER PRIMARY KEY CHECK (slot=1), seen REAL);
            CREATE TABLE IF NOT EXISTS application_worker (slot INTEGER PRIMARY KEY CHECK (slot=1), seen REAL);
        """)
        columns = {column[1] for column in database.execute("PRAGMA table_info(jobs)")}
        if "mail_due" not in columns:
            database.execute("ALTER TABLE jobs ADD COLUMN mail_due REAL")
        if "metadata" not in columns:
            database.execute("ALTER TABLE jobs ADD COLUMN metadata TEXT")


def deliver_project():
    with closing(connect()) as database:
        job = database.execute(
            "SELECT id, extension, payload, metadata FROM jobs WHERE mail_due<=? ORDER BY mail_due LIMIT 1",
            (time(),),
        ).fetchone()
        if job is None:
            return False
        job_id, extension, data, metadata = job
        if metadata:
            title, body = site_applications.message(json.loads(metadata), job_id)
        else:
            title = "Проектный файл с сайта · " + extension.upper()
            body = ("Во вложении исходный файл, загруженный через калькулятор skadon.ru. "
                    "Файл поставлен в очередь «Разума» для обработки.\n")
        name = f"skadon-{job_id[:12]}.{extension}" if data else None
        sent = mail_delivery.send("project-" + job_id, title, body, name, data)
        with database:
            if sent:
                database.execute(
                    "UPDATE jobs SET mail_due=NULL, payload=CASE WHEN state='queued' THEN payload END, "
                    "metadata=CASE WHEN state='queued' THEN metadata END WHERE id=?",
                    (job_id,),
                )
            else:
                database.execute("UPDATE jobs SET mail_due=? WHERE id=?", (time() + 120, job_id))
    return True


def valid_file(extension, data):
    if extension in {"docx", "xlsx"}:
        try:
            with ZipFile(BytesIO(data)) as archive:
                members = archive.infolist()
                marker = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}[extension]
                return (len(members) <= 5000 and sum(item.file_size for item in members) <= 100 * 1024 * 1024
                        and all(not item.flag_bits & 1 for item in members)
                        and {"[Content_Types].xml", marker}.issubset(archive.namelist()))
        except (BadZipFile, ValueError):
            return False
    if extension in {"doc", "xls"}:
        return data.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if extension in {"heic", "heif"}:
        return data[4:8] == b"ftyp" and data[8:12] in {
            b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1"
        }
    if extension == "webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    signature = {"pdf": b"%PDF-", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff",
                 "png": b"\x89PNG\r\n\x1a\n"}.get(extension)
    return signature is not None and data.startswith(signature)


def available(database):
    if len(TOKEN) < 32:
        return False
    row = database.execute("SELECT seen FROM worker WHERE slot=1").fetchone()
    # Keep accepting during ordinary Mac sleep. An uncommissioned or abandoned
    # installation must not offer uploads.
    return row is not None and time() - row[0] < 7 * 86400


def applications_available(database):
    if not APPLICATIONS_ENABLED or not MAIL_ENABLED or not available(database) or not mail_delivery.configured():
        return False
    updated = database.execute("SELECT seen FROM application_worker WHERE slot=1").fetchone()
    return updated is not None and time() - updated[0] < 7 * 86400


def allowed(address):
    now = time()
    with THROTTLE:
        for key in [key for key, stamp in RECENT.items() if now - stamp >= 8]:
            del RECENT[key]
        if address in RECENT or len(RECENT) >= 50:
            return False
        RECENT[address] = now
        return True


class UploadHandler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self, *_args):
        pass

    def send_body(self, status, body, content_type, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def reply(self, status, payload):
        self.send_body(status, json.dumps(payload).encode(), "application/json")

    def worker_authorized(self):
        return len(TOKEN) >= 32 and compare_digest(self.headers.get("Authorization", "").encode(), b"Bearer " + TOKEN)

    def do_GET(self):
        with closing(connect()) as database:
            if self.path == PATH:
                return self.reply(200, {"available": available(database),
                                        "applications": applications_available(database)})
            if self.path == PATH + "/worker":
                if not self.worker_authorized():
                    return self.reply(403, {"accepted": False})
                application_worker = self.headers.get("X-Project-Protocol") == "2"
                with database:
                    stamp = time()
                    database.execute("INSERT OR REPLACE INTO worker VALUES (1, ?)", (stamp,))
                    if application_worker:
                        database.execute("INSERT OR REPLACE INTO application_worker VALUES (1, ?)", (stamp,))
                job = database.execute(
                    "SELECT id, extension, digest, payload, metadata, created FROM jobs WHERE state='queued' "
                    "AND (? OR metadata IS NULL) ORDER BY created LIMIT 1", (application_worker,)
                ).fetchone()
                if job is None:
                    return self.send_body(204, b"", "application/octet-stream")
                job_id, extension, digest, data, metadata, created = job
                headers = {
                    "X-Project-ID": job_id, "X-Project-Extension": extension, "X-Project-SHA256": digest
                }
                if metadata:
                    prefix = metadata.encode()
                    headers.update({"X-Project-Metadata-Length": str(len(prefix)), "X-Project-Created": str(created)})
                    data = prefix + data
                return self.send_body(200, data, "application/octet-stream", headers)
            job_id = self.path.removeprefix(PATH + "/status/")
            if ID.fullmatch(job_id):
                row = database.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row is not None:
                    return self.reply(200, {"state": row[0]})
        self.reply(404, {"accepted": False})

    def do_POST(self):
        if self.path.startswith(PATH + "/worker/"):
            parts = self.path.removeprefix(PATH + "/worker/").split("/")
            if not self.worker_authorized():
                return self.reply(403, {"accepted": False})
            if len(parts) != 2 or not ID.fullmatch(parts[0]) or parts[1] not in {"recognized", "review", "delivered"}:
                return self.reply(404, {"accepted": False})
            with closing(connect()) as database, database:
                database.execute("UPDATE jobs SET state=?, payload=CASE WHEN mail_due IS NOT NULL THEN payload END, "
                                 "metadata=CASE WHEN mail_due IS NOT NULL THEN metadata END, "
                                 "created=? WHERE id=? AND state='queued'",
                                 (parts[1], time(), parts[0]))
            return self.reply(200, {"accepted": True})

        refused = {"accepted": False}
        if self.path != PATH:
            return self.reply(404, refused)
        if self.headers.get("Origin") != ORIGIN:
            return self.reply(403, refused)
        if self.headers.get_content_type() != "application/octet-stream":
            return self.reply(415, refused)
        extension = unquote(self.headers.get("X-Project-Extension", "")).lower()
        try:
            prefix_size = int(self.headers.get("X-Project-Metadata-Length", "0"))
        except ValueError:
            return self.reply(400, refused)
        if not 0 <= prefix_size <= site_applications.MAX_METADATA:
            return self.reply(400, refused)
        if extension not in TYPES and not (extension == "none" and prefix_size):
            return self.reply(415, refused)
        job_id = self.headers.get("X-Project-Receipt", "")
        if not ID.fullmatch(job_id):
            return self.reply(400, refused)
        try:
            size = int(self.headers["Content-Length"] or "")
        except ValueError:
            return self.reply(411, refused)
        file_size = size - prefix_size
        if (not 0 < size or not 0 <= file_size <= MAX_BYTES or (extension == "none") != (file_size == 0)
                or self.headers.get("Transfer-Encoding")):
            return self.reply(413, refused)
        if not SLOTS.acquire(blocking=False):
            return self.reply(429, refused)
        try:
            with closing(connect()) as database:
                if not available(database):
                    return self.reply(503, refused)
                if prefix_size and not applications_available(database):
                    return self.reply(503, refused)
                address = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()
                if not allowed(address):
                    return self.reply(429, refused)
                try:
                    prefix = self.rfile.read(prefix_size)
                    data = self.rfile.read(file_size)
                except TimeoutError:
                    return self.reply(408, refused)
                if len(data) != file_size or (data and not valid_file(extension, data)):
                    return self.reply(415, refused)
                metadata = None
                if prefix_size:
                    try:
                        if len(prefix) != prefix_size:
                            raise ValueError("metadata length")
                        form = site_applications.normalize(json.loads(prefix), extension)
                        metadata = json.dumps(form, ensure_ascii=False)
                    except (ValueError, TypeError, RecursionError):
                        return self.reply(400, refused)
                checksum = sha256(metadata.encode() if metadata else b"")
                checksum.update(data)
                digest = checksum.hexdigest()
                with database:
                    database.execute("BEGIN IMMEDIATE")
                    database.execute("DELETE FROM jobs WHERE state!='queued' AND mail_due IS NULL AND created<?",
                                     (time() - 30 * 86400,))
                    existing = database.execute("SELECT digest, extension FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if existing is None:
                        count, total = database.execute(
                            "SELECT count(*), coalesce(sum(length(payload)), 0) FROM jobs WHERE payload IS NOT NULL"
                        ).fetchone()
                        if count >= 80 or total + size > MAX_QUEUE_BYTES:
                            return self.reply(429, refused)
                        database.execute(
                            "INSERT INTO jobs (id, extension, digest, created, state, payload, mail_due, metadata) "
                            "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)",
                            (job_id, extension, digest, time(), data, time() if MAIL_ENABLED else None, metadata),
                        )
                    elif existing != (digest, extension):
                        return self.reply(409, refused)
            return self.reply(202, {"accepted": True, "receipt": job_id})
        finally:
            SLOTS.release()


if __name__ == "__main__":
    os.umask(0o077)
    initialize()
    if MAIL_ENABLED:
        Thread(target=mail_delivery.work, args=(deliver_project,), daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 8788), UploadHandler).serve_forever()
