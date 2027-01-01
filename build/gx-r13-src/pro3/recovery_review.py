"""Last, explicit decision before a recovery transfer. No device I/O in this dialog."""
import re
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLineEdit,
                             QScrollArea, QVBoxLayout, QWidget)

from pro_ui import ACCENT, Button, dark_caption, glyph, label, pane
from . import recovery_flash as flash
from .firmware import pretty


class Review(QDialog):
    def __init__(self, parent, plan):
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle("Рекавери  ·  Проверка операции")
        dark_caption(self)
        available = self.screen().availableGeometry()
        self.resize(min(644, available.width()-32), min(660, available.height()-72))
        self.setMinimumSize(415, 305)
        root = QVBoxLayout(self)
        root.setContentsMargins(19, 18, 19, 17)
        root.setSpacing(13)
        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(glyph("package", ACCENT, 23, "#39271e", 42))
        title = QVBoxLayout()
        title.setSpacing(3)
        title.addWidget(label(flash.METHODS[plan.method], "headline"))
        title.addWidget(label("Проверьте телефон и один выбранный архив.", "muted", True))
        header.addLayout(title, 1)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        view = QWidget()
        content = QVBoxLayout(view)
        content.setContentsMargins(0, 0, 5, 0)
        content.setSpacing(10)
        box, details = pane(margin=14, spacing=8)
        profile, package = plan.profile, plan.package
        copying = plan.method == flash.COPY

        def row(name, value, role="note"):
            layout = QHBoxLayout()
            key = label(name)
            key.setFixedWidth(109)
            layout.addWidget(key, 0, Qt.AlignmentFlag.AlignTop)
            # Give Qt break points for long, otherwise unwrappable filenames and IDs.
            shown = re.sub(r"([^\s/\\]{22})(?=[^\s/\\])", r"\1" + "\u200b", value)
            shown = re.sub(r"([/\\])", r"\1" + "\u200b", shown)
            text = label(value if name == "SHA-256" else shown, role, True)
            text.setToolTip(value)
            text.setAccessibleName(value)
            text.setMinimumWidth(30)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(text, 1)
            details.addLayout(layout)

        row("Телефон", (profile.model or profile.device.title) + "   ·   " + profile.device.serial, "strong")
        row("Режим", "   ·   ".join(v for v in (profile.title, profile.codename,
            "Слот " + profile.slot if profile.slot else "", profile.battery) if v))
        row("Архив ZIP", package.path.name, "strong")
        row("Папка на ПК", str(package.path.parent))
        row("Формат", f"{package.kind}   ·   {pretty(package.size)}   ·   CRC проверены")
        if package.targets:
            row("Для устройств", ", ".join(package.targets))
        if plan.method != flash.SIDE:
            row("Куда", plan.remote)
            row("Доступно", pretty(plan.available))
        digest = package.sha256
        row("SHA-256", digest[:32] + "\n" + digest[32:], "mono")
        content.addWidget(box)
        self.expected = QLineEdit()
        self.expected.setObjectName("hash")
        self.expected.setPlaceholderText("Вставьте SHA-256 от издателя для сравнения (необязательно)")
        self.expected.setAccessibleName("SHA-256 от издателя")
        self.expected.setClearButtonEnabled(True)
        self.expected.setFixedHeight(36)
        content.addWidget(self.expected)
        self.match = label("", "muted", True)
        content.addWidget(self.match)
        if copying:
            explanation = "ZIP останется в указанной папке. Программа не запустит установку."
        else:
            explanation = ("Рекавери начнёт установку по USB." if plan.method == flash.SIDE else
                           "Программа скопирует ZIP, сверит SHA-256 на телефоне и вызовет twrp install. Копия останется в памяти.")
            explanation += " Несовместимый ZIP может повредить систему или стереть данные."
            if not package.targets or not flash.known_code(profile):
                explanation += " Автоматически сверить модель не удалось."
            if package.incremental:
                explanation += " Это обновление требует конкретной исходной сборки."
        content.addWidget(label(explanation, "note" if copying else "warning", True))
        self.wipe = QCheckBox("Разрешаю очистку данных телефона")
        self.wipe_required = package.wipe and not copying
        if self.wipe_required:
            content.addWidget(label("В метаданных OTA указана очистка данных.", "err", True))
            content.addWidget(self.wipe)
        self.agree = QCheckBox("Проверил модель, источник ZIP и резервную копию")
        if not copying:
            content.addWidget(self.agree)
        content.addStretch()
        scroll.setWidget(view)
        root.addWidget(scroll, 1)
        row_actions = QHBoxLayout()
        row_actions.addStretch()
        self.cancel = Button("Отмена")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.accept_action = Button(" " + flash.BUTTONS[plan.method], "danger" if self.wipe_required else "primary",
                                    symbol="restore" if copying else "play")
        self.accept_action.clicked.connect(self.accept)
        for action in (self.cancel, self.accept_action):
            action.setFixedHeight(38)
            action.setMinimumWidth(114)
            row_actions.addWidget(action)
        root.addLayout(row_actions)
        self.expected.textChanged.connect(self.validate)
        self.agree.toggled.connect(self.validate)
        self.wipe.toggled.connect(self.validate)
        self.validate()
        self.cancel.setFocus()

    def validate(self, *_):
        try:
            self.plan.package.compare(self.expected.text())
        except ValueError as exc:
            self.match.setText(str(exc))
            self.match.setStyleSheet("color:#ff908a")
            self.accept_action.setEnabled(False)
            return
        provided = bool(self.expected.text().strip())
        self.match.setText("SHA-256 совпадает." if provided else "Сравнение с оригиналом не выполнено.")
        self.match.setStyleSheet("color:#62dcb0" if provided else "")
        self.accept_action.setEnabled((self.plan.method == flash.COPY or self.agree.isChecked())
                                      and (not self.wipe_required or self.wipe.isChecked()))

    def accept(self):
        self.validate()
        if self.accept_action.isEnabled():
            super().accept()
