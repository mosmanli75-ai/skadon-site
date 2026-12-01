"""Exercise the queue through HTTP using synthetic requests and a local mailbox stub."""

from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest import TestCase, main, mock
import json
import sqlite3
import uuid

import project_upload as server
import razum_upload_worker as worker
from site_applications import CONSENT


class SiteApplications(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.storage = Path(temp.name)
        self.auth = {"Authorization": "Bearer " + "test-worker-credential-only" * 2}
        for patch in (mock.patch.multiple(server, DATABASE=self.storage / "queue.sqlite",
                                          TOKEN=self.auth["Authorization"][7:].encode(), MAIL_ENABLED=True,
                                          APPLICATIONS_ENABLED=True),
                      mock.patch.object(server.mail_delivery, "configured", return_value=True),
                      mock.patch.object(server, "allowed", return_value=True)):
            patch.start()
            self.addCleanup(patch.stop)
        with sqlite3.connect(server.DATABASE) as db:
            db.executescript("""CREATE TABLE jobs (id TEXT PRIMARY KEY, extension TEXT, digest TEXT,
                                created REAL, state TEXT, payload BLOB, mail_due REAL);
                                CREATE TABLE worker (slot INTEGER PRIMARY KEY, seen REAL);""")
        server.initialize()
        http = ThreadingHTTPServer(("127.0.0.1", 0), server.UploadHandler)
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        Thread(target=http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{http.server_port}{server.PATH}"

    def http(self, path="", body=None, headers=None, method=None):
        try:
            return urlopen(Request(self.url + path, data=body, headers=headers or {}, method=method), timeout=5)
        except HTTPError as error:
            return error

    def pull(self, path="", method="GET", version="2"):
        return self.http("/worker" + path, method=method, headers={**self.auth, "X-Project-Protocol": version})

    def submit(self, kind, extension="none", data=b"", receipt=None, consent=CONSENT):
        form = {"kind": kind, "name": "Тест", "region": "Тестовый регион", "phone": "+70000000000", "consent": consent}
        prefix = json.dumps(form, ensure_ascii=False).encode() if kind else b""
        receipt = receipt or uuid.uuid4().hex
        return receipt, self.http(body=prefix + data, headers={"Content-Type": "application/octet-stream",
                                    "Origin": server.ORIGIN, "X-Project-Receipt": receipt,
                                    "X-Project-Extension": extension, "X-Project-Metadata-Length": str(len(prefix))})

    def test_feature_gate_and_legacy_upload(self):
        with self.http("/worker") as response:
            self.assertEqual(response.status, 403)
        with self.pull(version="1") as response:
            self.assertEqual(response.status, 204)
        with self.http() as response:
            self.assertEqual(json.load(response), {"available": True, "applications": False})
        with self.submit("job")[1] as response:
            self.assertEqual(response.status, 503)
        self.pull().close()
        with mock.patch.object(server, "APPLICATIONS_ENABLED", False):
            with self.submit("job")[1] as response:
                self.assertEqual(response.status, 503)
        with self.submit("job", consent="")[1] as response:
            self.assertEqual(response.status, 400)
        with self.submit("job", "pdf", b"%PDF-test")[1] as response:
            self.assertEqual(response.status, 400)
        receipt, response = self.submit(None, "pdf", b"%PDF-legacy")
        with response:
            self.assertEqual(response.status, 202)
        with self.pull(version="1") as response:
            self.assertEqual(response.headers["X-Project-ID"], receipt)
            self.assertEqual(response.read(), b"%PDF-legacy")
            self.assertIsNone(response.headers.get("X-Project-Metadata-Length"))

    def test_retry_and_dual_delivery(self):
        self.pull().close()
        attachment = b"%PDF-synthetic"
        cases = [("job", "none", b""), ("lead", "none", b""), ("calc", "pdf", attachment),
                 ("project", "pdf", attachment)]

        def recognize(job, _, config):
            (job / "review.pdf").write_bytes(attachment)
            (job / "rows.json").write_text('[{"description":"synthetic"}]')

        def pull(_, path, method="GET"):
            return self.pull(path, method)

        with mock.patch.object(worker, "submit", side_effect=pull), \
                mock.patch.object(worker, "run_recognition", side_effect=recognize), \
                mock.patch.object(worker, "publish", side_effect=AssertionError("private project left the inbox")), \
                mock.patch.object(server.mail_delivery, "send", side_effect=[False, True, True, True, True]) as mail:
            for i, (kind, ext, data) in enumerate(cases):
                receipt, response = self.submit(kind, ext, data)
                with response:
                    self.assertEqual((response.status, json.load(response)["receipt"]), (202, receipt))
                with self.pull(version="1") as old_worker:
                    self.assertEqual(old_worker.status, 204)
                if i % 2 == 0:
                    self.assertTrue(server.deliver_project())
                self.assertTrue(worker.process_one({}, self.storage))
                inbox = self.storage / "applications"
                item = json.loads((inbox / f"{receipt}.json").read_text())
                self.assertEqual(item["form"]["kind"], kind)
                self.assertEqual(item["form"]["region"], "Тестовый регион")
                self.assertEqual(item["status"], "recognized" if kind == "project" else "delivered")
                if data:
                    self.assertEqual((inbox / f"{receipt}.{ext}").read_bytes(), data)
                if kind == "project":
                    self.assertTrue((inbox / f"{receipt}-review.pdf").is_file())
                if i == 0:
                    with sqlite3.connect(server.DATABASE) as db:
                        db.execute("UPDATE jobs SET mail_due=0 WHERE id=?", (receipt,))
                if i == 0 or i % 2:
                    self.assertTrue(server.deliver_project())
                with self.submit(kind, ext, data, receipt=receipt)[1] as replay:
                    self.assertEqual(replay.status, 202)
                with self.http("/status/" + receipt) as public:
                    self.assertEqual(json.load(public), {"state": item["status"]})
                with sqlite3.connect(server.DATABASE) as db:
                    self.assertEqual(db.execute("SELECT payload, metadata, mail_due FROM jobs WHERE id=?", (receipt,))
                                     .fetchone(), (None, None, None))
            self.assertFalse(server.deliver_project())
            self.assertFalse(worker.process_one({}, self.storage))
            self.assertEqual(mail.call_count, 5)
            self.assertEqual(mail.call_args_list[0].args[0], mail.call_args_list[1].args[0])
            self.assertIn("+70000000000", mail.call_args.args[2])
            self.assertEqual(mail.call_args.args[4], attachment)


if __name__ == "__main__":
    main()
