"""Generate a human-readable report from the actual signed channel, including verification status."""
from collections import defaultdict
from datetime import datetime, timezone
import re

from pro3.catalog import da_codes, platform_codes
from pro3.trust import verify,validate_file
from ops.v3_publish import LOADER, ROOT


def generate():
    data=verify((ROOT/"build/v3-channel/catalog.json").read_bytes(),"catalog")
    rows=data["models"]
    seen={}
    groups=defaultdict(list)
    for r in rows:
        digest=r["da"]["sha256"]
        if digest not in seen:
            da=validate_file(ROOT/"build/v3-channel/files"/digest,r["da"])
            seen[digest]=da_codes(da)
        if not platform_codes(r["platform"]).intersection(seen[digest]):
            raise ValueError(f'No chip record for {r["id"]}')
        if r["bundled"]:
            validate_file(LOADER/r["bundled"],r["da"])
        if r["auth"]:
            validate_file(ROOT/"build/v3-channel/files"/r["auth"]["sha256"],r["auth"])
        groups[r["bundled"] or digest].append(r)

    lines=["# Каталог агентов DA для MTKClient Pro","",
           f"Набор от {datetime.fromtimestamp(data['issued'],timezone.utc).strftime('%d.%m.%Y')} · "
           f"профилей {len(rows)} · платформ {len({r['platform'] for r in rows})} · "
           f"разных DA {len(groups)} · с Auth {sum(bool(r['auth']) for r in rows)} · "
           f"проверено на аппарате {sum(r['tested'] for r in rows)}","",
           "При выборе по чипу проверены контрольная сумма контейнера и наличие кода DA для платформы. "
           "Совместимость конкретной модели с ревизией агента определяется на устройстве. "
           "Встроенные агенты работают локально. Авторизация производителя может потребоваться отдельно.","",
           "## По модели","",
           "| Модель или семейство | Проект Scatter | Платформа | Файл DA | Auth | Проверка на аппарате |",
           "|---|---|---|---|---|---|"]
    def safe(text):
        return re.sub(r"[|\x60\[\]]","",text)
    for r in sorted(rows,key=lambda r:r["model"].casefold()):
        if r["id"]==r["platform"].lower():
            continue
        lines.append("| "+" | ".join([safe(r["model"]),", ".join(map(safe,r["projects"])) or "Только поиск",
                r["platform"],safe(r["bundled"] or r["origin"]),
                "В комплекте" if r["auth"] else "Нет","Да" if r["tested"] else "Нет"])+" |")
    lines+=["","Названия семейств для поиска сверялись с [платформами Xiaomi](https://github.com/MiCode/Xiaomi_Kernel_OpenSource) "
            "и [конфигурациями LineageOS](https://github.com/LineageOS/lineage_wiki/tree/main/_data/devices). "
            "Несколько вариантов устройства могут использовать один проект. После загрузки Scatter отображаются только совпадающие профили.",
            "","## По агенту",""]
    for key,items in sorted(groups.items()):
        row=items[0]
        lines.extend(["### "+safe(key),"",", ".join(sorted(set(x["platform"] for x in items))),"",
                      "SHA-256 \x60"+row["da"]["sha256"]+"\x60",""])
    lines+=["## Как выбрать","",
            "В SP Flash Tool откройте Scatter, затем поле **Агент DA**. Введите название, проект или чип. "
            "Для внешнего комплекта используйте **Свой DA** и **Auth**. В конце списка находится встроенный "
            "**Универсальный DA · mtkclient**. Если агент не подходит, проверьте точную модель и комплект производителя.",""]
    result="\n".join(lines)
    dest=ROOT/"DA-CATALOG.md"
    dest.write_text(result,encoding="utf-8")
    print(dest.name,lines[2])


if __name__=="__main__":
    generate()
