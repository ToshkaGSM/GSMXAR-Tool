"""Receive the operator's encrypted site export, without placing keys in arguments."""
import getpass
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.request


ROOT = Path(os.environ["LOCALAPPDATA"]) / "GSMXAR-Migration"
OPENSSL = Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
BASE = "https://gsmxar.online/api/uploads/"
DBS = ("gsmxar.db", "moderation.db", "mtkguard.sqlite3")
EXPECTED = ("root/gsmxar_backend/main.py", "root/gsmxar_backend/.env",
            "root/gsmxar_backend/uploads", "opt/mtkguard/mtkguard_server.py",
            "etc/nginx/nginx.conf", "etc/systemd/system/gsmxar.service",
            "etc/systemd/system/mtkguard.service")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(digest, target):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Нужны все 64 символа SHA-256.")
    client = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(BASE + digest + ".bin", headers={"Cache-Control": "no-store"})
    with client.open(req, timeout=90) as response, target.open("xb") as out:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}")
        total = 0
        while block := response.read(1024 * 1024):
            total += len(block)
            if total > 16 * 1024**3:
                raise ValueError("Размер превышает 16 ГиБ. Проверьте архив на сервере.")
            out.write(block)
            print(f"\rПолучено {total / 1024**2:.1f} МиБ", end="", flush=True)
    print()


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def database(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        db.execute("pragma trusted_schema=off")
        if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Ошибка проверки SQLite " + path.name)
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        if not tables or (path.name == "gsmxar.db" and "reviews" not in tables):
            raise ValueError("Проверьте состав таблиц " + path.name)
        return {name: db.execute(f'select count(*) from "{name}"').fetchone()[0]
                for name in ("reviews", "users", "orders") if name in tables}
    finally:
        db.close()


def verify(folder):
    site = folder / "site.tgz"
    found = set()
    counts = {}
    with gzip.open(site, "rb") as stream:
        while stream.read(1024 * 1024):
            pass
    with tarfile.open(site, "r|gz") as archive:
        for item in archive:
            if item.name in EXPECTED and (item.isfile() or item.isdir()):
                found.add(item.name)
            if item.name not in DBS:
                continue
            if not item.isfile() or not item.size:
                raise ValueError("Некорректный снимок " + item.name)
            path = folder / item.name
            with archive.extractfile(item) as src, path.open("xb") as out:
                shutil.copyfileobj(src, out)
            counts[item.name] = database(path)
    if "gsmxar.db" not in counts:
        raise ValueError("Не найден снимок gsmxar.db")
    missing = [n for n in DBS + EXPECTED if n not in counts and n not in found]
    return {"tables": counts, "missing": missing, "sha256": {
        n: sha256(folder / n) for n in ["site.tgz", *counts]}}


def receive(folder, password, digest, downloader=fetch):
    enc = folder / "site.enc"
    downloader(digest, enc)
    if sha256(enc) != digest:
        raise ValueError("SHA-256 не совпадает. Расшифровка отменена.")
    print("SHA-256 совпал. В VNC теперь можно нажать Enter, чтобы убрать ссылку.", flush=True)
    result = subprocess.run([str(OPENSSL), "enc", "-d", "-aes-256-cbc", "-iter", "600000",
                             "-pass", "stdin", "-in", str(enc), "-out", str(folder / "site.tgz")],
                            input=password.encode("ascii") + b"\n", capture_output=True)
    if result.returncode:
        raise ValueError("Не удалось расшифровать. Сверьте пароль и команду OpenSSL.")
    report = verify(folder)
    report["sha256"]["site.enc"] = digest
    (folder / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    enc.unlink()
    return report


def main():
    if not ROOT.is_dir() or not OPENSSL.is_file():
        raise FileNotFoundError("Не найден каталог копий или OpenSSL из Git для Windows.")
    print("GSMXAR | Резервная копия через VNC")
    print("Новый архив — нажмите Enter. Для повтора введите прежний пароль архива.")
    password = getpass.getpass("Пароль архива или Enter > ")
    if not password:
        alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
        password = "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(5))
        print("Введите этот пароль в OpenSSL на VPS дважды, включая дефисы.")
        print("Сохраните его до проверки копии. Не отправляйте его в чат.")
        print("\n    " + password + "\n")
    digest = ""
    while len(digest) != 64:
        data = input(f"SHA-256 из VNC ({len(digest)}/64, можно по 16 символов) > ")
        data = "".join(data.split()).lower()
        if not re.fullmatch("[0-9a-f]+", data) or len(digest + data) > 64:
            print("Ввод SHA-256 сброшен. Используйте цифры и буквы a–f.")
            digest = ""
        else:
            digest += data
    input("После запуска команды ln в VNC нажмите Enter ЗДЕСЬ для скачивания > ")
    dest = ROOT / ("VPS-" + digest[:16])
    if dest.exists():
        raise FileExistsError("Папка уже есть, проверьте её " + str(dest))
    with tempfile.TemporaryDirectory(dir=ROOT, prefix="receiving-") as tmp:
        work = Path(tmp) / "backup"
        work.mkdir()
        report = receive(work, password, digest)
        work.rename(dest)
    print("Копия сохранена в", dest)
    for db, counts in report["tables"].items():
        print(db, "integrity_check OK", counts)
    if report["missing"]:
        print("В архиве отсутствуют", ", ".join(report["missing"]))
    if not report["tables"]["gsmxar.db"]["reviews"]:
        print("ВНИМАНИЕ. Отзывов нет, проверьте исходную базу!")
    print("SHA-256 site.tgz", report["sha256"]["site.tgz"])
    print("Сверьте число отзывов с VNC. Не отключайте старый VPS до проверки переноса.")


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print("\nКопия не подтверждена.", str(error))
        print("Уберите ссылку клавишей Enter в VNC. Исходные данные оставьте на VPS.")
        sys.exit(1)
