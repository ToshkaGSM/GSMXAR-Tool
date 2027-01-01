"""
chipset_db.py — общая база чипсетов MediaTek и детектор по логу mtkclient.

Используется и во вкладке MTK, и в SPFT, чтобы определитель чипсета был один
и тот же (DRY). detect_soc_from_text() разбирает вывод mtkclient
('HW code: 0x707', 'CPU: MT6768/MT6769(Helio P65/G85 ...)') и возвращает
(читаемое_имя | None, 'HW: 0x707' | None).
"""

import re

MTK_HW_DATABASE = {
    0x0707: "MediaTek Helio G85 (MT6768/MT6769)",
    0x0766: "MediaTek Helio P35 / G25 / G35 (MT6765)",
    0x0717: "MediaTek Helio A22 (MT6761)",
    0x0588: "MediaTek Helio P23 (MT6763)",
    0x0690: "MediaTek Helio P60 / P70 (MT6771)",
    0x0788: "MediaTek Helio P90 (MT6779)",
    0x0841: "MediaTek Helio G90 / G90T / G95 (MT6785)",
    0x0825: "MediaTek Helio G96 (MT6781)",
    0x0996: "MediaTek Helio G99 (MT6789)",
    0x0817: "MediaTek Dimensity 700 / 6020 / 6080 (MT6833)",
    0x0813: "MediaTek Dimensity 720 / 800U (MT6853)",
    0x0851: "MediaTek Dimensity 800 (MT6873)",
    0x0852: "MediaTek Dimensity 900 / 920 / 1080 / 7050 (MT6877)",
    0x0886: "MediaTek Dimensity 1000L (MT6885)",
    0x0889: "MediaTek Dimensity 1000+ (MT6889)",
    0x0906: "MediaTek Dimensity 1200 / 1300 (MT6893)",
    0x0917: "MediaTek Dimensity 8100 / 8000 (MT6895)",
    0x0922: "MediaTek Dimensity 9000 / 9000+ (MT6983)",
    0x0989: "MediaTek Dimensity 810 / 6100+ (MT6879)",
    0x0279: "MediaTek Helio X20 / X25 (MT6797)",
    0x0321: "MediaTek MT6735 / MT6737",
    0x0326: "MediaTek MT6750",
    0x0332: "MediaTek Helio P10 (MT6755)",
    0x0335: "MediaTek Helio P10 (MT6755)",
    0x0507: "MediaTek Helio P25 (MT6757T)",
    0x0537: "MediaTek Helio P20 (MT6757)",
    0x0611: "MediaTek MT6739",
    0x6572: "MediaTek MT6572",
    0x6580: "MediaTek MT6580",
    0x6582: "MediaTek MT6582",
    0x6592: "MediaTek MT6592",
    0x8163: "MediaTek MT8163",
    0x8167: "MediaTek MT8167",
    0x8168: "MediaTek MT8168",
    0x8183: "MediaTek Kompanio 500 (MT8183)",
}

MTK_NAME_DATABASE = {
    "MT6769V": "MediaTek Helio G85 (MT6769V)",
    "MT6769Z": "MediaTek Helio G85 (MT6769Z)",
    "MT6769T": "MediaTek Helio G80 (MT6769T)",
    "MT6769":  "MediaTek Helio G85 (MT6769)",
    "MT6768":  "MediaTek Helio G85 (MT6768)",
    "MT6765":  "MediaTek Helio P35 / G25 / G35 (MT6765)",
    "MT6762":  "MediaTek Helio P22 (MT6762)",
    "MT6761":  "MediaTek Helio A22 (MT6761)",
    "MT6785":  "MediaTek Helio G90T / G95 (MT6785)",
    "MT6781":  "MediaTek Helio G96 (MT6781)",
    "MT6789":  "MediaTek Helio G99 (MT6789)",
    "MT6771":  "MediaTek Helio P60 / P70 (MT6771)",
    "MT6779":  "MediaTek Helio P90 (MT6779)",
    "MT6833":  "MediaTek Dimensity 700 / 6020 (MT6833)",
    "MT6853":  "MediaTek Dimensity 720 / 800U (MT6853)",
    "MT6873":  "MediaTek Dimensity 800 (MT6873)",
    "MT6877":  "MediaTek Dimensity 900 / 1080 (MT6877)",
    "MT6893":  "MediaTek Dimensity 1200 / 1300 (MT6893)",
    "MT6895":  "MediaTek Dimensity 8100 (MT6895)",
    "MT6983":  "MediaTek Dimensity 9000 (MT6983)",
}

# Короткие брендовые маркеры -> точное имя (приоритетный разбор строки CPU)
_BRAND_MARKERS = [
    ("P65/G85", "MediaTek Helio G85 (MT6768/MT6769)"),
    ("G85", "MediaTek Helio G85 (MT6768/MT6769)"),
    ("G80", "MediaTek Helio G80 (MT6769T)"),
    ("G88", "MediaTek Helio G88 (MT6769)"),
    ("G99", "MediaTek Helio G99 (MT6789)"),
    ("G96", "MediaTek Helio G96 (MT6781)"),
    ("G95", "MediaTek Helio G90T / G95 (MT6785)"),
    ("G90", "MediaTek Helio G90T (MT6785)"),
    ("G35", "MediaTek Helio G35 (MT6765)"),
    ("G25", "MediaTek Helio G25 (MT6765)"),
    ("P35", "MediaTek Helio P35 (MT6765)"),
    ("P22", "MediaTek Helio P22 (MT6762)"),
]


def detect_soc_from_text(text: str):
    """Разбирает вывод mtkclient и возвращает (имя_чипа | None, 'HW: 0x..' | None)."""
    hw_found = None
    exact_soc = None

    for line in text.splitlines():
        s = line.strip()

        m_hw = re.search(r"HW\s*code\s*[:=]\s*(0x[0-9a-fA-F]+)", s, re.IGNORECASE)
        if m_hw:
            try:
                hw_found = (int(m_hw.group(1), 16), m_hw.group(1))
            except Exception:
                pass

        up = s.upper()
        for marker, name in _BRAND_MARKERS:
            if marker in up:
                exact_soc = name
                break

        if not exact_soc:
            m_cpu = re.search(r"(?:CPU|Chip|Target|Hardware)\s*[:=]\s*([a-zA-Z0-9_\-()/ ]+)",
                              s, re.IGNORECASE)
            if m_cpu:
                cand = m_cpu.group(1).upper()
                for key, name in MTK_NAME_DATABASE.items():
                    if key.upper() in cand:
                        exact_soc = name
                        break

        if not exact_soc:
            m_brand = re.search(r"(Helio\s+[A-Za-z0-9]+|Dimensity\s+[0-9]+[A-Za-z+]*)",
                                s, re.IGNORECASE)
            if m_brand:
                exact_soc = f"MediaTek {m_brand.group(1)}"

    # HW code имеет приоритет, если имя не распозналось точнее
    if not exact_soc and hw_found and hw_found[0] in MTK_HW_DATABASE:
        exact_soc = MTK_HW_DATABASE[hw_found[0]]

    hw_str = hw_found[1] if hw_found else None
    return exact_soc, hw_str


if __name__ == "__main__":
    sample = (
        "Preloader - CPU:\t\t\tMT6768/MT6769(Helio P65/G85 k68v1)\n"
        "Preloader - HW code:\t\t\t0x707\n"
    )
    print(detect_soc_from_text(sample))  # -> ('MediaTek Helio G85 (MT6768/MT6769)', '0x707')
