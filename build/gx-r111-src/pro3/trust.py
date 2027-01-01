"""Signature, scope, timestamp, content and transport checks for Pro 3.

Metadata never supplies a URL, a filename to install or an executable command.
The owner signs releases and equipment profiles with different offline keys.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import time
import urllib.error
import urllib.request
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import SERVER, RELEASE
from .public import PUBLIC

META_LIMIT = 1024 * 1024
MAX_RELEASE = 512 << 20
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
DIGEST = re.compile("[0-9a-f]{64}")
PLATFORM = re.compile("MT[0-9]{4,5}[A-Z]?")
VERSION = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})", re.ASCII)


class ChannelError(ValueError):
    pass


def require(condition, reason="Повреждены данные канала GSMXAR Tool."):
    if not condition:
        raise ChannelError(reason)


def canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def message(role, payload):
    return b"MTKClientPro:3:win64:" + role.encode("ascii") + b"\x00" + canonical(payload)


def version(text):
    require(type(text) is str and VERSION.fullmatch(text), "Некорректная версия.")
    return tuple(map(int, text.split(".")))


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def descriptor(path):
    p = Path(path)
    return {"size": p.stat().st_size, "sha256": sha(p)}


def validate_descriptor(d, limit):
    require(type(d) is dict and set(d) == {"sha256", "size"})
    require(type(d["size"]) is int and 0 < d["size"] <= limit and
            type(d["sha256"]) is str and DIGEST.fullmatch(d["sha256"]))


def validate_file(path, desc, *, exe=False):
    p = Path(path)
    validate_descriptor(desc, MAX_RELEASE)
    require(not p.is_symlink() and p.is_file() and p.stat().st_size == desc["size"],
            "Файл получен не полностью.")
    require(sha(p) == desc["sha256"], "Контрольная сумма SHA-256 не совпадает. Файл отклонён.")
    if exe:
        check_pe(p)
    return p


def check_pe(p):
    with p.open("rb") as f:
        head = f.read(64)
        require(len(head) == 64 and head[:2] == b"MZ", "Файл не является Windows EXE.")
        address = struct.unpack_from("<I", head, 60)[0]
        require(64 <= address <= 1 << 20)
        f.seek(address)
        pe = f.read(26)
        require(len(pe) == 26 and pe[:6] == b"PE\0\0\x64\x86" and pe[24:] == b"\x0b\x02",
                "Требуется EXE для Windows x64.")


def clean_text(text, limit):
    return (type(text) is str and 0 < len(text) <= limit and
            all(c.isprintable() for c in text) and "<" not in text and ">" not in text)


def validate_profile(row):
    require(type(row) is dict and set(row) == {"id", "model", "platform", "projects", "da", "auth",
                                              "bundled", "origin", "tested"})
    require(isinstance(row["id"], str) and ID.fullmatch(row["id"]))
    require(clean_text(row["model"], 100) and clean_text(row["origin"], 160))
    require(isinstance(row["platform"], str) and PLATFORM.fullmatch(row["platform"]))
    require(type(row["projects"]) is list and len(row["projects"]) <= 15 and
            all(clean_text(t, 64) for t in row["projects"]))
    require(type(row["tested"]) is bool and (not row["tested"] or row["projects"]))
    require(row["bundled"] in ("", "MTK_DA_V5.bin", "MTK_DA_V6.bin", "MTK_AllInOne_DA_mt6590.bin"))
    validate_descriptor(row["da"], 128 << 20)
    if row["auth"] is not None:
        validate_descriptor(row["auth"], 8 << 20)
        require(row["projects"], "Для адресной пары DA/Auth обязательно имя проекта.")


def _unique_pairs(pairs):
    d = dict(pairs)
    require(len(pairs) == len(d))
    return d


def verify(blob, role, *, now=None, current=RELEASE, floor=0):
    require(isinstance(blob, bytes) and 0 < len(blob) <= META_LIMIT and role in PUBLIC)
    try:
        box = json.loads(blob, object_pairs_hook=_unique_pairs)
        require(type(box) is dict and set(box) == {"payload", "signature"})
        payload = box["payload"]
        sig = base64.b64decode(box["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC[role], validate=True)).verify(sig, message(role, payload))
        common = {"schema", "kind", "serial", "issued", "expires"}
        require(type(payload) is dict and payload["schema"] == 1 and payload["kind"] == role)
        require(all(type(payload[k]) is int for k in ("serial", "issued", "expires")))
        issued, expires = payload["issued"], payload["expires"]
        now = int(time.time()) if now is None else now
        require(issued-300 <= now < expires <= issued+366*86400, "Истёк срок подписи или неверные часы ПК.")
        require(payload["serial"] >= max(1, floor), "Получена устаревшая версия данных.")
        if role == "release":
            require(set(payload) == common | {"version", "notes", "file"})
            require(version(payload["version"]) >= current, "Откат на старую версию запрещён.")
            require(clean_text(payload["notes"], 700))
            validate_descriptor(payload["file"], MAX_RELEASE)
        else:
            require(set(payload) == common | {"models"})
            items = payload["models"]
            require(type(items) is list and len(items) <= 1500)
            for item in items:
                validate_profile(item)
            require(len({i["id"] for i in items}) == len(items))
        return payload
    except ChannelError:
        raise
    except (InvalidSignature, ValueError, TypeError, KeyError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ChannelError("Не удалось проверить цифровую подпись или формат данных.") from exc


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ChannelError("Сервер предложил перенаправление. Передача прервана.")


def _get(route, session, offset=0):
    require(re.fullmatch(r"(catalog|release)\.json|files/[a-f0-9]{64}", route))
    headers = {"Accept-Encoding": "identity", "User-Agent": "GSMXARTool/1 Windows-x64"}
    if session:
        token, hwid = session
        require(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", token) and re.fullmatch(r"[A-Za-z0-9_-]{8,48}", hwid),
                "Повторите вход в Guard.")
        headers.update({"Authorization": "Bearer " + token, "X-MTK-Hwid": hwid})
    if offset:
        headers["Range"] = f"bytes={offset}-"
    req = urllib.request.Request(SERVER + "/" + route, headers=headers)
    try:
        return urllib.request.build_opener(NoRedirect).open(req, timeout=15)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ChannelError("Войдите в Guard через интернет для доступа к файлам.") from None
        raise ChannelError(f"Сервис временно недоступен (HTTP {e.code}).") from None
    except OSError:
        raise ChannelError("Нет соединения с сервером GSMXAR.") from None


def get_metadata(role, session=None, floor=0):
    require(role in PUBLIC)
    with _get(role + ".json", session) as r:
        require(r.status == 200 and r.headers.get("Content-Encoding", "identity") == "identity")
        data = r.read(META_LIMIT + 1)
    return verify(data, role, floor=floor), data


def write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex)
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def download(desc, path, session, progress=None, *, exe=False):
    """Resume within a content-addressed staging directory. Never use a partial file."""
    validate_descriptor(desc, MAX_RELEASE)
    require(session, "Загрузка доступна после входа в Guard.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(desc["sha256"] + ".partial")
    require(not tmp.is_symlink() and not path.is_symlink())
    if path.exists():
        try:
            return validate_file(path, desc, exe=exe)
        except ChannelError:
            pass  # Only the verified temporary file may replace a damaged cache entry.
    size = desc["size"]
    offset = tmp.stat().st_size if tmp.exists() else 0
    if offset >= size:
        tmp.unlink()
        offset = 0
    if offset:
        require(tmp.stat().st_nlink == 1)
    with _get("files/" + desc["sha256"], session, offset) as r:
        if r.status == 200:
            offset = 0
            tmp.unlink(missing_ok=True)
        else:
            require(r.status == 206 and r.headers.get("Content-Range") == f"bytes {offset}-{size-1}/{size}",
                    "Сервер не подтвердил точку докачки.")
        require(r.headers.get("Content-Length") == str(size - offset) and
                r.headers.get("Content-Encoding", "identity") == "identity", "Размер ответа не совпал.")
        with tmp.open("ab" if offset else "xb") as f:
            require(f.tell() == offset)
            while offset < size:
                part = r.read(min(512 << 10, size - offset))
                require(part, "Загрузка прервалась. Следующая попытка продолжит с места остановки.")
                f.write(part)
                offset += len(part)
                if progress:
                    progress(offset, size)
            f.flush()
            os.fsync(f.fileno())
    try:
        validate_file(tmp, desc, exe=exe)
    except ChannelError:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)
    return path
