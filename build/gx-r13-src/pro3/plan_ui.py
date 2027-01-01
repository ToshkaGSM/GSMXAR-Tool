"""Read-only review of the entire selection, including filtered and off-screen rows."""
from dataclasses import dataclass
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)
from pro_ui import ACCENT, Button, dark_caption, glyph, label
from .firmware import pretty
from .analyzer import export_text

PALETTE = ("#ff8148", "#8ba6fa", "#63cebd", "#af93ff", "#d0b680", "#7998ab")


@dataclass(frozen=True)
class Row:
    name: str
    file: str
    size: int
    operation: str
    attention: bool = False


class Segments(QWidget):
    """Relative sizes of files in the plan, never interpreted as addresses on the device."""
    def __init__(self, rows):
        super().__init__()
        self.rows = rows
        self.setFixedHeight(10)
        self.setToolTip("Доли файлов в суммарном размере выбранных образов")

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        region = QPainterPath()
        region.addRoundedRect(QRectF(self.rect()), 5, 5)
        p.setClipPath(region)
        p.fillPath(region, QColor("#34363d"))
        pos = 0
        total = sum(row.size for row in self.rows)
        for i, row in enumerate(self.rows):
            if row.size:
                start = round(pos * self.width() / total)
                pos += row.size
                end = round(pos * self.width() / total)
                if start < end:
                    p.fillRect(start, 0, end - start, self.height(), QColor(PALETTE[i%len(PALETTE)]))
        p.end()


class PlanDialog(QDialog):
    def __init__(self, parent, title, source, rows):
        super().__init__(parent)
        self.setWindowTitle("GSMXAR Tool  ·  План операций")
        screen = parent.screen().availableGeometry()
        self.resize(min(810, screen.width()-40), min(592,screen.height()-68))
        dark_caption(self)
        self.rows, self.source = rows, source
        self.title = title
        col = QVBoxLayout(self)
        col.setContentsMargins(21, 20, 21, 18)
        col.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(glyph("layers", ACCENT, 23, "#39271e", 42))
        names = QVBoxLayout()
        names.setSpacing(1)
        names.addWidget(label(title, "headline"))
        names.addWidget(label(source, "muted", True))
        top.addLayout(names, 1)
        top.addWidget(label(f"{len(rows)} строк  /  {pretty(sum(r.size for r in rows))}", "mono"))
        col.addLayout(top)
        col.addWidget(Segments(rows))
        self.table = table = QTableWidget(len(rows), 4)
        table.setHorizontalHeaderLabels(("Раздел", "Файл", "Размер", "Действие"))
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(32)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        table.setColumnWidth(0, 157)
        table.setColumnWidth(2, 103)
        table.setColumnWidth(3, 167)
        table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        for i, r in enumerate(rows):
            for j, value in enumerate((r.name or "—", r.file or "—", pretty(r.size) if r.size else "—", r.operation)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if j == 0:
                    item.setForeground(QColor(PALETTE[i%len(PALETTE)]))
                if r.attention and j == 3:
                    item.setForeground(QColor("#ffb379"))
                table.setItem(i,j,item)
        col.addWidget(table, 1)
        if any(r.attention for r in rows):
            col.addWidget(label("Проверьте выделенные действия. Они могут затронуть загрузку или данные пользователя.", "warning", True))
        col.addWidget(label("Предпросмотр на компьютере. Подключение устройства и запись не выполняются.", "note", True))
        footer = QHBoxLayout()
        save = Button(" Сохранить план", symbol="report")
        save.clicked.connect(self.save)
        footer.addWidget(save)
        footer.addStretch()
        close = Button("Закрыть", "primary")
        close.setFixedSize(114, 35)
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        col.addLayout(footer)

    def save(self):
        lines = [self.title, self.source, "Предварительный план. Не подтверждает запись.", ""]
        lines.extend("   ·   ".join((r.name, r.file, str(r.size), r.operation)) for r in self.rows)
        export_text(self, "GSMXAR-plan.txt", "\n".join(lines)+"\n")
