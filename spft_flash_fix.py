"""
spft_flash_fix.py — исправленная логика прошивки по Scatter для SPFTCenterWidget.

КОРЕНЬ ПРОБЛЕМЫ
================
Старый код звал:   mtk.py w <имя_раздела> <файл>
mtkclient на это делает detect_partition(name) -> читает GPT с устройства и
ищет раздел ПО ИМЕНИ в таблице разделов.

Отсюда все три жалобы:
  1. preloader  — его НЕТ в GPT (он лежит в аппаратной области boot1 eMMC /
                  LU1 UFS), поэтому detect_partition возвращает "не найден".
  2. pgpt/sgpt  — это сами заголовки GPT (primary/secondary), а не запись
                  ВНУТРИ GPT, их тоже нельзя найти по имени в GPT.
  3. boot_a/boot_b (A/B слоты) — если устройство в BROM и GPT ещё не прочитан,
                  либо имя чуть отличается, поиск по имени падает.

Совет Gemini «сделать их 0x0» — мусор. Правильно, как делает сам SP Flash Tool:
НЕ искать раздел по имени, а писать по АДРЕСУ из scatter-файла.

РЕШЕНИЕ
=======
  * preloader      -> w preloader <файл> --parttype boot1   (аппаратный регион)
  * pgpt / gpt     -> wo 0x0 <len> <файл>                    (пишем GPT на offset 0)
  * sgpt           -> пропускаем (вторичный GPT восстанавливается сам; его адрес
                     в scatter часто = 0xFFFFFFFFFFFFFFFF, писать по нему нельзя)
  * всё остальное  -> wo <linear_start_addr> <len> <файл>    (сырой адрес из scatter)
    (boot_a, boot_b, super, system, vendor ... — слот-независимо, по адресу)

Все команды выполняются в ОДНОЙ DA-сессии через `multi`, поэтому телефон
входит в режим загрузки один раз. Образы копируются во временную папку с
ASCII-именами, т.к. mtk.py `multi`/`script` режут строку по пробелам и путь с
пробелом/кириллицей сломал бы разбор.
"""

import os
import re
import shutil
import tempfile

# Эти имена требуют спец-обработки (не ищем в GPT по имени)
PRELOADER_NAMES = {"preloader"}
GPT_PRIMARY_NAMES = {"pgpt", "gpt", "ppt"}
GPT_SECONDARY_NAMES = {"sgpt"}

# Сентинел-адрес «конец диска» в некоторых scatter — по нему писать нельзя
_SENTINEL_ADDR = {0xFFFFFFFFFFFFFFFF, 0xFFFFFFFF}


def _to_int(val, default=0):
    if val is None:
        return default
    s = str(val).strip()
    try:
        return int(s, 16) if s.lower().startswith("0x") else int(s)
    except Exception:
        return default


def build_scatter_flash_plan(rows):
    """
    rows: список словарей {name, addr, file} — уже отмеченные галочкой строки,
          где file существует на диске.
    Возвращает (plan, skipped):
      plan    — список (kind, name, addr, file) готовых к прошивке операций
      skipped — список (name, причина) пропущенного
    """
    plan = []
    skipped = []
    for r in rows:
        name = r["name"].strip()
        lname = name.lower()
        addr = _to_int(r.get("addr"), 0)
        f = r["file"]

        if lname in GPT_SECONDARY_NAMES:
            skipped.append((name, "вторичный GPT восстанавливается автоматически"))
            continue
        if lname in PRELOADER_NAMES:
            plan.append(("preloader", name, 0, f))
            continue
        if lname in GPT_PRIMARY_NAMES:
            plan.append(("gpt", name, 0, f))
            continue
        if addr in _SENTINEL_ADDR:
            skipped.append((name, f"адрес-сентинел {hex(addr)} в scatter"))
            continue
        plan.append(("offset", name, addr, f))
    return plan, skipped


def stage_images(plan, work_root):
    """
    Копирует образы в ASCII-папку и строит список подкоманд mtk.py.
    Возвращает (staging_dir, subcommands, name_map):
      subcommands — строки вида 'wo 0x.. 0x.. boot_a.img' /
                    'w preloader preloader.bin --parttype boot1'
      name_map    — {ascii_basename_lower: имя_раздела} для подсчёта/подписей.

    PRELOADER пишется в ДВЕ копии: boot1 (основная) + boot2 (резервная) —
    как preloader/preloader_backup в AMT. BROM при повреждённой основной копии
    грузится с резервной, поэтому телефон оживает даже после обрыва.
    """
    staging = os.path.join(work_root, "_mtkflash_tmp")
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    subcmds = []
    name_map = {}
    preloader_path = None
    used = set()
    for kind, name, addr, src in plan:
        # безопасное ASCII-имя без пробелов
        base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(src)) or "img.bin"
        dst_name = base
        n = 1
        while dst_name in used:
            dst_name = f"{n}_{base}"
            n += 1
        used.add(dst_name)
        name_map[dst_name.lower()] = name
        dst = os.path.join(staging, dst_name)
        # hardlink быстрее и не дублирует большие образы (super.img ~ГБ);
        # если ФС/том не позволяет (разные диски, FAT) — обычное копирование.
        try:
            os.link(src, dst)
        except Exception:
            shutil.copy2(src, dst)

        size = os.path.getsize(src)
        if kind == "preloader":
            # основная копия (boot1) + резервная (boot2) из одного файла
            subcmds.append(f"w preloader {dst_name} --parttype boot1")
            subcmds.append(f"w preloader {dst_name} --parttype boot2")
            preloader_path = dst  # для --preloader (DRAM/EMI конфиг устройства)
        elif kind == "gpt":
            subcmds.append(f"wo 0x0 {hex(size)} {dst_name}")
        else:  # offset
            subcmds.append(f"wo {hex(addr)} {hex(size)} {dst_name}")
    return staging, subcmds, name_map, preloader_path


if __name__ == "__main__":
    # мини-самопроверка логики без устройства
    demo = [
        {"name": "preloader", "addr": "0x0", "file": __file__},
        {"name": "pgpt", "addr": "0x0", "file": __file__},
        {"name": "boot_a", "addr": "0x800000", "file": __file__},
        {"name": "boot_b", "addr": "0x4800000", "file": __file__},
        {"name": "super", "addr": "0x10000000", "file": __file__},
        {"name": "sgpt", "addr": "0xFFFFFFFFFFFFFFFF", "file": __file__},
    ]
    plan, skipped = build_scatter_flash_plan(demo)
    staging, cmds, name_map, preloader_path = stage_images(plan, tempfile.gettempdir())
    print("PLAN:")
    for c in cmds:
        print("  mtk.py " + c)
    print("SKIPPED:", skipped)
    print("NAME_MAP:", name_map)
    print("PRELOADER:", preloader_path)
    shutil.rmtree(staging, ignore_errors=True)
