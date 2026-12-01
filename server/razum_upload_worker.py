"""Pull the site queue and publish isolated PD-17 recognition results on the Razum Mac."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time

import site_applications

MAX_BYTES = 25 * 1024 * 1024
ID = re.compile(r"[0-9a-f]{32}\Z")
EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp", "heic", "heif", "doc", "docx", "xls", "xlsx"}
WORKER_PATH = "/api/project-file/worker"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


client = build_opener(ProxyHandler({}), NoRedirect())


def atomic_json(path, payload):
    temp = path.with_name("." + path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def digest(path):
    with path.open("rb") as file:
        return sha256(file.read()).hexdigest()


def sandbox(job, config):
    # Only this disposable job can be written by document parsers. The
    # publisher has the queue credential and site files remain outside.
    readable = {str(Path(path).resolve()) for path in config["runtime_roots"]}
    readable.update(str(Path(path).resolve()) for path in config["package_paths"])
    readable.add(str(Path(config["tools"]).resolve()))
    readable.add(str(Path(config["tools"]).resolve().parent / "engineering"))
    readable.update(("/System", "/usr", "/bin", "/private/etc", "/Library/Fonts", "/Library/Preferences",
                     "/private/var/db/DetachedSignatures", str(job)))
    literals = {"/dev/null", "/dev/urandom", "/dev/random", "/", "/private", "/var", "/Users",
                str(Path(config["tools"]).resolve().parent)}
    literals.update(str(Path(config[field]).resolve()) for field in ("vision", "script"))
    rules = ["(subpath " + json.dumps(path, ensure_ascii=False) + ")" for path in sorted(readable)]
    rules.extend("(literal " + json.dumps(path, ensure_ascii=False) + ")" for path in sorted(literals))
    profile = ["(version 1)", "(allow default)", "(deny network*)",
               "(deny file-read-data (require-not (require-any " + " ".join(rules) + ")))",
               '(deny file-write* (require-not (require-any (literal "/dev/null") (subpath ' +
               json.dumps(str(job), ensure_ascii=False) + "))))"]
    profile_path = job / "sandbox.sb"
    profile_path.write_text("\n".join(profile) + "\n")
    return profile_path


def run_recognition(job, original, config):
    atomic_json(job / "parser.json", {name: config[name] for name in ("heif", "tools")})
    profile = sandbox(job, config)
    environment = {"HOME": str(job), "TMPDIR": str(job), "PATH": "/usr/bin:/bin",
                   "PYTHONPATH": os.pathsep.join(config["package_paths"]),
                   "PYTHONDONTWRITEBYTECODE": "1", "LANG": "en_US.UTF-8"}
    with (job / "parser.log").open("wb") as log:
        subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable,
                        config["script"], original.name], cwd=job, env=environment,
                       stdout=log, stderr=log, timeout=1800, check=True)
    read_scans(job, config)


def local_output(job, filename):
    path = job / filename
    if path.is_symlink() or not path.is_file():
        raise ValueError("Unexpected parser output")
    return path


def read_scans(job, config):
    from PIL import Image

    scans = json.loads(local_output(job, "scans.json").read_text())
    if not scans:
        return
    rows_file = local_output(job, "rows.json")
    rows = json.loads(rows_file.read_text())
    sampled = []
    # The OS OCR receives only a PNG constructed from length-checked raw
    # grayscale pixels. It never opens the original upload or its metadata.
    with TemporaryDirectory(prefix="ocr-", dir=job.parent) as trusted:
        image_path = Path(trusted) / "page.png"
        for number, (width, height, page_width, page_height) in scans.items():
            page_number = int(number)
            if not 1 <= page_number <= 150 or not all(type(x) is int and 0 < x <= 2250 for x in (width, height)):
                raise ValueError("Invalid raster geometry")
            raster = local_output(job, f"raster-{page_number}.bin")
            if raster.stat().st_size != width * height:
                raise ValueError("Invalid raster size")
            with Image.frombytes("L", (width, height), raster.read_bytes()) as image:
                image.save(image_path)
            result = subprocess.run([config["vision"]], input=json.dumps({"page": str(image_path)}),
                                    text=True, capture_output=True, timeout=90, check=True)
            observation = json.loads(result.stdout)[0]
            if observation.get("error"):
                raise ValueError("Offline OCR did not complete")
            readings = []
            for line in observation["lines"]:
                text = line["text"].strip()
                box = [round(value * dimension, 2) for value, dimension in
                       zip(line["bbox"], (page_width, page_height, page_width, page_height))]
                if 0 < len(text) <= 400:
                    readings.append({"page": page_number, "text": text, "bbox": box,
                                     "method": "Apple Vision", "confidence": line["confidence"]})
            sampled.extend(readings[:3])
    atomic_json(rows_file, rows + sampled[:24])


def publish(job, job_id, config):
    review = local_output(job, "review.pdf")
    rows = json.loads(local_output(job, "rows.json").read_text())
    if not rows:
        return "review"
    revision = digest(review)
    source_root = Path(config["source"]).resolve(strict=True)
    packet_root = Path(config["packets"]).resolve(strict=True)
    directory = source_root / "Заявки с сайта skadon.ru"
    directory.mkdir(mode=0o700, exist_ok=True)
    source = directory / f"Проект {job_id[:12]}.pdf"
    if source.exists() and (packet_root / (digest(source) + ".json")).exists():
        return "recognized"
    interim = source.with_suffix(".pdf.tmp")
    shutil.copyfile(review, interim)
    interim.replace(source)
    atomic_json(packet_root / (revision + ".json"), {
        "sha256": revision, "path": str(source.relative_to(source_root)), "rows": rows,
    })
    return "recognized"


def submit(config, path, method="GET"):
    origin = config["site"].rstrip("/")
    destination = urlsplit(origin)
    if destination.scheme != "https" or destination.path or destination.username or destination.query or destination.fragment:
        raise ValueError("HTTPS site origin required")
    request = Request(origin + WORKER_PATH + path, method=method, headers={
        "Authorization": "Bearer " + Path(config["token_file"]).read_text().strip(),
        "X-Project-Protocol": "2",
    })
    return client.open(request, timeout=25)


def store_for_review(state, job_id, extension, data):
    directory = state / "review"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / f"{job_id}.{extension}"
    if not path.exists():
        path.write_bytes(data)


def store_application(state, job_id, form, received, extension, data, status):
    inbox = state / "applications"
    inbox.mkdir(mode=0o700, exist_ok=True)
    if data:
        attachment = inbox / f"{job_id}.{extension}"
        if not attachment.exists():
            temp = inbox / f".{job_id}.tmp"
            temp.write_bytes(data)
            temp.replace(attachment)
    atomic_json(inbox / f"{job_id}.json", {
        "id": job_id, "received": received, "status": status, "size": len(data),
        "extension": extension, "form": form,
    })


def store_application_recognition(state, job_id, job):
    rows = json.loads(local_output(job, "rows.json").read_text())
    if not rows:
        return "review"
    inbox = state / "applications"
    temporary = inbox / f".{job_id}-review.tmp"
    shutil.copyfile(local_output(job, "review.pdf"), temporary)
    temporary.replace(inbox / f"{job_id}-review.pdf")
    atomic_json(inbox / f"{job_id}-rows.json", rows)
    return "recognized"


def preflight(config):
    for field in ("source", "packets"):
        directory = Path(config[field]).resolve(strict=True)
        with TemporaryDirectory(prefix=".site-check-", dir=directory):
            pass
    token = Path(config["token_file"])
    if token.stat().st_mode & 0o077 or len(token.read_text().strip()) < 32:
        raise PermissionError("The token must be private and present")
    for command in ("vision", "heif"):
        if not os.access(config[command], os.X_OK):
            raise FileNotFoundError(command)


def process_one(config, state):
    with submit(config, "") as response:
        if response.status == 204:
            return False
        job_id = response.headers.get("X-Project-ID", "")
        extension = response.headers.get("X-Project-Extension", "")
        prefix_size = int(response.headers.get("X-Project-Metadata-Length", "0"))
        if (not ID.fullmatch(job_id) or not 0 <= prefix_size <= site_applications.MAX_METADATA
                or extension not in EXTENSIONS and not (extension == "none" and prefix_size)):
            raise ValueError("Invalid delivery metadata")
        prefix = response.read(prefix_size)
        data = response.read(MAX_BYTES + 1)
        checksum = sha256(prefix)
        checksum.update(data)
        if (len(prefix) != prefix_size or len(data) > MAX_BYTES or (extension == "none") != (not data)
                or checksum.hexdigest() != response.headers.get("X-Project-SHA256")):
            raise ValueError("Delivery checksum mismatch")
        form = site_applications.normalize(json.loads(prefix), extension) if prefix else None
        received = (datetime.fromtimestamp(float(response.headers["X-Project-Created"]), timezone.utc).isoformat()
                    if form else None)
    done = state / (job_id + ".json")
    if done.exists():
        ended = json.loads(done.read_text())["state"]
    elif form and form["kind"] != "project":
        ended = "delivered"
    else:
        if form:
            store_application(state, job_id, form, received, extension, data, "queued")
        with TemporaryDirectory(prefix="project-", dir=state) as folder:
            job = Path(folder).resolve()
            original = job / ("input." + extension)
            original.write_bytes(data)
            try:
                run_recognition(job, original, config)
            except (subprocess.SubprocessError, ValueError):
                ended = "review"
            else:
                ended = store_application_recognition(state, job_id, job) if form else publish(job, job_id, config)
            if ended == "review" and not form:
                store_for_review(state, job_id, extension, data)
    if form:
        store_application(state, job_id, form, received, extension, data, ended)
    if not done.exists():
        atomic_json(done, {"state": ended})
    with closing(submit(config, "/" + job_id + "/" + ended, "POST")) as response:
        if not json.load(response).get("accepted"):
            raise ValueError("Queue did not confirm delivery")
    print("Project " + ended, flush=True)
    return True


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    state = args.config.resolve().parent / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    lock = (state / "worker.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    preflight(config)
    while True:
        try:
            did_work = process_one(config, state)
        except (OSError, RuntimeError, ValueError) as error:
            print(type(error).__name__, file=sys.stderr, flush=True)
            if args.once:
                raise SystemExit(1)
            did_work = False
        if args.once:
            break
        if not did_work:
            time.sleep(15)
