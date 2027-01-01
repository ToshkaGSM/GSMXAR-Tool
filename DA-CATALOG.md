# Каталог агентов DA для MTKClient Pro

Набор от 30.12.2026 · профилей 79 · платформ 61 · разных DA 3 · с Auth 0 · проверено на аппарате 0

При выборе по чипу проверены контрольная сумма контейнера и наличие кода DA для платформы. Совместимость конкретной модели с ревизией агента определяется на устройстве. Встроенные агенты работают локально. Авторизация производителя может потребоваться отдельно.

## По модели

| Модель или семейство | Проект Scatter | Платформа | Файл DA | Auth | Проверка на аппарате |
|---|---|---|---|---|---|
| Amazon Fire 7 (2022) | quartz | MT8168 | MTK_DA_V5.bin | Нет | Нет |
| Amazon Fire HD 8 / 8 Plus (2020) | onix | MT8168 | MTK_DA_V5.bin | Нет | Нет |
| Daylight DC-1 | jagar | MT6789 | MTK_DA_V6.bin | Нет | Нет |
| Honor 8A | Только поиск | MT6765 | MTK_DA_V5.bin | Нет | Нет |
| Motorola Edge 40 | lyriq | MT6893 | MTK_DA_V5.bin | Нет | Нет |
| Motorola Moto G Pure | ellis | MT6765 | MTK_DA_V5.bin | Нет | Нет |
| Motorola Moto G15 / G15 Power / G05 | lamu | MT6768 | MTK_DA_V5.bin | Нет | Нет |
| POCO X4 GT / Note 11T Pro / K50i | xaga | MT6895 | MTK_DA_V6.bin | Нет | Нет |
| Redmi 12C / POCO C55 | earth | MT6768 | MTK_DA_V5.bin | Нет | Нет |
| Redmi 13C 4G / POCO C65 | gale | MT6768 | MTK_DA_V5.bin | Нет | Нет |
| Redmi Note 10S / POCO M5s | rosemary | MT6785 | MTK_DA_V5.bin | Нет | Нет |
| Redmi Note 11S / POCO M4 Pro 4G | fleur | MT6781 | MTK_DA_V5.bin | Нет | Нет |
| Xiaomi 12T | plato | MT6895 | MTK_DA_V6.bin | Нет | Нет |
| Xiaomi Redmi 9 | lancelot | MT6768 | MTK_DA_V5.bin | Нет | Нет |
| Xiaomi Redmi 9A | dandelion | MT6765 | MTK_DA_V5.bin | Нет | Нет |
| Xiaomi Redmi 9C | angelica, angelican | MT6765 | MTK_DA_V5.bin | Нет | Нет |
| Xiaomi Redmi Note 8 Pro | begonia | MT6785 | MTK_DA_V5.bin | Нет | Нет |
| Xiaomi Redmi Note 9 | merlin, merlinx | MT6768 | MTK_DA_V5.bin | Нет | Нет |

Названия семейств для поиска сверялись с [платформами Xiaomi](https://github.com/MiCode/Xiaomi_Kernel_OpenSource) и [конфигурациями LineageOS](https://github.com/LineageOS/lineage_wiki/tree/main/_data/devices). Несколько вариантов устройства могут использовать один проект. После загрузки Scatter отображаются только совпадающие профили.

## По агенту

### MTK_AllInOne_DA_mt6590.bin

MT6570, MT8321

SHA-256 `49a1413765ed0e21fbd2c62f0e295665d0236eeb255846bd77f3329a3a86cc64`

### MTK_DA_V5.bin

MT3369, MT6357, MT6731, MT6739, MT6750, MT6755, MT6757, MT6757D, MT6758, MT6761, MT6762, MT6763, MT6765, MT6767, MT6768, MT6769, MT6771, MT6779, MT6781, MT6785, MT6797, MT6799, MT6833, MT6853, MT6873, MT6877, MT6877V, MT6880, MT6883, MT6885, MT6889, MT6890, MT6891, MT6893, MT8167, MT8168, MT8183, MT8195, MT8362, MT8385, MT8512, MT8516, MT8518, MT8666, MT8695, MT8696, MT8761, MT8765, MT8766B, MT8768T, MT8791N

SHA-256 `aef234190ccb8145d2e3b8459741e9adb70f2caa8481aa216c1b25152afaca1f`

### MTK_DA_V6.bin

MT6789, MT6855, MT6886, MT6895, MT6983, MT6985, MT6993, MT8781V

SHA-256 `c4052322b6a4d7fae281322352a08cd4fa02d4afc7c65b5f88c5d06c50d7da70`

## Как выбрать

В SP Flash Tool откройте Scatter, затем поле **Агент DA**. Введите название, проект или чип. Для внешнего комплекта используйте **Свой DA** и **Auth**. В конце списка находится встроенный **Универсальный DA · mtkclient**. Если агент не подходит, проверьте точную модель и комплект производителя.
