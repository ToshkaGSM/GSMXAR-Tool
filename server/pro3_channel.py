"""Read-only, loopback-only software and DA catalog service behind Guard's HTTPS origin."""
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import sqlite3
import time

from pro3.trust import verify, validate_file, META_LIMIT


ROOT = Path("/srv/mtkclient-v3")
DB = Path("/var/lib/mtkguard/mtkguard.sqlite3")
IDLE = 100
ROUTES = {"/release.json": "release", "/catalog.json": "catalog"}


def authenticated(db, headers, now):
    tokens = headers.get_all("Authorization", [])
    ids = headers.get_all("X-MTK-Hwid", [])
    if len(tokens) != 1 or len(ids) != 1:
        return False
    token = re.fullmatch(r"Bearer ([a-zA-Z0-9_-]{43})", tokens[0])
    if not token or not re.fullmatch(r"[a-zA-Z0-9_-]{8,48}", ids[0]):
        return False
    # mode=ro reads the live WAL. immutable=1 would miss revocations.
    with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        result = con.execute(
            "SELECT 1 FROM sessions WHERE token=? AND hwid=? AND kill=0 AND last_seen BETWEEN ? AND ?",
            (token[1], ids[0].upper(), now-IDLE, now+5)).fetchone()
        return result is not None


def metadata(root, role):
    path = root / (role+".json")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > META_LIMIT:
        raise FileNotFoundError(role)
    blob = path.read_bytes()
    return verify(blob, role, current=(0, 0, 0)), blob


def advertised(root):
    for role in ("release", "catalog"):
        try:
            payload = metadata(root, role)[0]
        except (FileNotFoundError, ValueError):
            continue
        if role == "release":
            yield payload["file"]
        else:
            for model in payload["models"]:
                yield model["da"]
                if model["auth"]:
                    yield model["auth"]


def byte_range(header, size):
    if not header:
        return 0, size-1
    match = re.fullmatch(r"bytes=([0-9]{1,14})-([0-9]{0,14})", header)
    if not match:
        raise ValueError()
    first = int(match[1])
    last = min(size - 1, int(match[2]) if match[2] else size - 1)
    if last < first:
        raise ValueError()
    return first, last


def audit(root, *, release=False):
    """Run as the service user before activating a new snapshot."""
    data, _ = metadata(root, "catalog")
    if release or (root / "release.json").exists():
        metadata(root, "release")
    files = {d["sha256"]: d for d in advertised(root)}
    for digest, desc in files.items():
        validate_file(root / "files" / digest, desc)
    return len(data["models"]), len(files)


class Channel(BaseHTTPRequestHandler):
    server_version = "MTK-Pro"
    sys_version = ""
    timeout = 40

    def log_message(self, *args):
        pass  # never log credentials, hardware IDs or request paths

    def respond(self, code, size=0, kind="application/octet-stream", extra=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()

    def do_HEAD(self):
        self.serve(head=True)

    def do_GET(self):
        self.serve(head=False)

    def serve(self, head):
        root, db = self.server.root, self.server.db
        if self.path == "/health":
            self.respond(204)
            return
        if self.path not in ROUTES and not re.fullmatch(r"/files/[0-9a-f]{64}", self.path):
            self.respond(404)
            return
        try:
            if not authenticated(db, self.headers, int(time.time())):
                self.respond(401)
                return
            if self.path in ROUTES:
                _, data = metadata(root, ROUTES[self.path])
                self.respond(200, len(data), "application/json")
                if not head:
                    self.wfile.write(data)
                return
            name = self.path.split("/")[-1]
            desc = next((d for d in advertised(root) if d["sha256"] == name), None)
            if not desc:
                self.respond(404)
                return
            path = root / "files" / name
            if path.is_symlink() or not path.is_file():
                self.respond(404)
                return
            with path.open("rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size != desc["size"]:
                    self.respond(503)
                    return
                header = self.headers.get("Range")
                try:
                    first, last = byte_range(header, size)
                except ValueError:
                    self.respond(416, extra=[("Content-Range", f"bytes */{size}")])
                    return
                extra = [("Accept-Ranges", "bytes"), ("ETag", f'"{name}"')]
                if header:
                    extra.append(("Content-Range", f"bytes {first}-{last}/{size}"))
                self.respond(206 if header else 200, last-first+1, extra=extra)
                if not head:
                    try:
                        self.connection.sendfile(f, first, last-first+1)
                    except OSError:
                        self.close_connection = True
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except FileNotFoundError:
            self.respond(404)
        except (sqlite3.Error, OSError, ValueError):
            self.respond(503)


def channel(root=ROOT, db=DB, port=8711):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Channel)
    httpd.root, httpd.db = Path(root), Path(db)
    return httpd


if __name__ == "__main__":
    audit(ROOT)
    with channel() as service:
        service.serve_forever()
