"""Build the offline memory table pack from a checked-out mtkclient tree and OEM snapshots.

Run from the development workspace with python -m ops.gx_preloader_library.
No USB, no remote access. No firmware executables are part of the output pack.
"""
import base64
import csv
from collections import Counter, defaultdict
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
import zlib

from pro3 import preloaders as library, trust

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "build/gx-library"
PROJECT = "f591dcffa90684ea6e6973c373dd06a8a0a5c640"
CHIPS = {code.lower(): p["platform"]
         for p in trust.verify((ROOT/"pro3/catalog.json").read_bytes(), "catalog")["models"]
         for code in p["projects"]}
GOOGLE = defaultdict(set)
for brand, name, device, model in list(csv.reader((DATA/"supported_devices.csv").read_text("utf-16").splitlines()))[1:]:
    if brand:
        for key in (device, model):
            GOOGLE[key.casefold()].add((brand, name, model))

# A short shared board ID by itself is not evidence that the hardware is the same.
# Only add retail names for a distinctive exact identifier, never for a SoC match.
STRONG = {"begonia", "cactus", "cereus", "dandelion", "lancelot", "shiva", "rosemary", "begoniain",
          "bali", "fiji", "lima", "kungfu_m", "l18011", "k350t", "bomb", "bnd8163_tb_n",
          "tit-al00", "oppo72_13076", "t758_dg_a67t_n", "cp3505i", "cp8298_m02",
          "p182a10", "s5030", "s5250", "s5254", "v2600cn", "v3740", "v3913", "v3953", "v3961",
          "v3971", "w-v600", "nx535j", "nx541j", "nx573j", "nx575j", "m6t", "a01core"}
XIAOMI = {"xiaomi", "poco", "redmi", "mi"}
REGION = {"China": "Китай", "Global": "Глобальная", "EEA": "Европа", "India": "Индия",
          "Indonesia": "Индонезия", "Japan": "Япония", "Korea": "Корея", "Russia": "Россия",
          "Taiwan": "Тайвань", "Turkey": "Турция"}


def local_labels(title):
    results = [REGION.get(title.split()[-1], ""), "Сяоми", "Ксиаоми"]
    for brand, local in (("redmi", "Редми"), ("poco", "Поко"), ("note", "Ноут")):
        if brand in title.casefold():
            results.append(local)
    return [s for s in results if s]


def compact(text):
    return " ".join(text.replace("_", " ").split())


def retail(brand, name):
    return name if name.casefold().startswith(brand.casefold()) else f"{brand} {name}".strip()


def google_labels(ident, brands=()):
    hits = sorted(GOOGLE[ident.casefold()])
    if brands:
        hits = [r for r in hits if r[0].casefold() in brands]
    if not hits or not brands and len({r[0] for r in hits}) != 1:
        return "", (), ()
    names = {retail(b, n).casefold(): retail(b, n) for b, n, _ in hits if n and n.casefold() != b.casefold()}
    return hits[0][0], tuple(names.values()), tuple(sorted({r[2] for r in hits if r[2]}))


