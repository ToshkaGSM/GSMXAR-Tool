"""Small, local-only action journal. Never accept device output or identifiers as an event."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from PyQt6.QtCore import QObject, QSettings, pyqtSignal

from .trust import write_atomic

MODULES = ("MediaTek", "Fastboot", "SP Flash Tool", "SPRD Flasher", "Обзор", "ADB", "Анализ файлов", "История", "Настройки")
RESULTS = {"ok": "Готово", "failed": "Ошибка", "cancel": "Отменено", "warn": "Замечание"}
COLORS = {"ok": "#62dcb0", "failed": "#ff908a", "cancel": "#a7adb9", "warn": "#f8bc79"}
ACTIONS = {
    "detect": "Подбор DA по чипу", "boot_probe": "Проверка загрузчика",
    "boot_unlock": "Разблокировка загрузчика", "boot_lock": "Блокировка загрузчика",
    "brom": "Драйвер MediaTek USB",
    "scatter": "Чтение Scatter", "pac": "Чтение PAC", "test": "Проверка образов",
    "verify": "Проверка PAC", "export": "Извлечение образов", "health": "Диагностика памяти",
    "probe": "Определение устройства", "info": "Чтение устройства", "driver": "Установка драйвера",
    "layout": "Таблица разделов GPT", "read": "Чтение разделов", "write": "Запись разделов",
    "wipe": "Очистка данных", "erase": "Очистка разделов", "dump": "Дамп памяти",
    "reboot": "Перезагрузка", "nv_backup": "Копирование NV", "nv_restore": "Восстановление NV",
    "adb": "Команда ADB", "mi_scan": "MI Cleaner · Поиск", "mi_change": "MI Cleaner · Изменение",
    "recovery_cmd": "Рекавери · Команда", "recovery_switch": "Рекавери · Смена режима",
    "zip_check": "Проверка ZIP", "sideload": "Передача через Sideload",
    "payload_export": "Извлечение разделов payload.bin",
    "zip_push": "Копирование ZIP", "twrp_install": "Установка ZIP через TWRP",
    "mi_disable": "MI Cleaner · Отключение", "mi_restore": "MI Cleaner · Восстановление",
    "mi_remove": "MI Cleaner · Удаление из профиля", "command": "Команда Fastboot / ADB", "report": "Диагностика Android", "hash": "Анализ файла",
    "install": "Проверка комплекта", "scan": "Поиск устройств", "backup": "Копирование разделов",
}


def _row(item):
    if not isinstance(item, list) or len(item) != 4:
        return False
    date, index, action, result = item
    if not (isinstance(date, str) and len(date) == 19 and type(index) is int and
            0 <= index < len(MODULES) and isinstance(action, str) and action in ACTIONS and
            isinstance(result, str) and result in RESULTS):
        return False
    try:
        datetime.strptime(date, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return True


def _recent(item):
    if not isinstance(item, list) or len(item) != 2 or type(item[1]) is not int or item[1] not in (1, 2, 3, 6):
        return False
    p = item[0]
    return (isinstance(p, str) and len(p) < 2048 and p.isprintable() and
            not p.startswith(("\\\\", "//")) and Path(p).is_absolute() and ":" not in p[len(Path(p).drive):])


class Journal(QObject):
    changed = pyqtSignal()

    def __init__(self, parent=None, path=None, settings=None):
        super().__init__(parent)
        self.settings = settings or QSettings("GSMXAR", "Tool")
        self.enabled = self.settings.value("journal", True, type=bool)
        self.remember = self.settings.value("paths", False, type=bool)
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
        self.path = Path(path) if path else root / "GSMXAR" / "Tool" / "history.json"
        self.items, self.files, self.error = [], [], ""
        if self.enabled:
            try:
                if self.path.is_file():
                    with self.path.open("rb") as f:
                        data = json.loads(f.read(256 * 1024))
                    self.items = [a for a in data["items"][:100] if _row(a)]
                    if self.remember:
                        self.files = [p for p in data["files"][:8] if _recent(p)]
            except (TypeError, ValueError, OSError, KeyError, RecursionError):
                self.error = "Не удалось прочитать локальную историю."

    def _save(self):
        try:
            if not self.enabled or not (self.items or self.files and self.remember):
                self.path.unlink(missing_ok=True)
            else:
                write_atomic(self.path, json.dumps({"items": self.items, "files": self.files if self.remember else []},
                                                    ensure_ascii=False).encode("utf-8"))
            self.error = ""
        except (OSError, ValueError, UnicodeError):
            self.error = "Не удалось обновить историю на диске. Проверьте права на папку."
        self.changed.emit()

    def configure(self, enabled, remember):
        self.enabled, self.remember = bool(enabled), bool(enabled and remember)
        self.settings.setValue("journal", self.enabled)
        self.settings.setValue("paths", self.remember)
        if not self.enabled:
            self.items.clear()
            self.files.clear()
        self._save()

    def clear(self):
        self.items.clear()
        self.files.clear()
        self._save()

    def event(self, module, action, result):
        row = [datetime.now().strftime("%Y-%m-%d %H:%M:%S"), module, action, result]
        if self.enabled and _row(row):
            self.items = [row] + self.items[:99]
            self._save()

    def recent(self, path, module):
        if not self.enabled:
            return
        value = [str(path), module]
        if _recent(value):
            self.files = [value] + [item for item in self.files if item != value][:7]
            if self.remember:
                self._save()
            else:
                self.changed.emit()

    def forget(self, path, module):
        self.files = [item for item in self.files if item != [str(path), module]]
        self._save()


def record(widget, module, action, result, recent=None):
    journal = getattr(widget.window(), "journal", None)
    if journal is not None:
        if recent and result in ("ok", "warn"):
            journal.recent(recent, module)
        journal.event(module, action, result)