def description(files, board):
    stems = [re.sub(r"_[A-F0-9]{10}$", "", Path(name).stem) for name in files]
    clean = [re.sub(r"^(?:\d{4}_)?preloader_|_preloader$|\.bin$", "", s, flags=re.I) for s in stems]
    display = max(clean, key=len).strip()
    tokens = " ".join(clean+[board])
    low = tokens.casefold()
    platform = re.search(r"(?<!\d)(?:mt)?(6[5789]\d\d|8[1367]\d\d)(?!\d)", low)
    chip = CHIPS.get(board.casefold(), "")
    if not chip and platform and re.search(r"(?:mt|oppo|vivo_|bbk|rlk|lava|aeon|hct|hq|wt|asus|meizu)" + platform[1], low):
        chip = "MT"+platform[1]
    matches = [(s.lower(), ()) for s in (board, *clean) if s.casefold() in STRONG]
    for pattern, prefix, maker in (
            (r"([ab][13]-[a-z0-9]{3,8})", "", "acer"),
            (r"(bv[0-9]{4})", "", "blackview"),
            (r"(a022f|m013f)", "SM-", "samsung"),
            (r"tb(7305[fx])", "Lenovo TB-", "lenovo"),
            (r"viv(\d{4})", "vivo ", "vivo"),
            (r"(?:tec|tecno)([a-z][a-z0-9]{1,5})", "TECNO-", "tecno"),
            (r"it([as]\d\d[a-z]?)", "itel-", "itel"),
            (r"doog(x\d+)", "", "doogee"),
            (r"(fs\d{3})", "", "fly")):
        for token in re.findall(r"(?:^|[ _])"+"(?:"+pattern+")"+r"(?=[ _]|$)", low):
            matches.append((prefix+token, {maker}))
    if "mrdlx3" in low:
        matches.append(("MRD-LX3", {"huawei"}))
    for found in re.findall(r"(?<![a-z0-9])(x\d{3,4}[a-z]?)(?![a-z0-9])", low):
        if "letv" not in low and ("infinix" in low or re.search(found+r"_(?:h\d|go)", low)):
            matches.append(("Infinix-"+found, {"infinix"}))
    for found in re.findall(r"(?<![a-z0-9])([bciklp][abdefg][0-9]{1,2}[a-z]?)(?![a-z0-9])", low):
        if any(s in low for s in ("_h", "spark", "camon", "tecno")):
            matches.append(("TECNO-"+found, {"tecno"}))
    if "itel" in low:
        matches += [("itel "+s, {"itel"}) for s in re.findall(r"(?:^| )([aps]\d\d[a-z]*)_itel", low)]
    for key, brands in matches:
        brand, names, aliases = google_labels(key, brands)
        if names:
            title = " / ".join(names[:2])
            if "a022f" in low or "m013f" in low:
                title += "  ·  " + key.upper()
            return (title, brand, chip, sorted(set((*aliases, *names, key))))
    # Descriptive file labels are preserved without inferring a retail model.
    brands = [("realme", "realme"), ("nazro", "realme"), ("_itel", "itel"), ("infinix", "Infinix"),
              ("spark", "TECNO"), ("camon", "TECNO"), ("tecno", "TECNO"), ("redmi", "Redmi"),
              ("oppo", "OPPO"), ("meizu", "Meizu"), ("lge", "LG"), ("asus", "ASUS"),
              ("vivo", "vivo"), ("samsung", "Samsung"), ("coolpad", "Coolpad"), ("alcatel", "Alcatel"),
              ("moto_", "Motorola"), ("hisense", "Hisense"), ("lava", "Lava"), ("letv", "LeTV"),
              ("philips", "Philips"), ("lenovo", "Lenovo"), ("huawei", "Huawei"), ("oukitel", "Oukitel"),
              ("gionee", "Gionee"), ("ulefone", "Ulefone"), ("gfive", "G'Five"), ("symphony", "Symphony"),
              ("bq_aquaris", "BQ"), ("neffos", "Neffos"), ("just5", "Just5"), ("meitu", "Meitu"),
              ("bbk", "BBK"),
              ("zte", "ZTE"), ("doogee", "Doogee"), ("wiko", "Wiko"), ("archos", "Archos")]
    brand = next((title for needle, title in brands if needle in low), "Платы")
    title = compact(display).replace("preloader ", "").replace("Preloader ", "")
    if not title or title.casefold() in ("preloader", board.casefold()) or title == compact(board):
        title = "Проект " + board
    if brand != "Платы" and brand.casefold() not in title.casefold():
        title = brand+"  ·  "+title
    if brand=="realme":
        name = re.search(r"realme[_ ]([a-z0-9]+)",tokens,re.I)
        if name:title = "realme "+name[1]
    elif brand=="OPPO":
        name = re.search(r"(?:^|[_ ])(a7x|a15s|f11_pro|a3|a91|a83|f1s|f7|a5s|f9pro|f17_pro|reno_z|reno_2f)(?:_| |$)",tokens,re.I)
        if name:title = "OPPO "+compact(name[1])
    return title, brand, chip, []


def row_hash(data):
    return sha256(data).hexdigest()


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        for record in rows:
            writer.writerow([("'" if str(x).startswith(("=", "+", "-", "@")) else "")+str(x) for x in record])


def make():
    tables, profiles, skipped, stock = {}, [], [], []
    dates = {}
    def add(emi, title, code, brand, build, source, variant, chip, names, aliases):
        brand = {"oppo": "OPPO", "tecno": "TECNO", "vivo": "vivo", "itel": "itel"}.get(brand.casefold(), brand)
        key = row_hash(emi)
        tables[key] = base64.b64encode(emi).decode()
        profiles.append(dict(digest=key, title=title, code=code, brand=brand, build=build, source=source,
                             variant=variant, chip=chip, names=sorted(names), aliases=sorted(aliases)))

    packages = 0
    for p in sorted((DATA/"factory").glob("*/info.json")):
        info = json.loads(p.read_bytes())
        packages += 1
        code = info["codename"].split("_")[0]
        if not info["files"]:
            continue
        assert info["link"].startswith("https://cdnorg.d.miui.com/")
        title = info["name"].strip(" '\"")
        dates[(code,info["version"])] = info["date"]
        by_table = defaultdict(list)
        for record in info["files"]:
            name = record["name"]
            assert re.fullmatch(r"[a-z0-9_.-]+", name)
            raw = (p.parent/name).read_bytes()
            assert len(raw) == record["length"] and row_hash(raw) == record["sha256"]
            assert record["origin"] in ("payload-sha256", "zip-crc")
            emi = None
            try:
                emi = library.table_bytes(raw)
            except ValueError as exc:
                skipped.append((p.parent.name, name, str(exc)))
            else:
                by_table[emi].append(name)
            stock.append((title, code, info["version"], info["date"], str((p.parent/name).relative_to(DATA)),
                          len(raw), row_hash(raw), record["origin"], row_hash(emi) if emi else "", info["link"]))
        for emi, files in by_table.items():
            brand = next((item for item in ("POCO", "Redmi", "Xiaomi") if title.casefold().startswith(item.casefold())), "Xiaomi")
            # Multiple products can share the same codename. Do not mix model numbers.
            aliases = {m for b,n,m in GOOGLE[code.casefold()] if b.casefold() in XIAOMI
                       and n and " " not in m and any(x.isdigit() for x in m)
                       and re.search(r"(?<!\w)"+re.escape(n)+r"(?!\w)", title, re.I)}
            labels = []
            for name in files:
                label = Path(name).stem.replace("preloader_", "").upper()
                labels.append({"PRELOADER": "IMG", "EMMC": "eMMC"}.get(label, label))
            add(emi, title, code, brand, info["version"], "Xiaomi OTA", " / ".join(sorted(set(labels))),
                CHIPS.get(code, ""), files, [info["codename"], *aliases, *local_labels(title)])
    by_table = defaultdict(list)
    tree = json.loads((DATA/"mtk-tree.json").read_bytes())
    assert tree["sha"] == PROJECT and not tree["truncated"]
    for entry in tree["tree"]:
        path = Path(entry["path"])
        if path.parent.as_posix() != "mtkclient/Loader/Preloader":
            continue
        raw = (ROOT/path).read_bytes()
        # Git's standard blob ID verifies the local file against the pinned tree.
        assert sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest() == entry["sha"]
        if any(token in path.name.casefold() for token in ("patch", "bypass", "_fix", "noauth", "no_auth")):
            skipped.append(("mtkclient", path.name, "Не заводской вариант"))
            continue
        try:
            emi = library.table_bytes(raw)
        except ValueError as exc:
            skipped.append(("mtkclient", path.name, str(exc)))
        else:
            by_table[emi].append(path.name)
    for emi, files in by_table.items():
        board, _, _ = library.table_info(emi)
        title, brand, chip, aliases = description(files, board)
        add(emi, title, board, brand, "", "mtkclient", row_hash(emi)[:8].upper(), chip, files, aliases)
    profiles.sort(key=lambda r: dates.get((r["code"],r["build"]), ""), reverse=True)
    profiles.sort(key=lambda r: (r["source"] != "Xiaomi OTA", r["brand"] == "Платы", r["title"].casefold()))
    doc = dict(format=1, profiles=profiles, tables=tables)
    raw = zlib.compress(json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(), 9)
    library.PACK_SHA = row_hash(raw)
    decoded, _ = library.decode(raw)
    (ROOT/library.PACK_NAME).write_bytes(raw)
    module = Path(library.__file__)
    text, changes = re.subn(r'^PACK_SHA = "[a-z0-9]+"', 'PACK_SHA = "'+row_hash(raw)+'"', module.read_text("utf8"), flags=re.M)
    assert changes == 1
    module.write_text(text, encoding="utf8", newline="\n")
    write_csv(DATA/"Profiles.csv", [("Модель или обозначение платы", "Код", "Проект DRAM", "Сборка", "Группа",
              "Файлы", "Источник", "Вариант", "Платформа", "Версия EMI", "Записей", "SHA-256 EMI", "Ограничение",
              "Дополнительные обозначения")] +
              [(p.title, p.code, p.project, p.build, p.brand, " / ".join(p.names), p.source, p.variant,
                p.chip, p.version, p.count, p.digest, p.limitation, " / ".join(p.aliases)) for p in decoded.values()])
    write_csv(DATA/"Stock.csv", [("Модель и регион", "Код", "Прошивка", "Дата", "Путь", "Байты", "SHA-256",
              "Сверка с источником", "SHA-256 EMI при наличии", "Источник")] + stock)
    write_csv(DATA/"Excluded.csv", [("Пакет", "Файл", "Причина")] + skipped)
    print("Inspected", packages, "OEM packages.", len(stock), "images,", len({s[1] for s in stock}), "codes.")
    print("Source checks", Counter(s[7] for s in stock), "unique stock", len({s[6] for s in stock}))
    print("Profiles", len(decoded), "tables", len(tables), "sources", Counter(p.source for p in decoded.values()))
    print("Distinct stock supported",len({p.code for p in decoded.values() if p.stock}))
    print("Available / reference",Counter("reference" if p.limitation else "available" for p in decoded.values()))
    print("Excluded", len(skipped), Counter(e[0] == "mtkclient" for e in skipped))
    print("Brands", Counter(p.brand for p in decoded.values()).most_common(15))
    print("Bytes", len(raw), row_hash(raw))


if __name__ == "__main__":
    make()
