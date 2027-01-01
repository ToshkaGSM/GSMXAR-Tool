import os
import sys
import re
import xml.etree.ElementTree as ET
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QFileDialog, QPlainTextEdit, QGroupBox, QCheckBox, QMessageBox,
    QSplitter, QFrame, QTableWidget, QTableWidgetItem, QHeaderView,
    QStackedWidget, QProgressBar
)
from PyQt6.QtCore import Qt, QProcess
from PyQt6.QtGui import QFont, QTextCursor, QColor

from fastboot_tools import (
    AnimatedPillButton, CyberScannerBar, LogSyntaxHighlighter,
    locate_resource, strip_ansi_codes, save_log_to_file, append_smart_log,
    usb_driver_hint, RES_DIR, APP_DIR
)
from spft_flash_fix import build_scatter_flash_plan, stage_images
from chipset_db import detect_soc_from_text

MTK_SCRIPT = locate_resource("mtk.py")
MAIN_ENTRY_SCRIPT = locate_resource("mtk_pro_tool.py")

SAFE_SKIP_PARTITIONS = {
    "preloader", "nvram", "nvdata", "nvcfg", "protect1", "protect2",
    "protect_f", "protect_s", "proinfo", "persist", "sec1", "otp", "bmtpool"
}


def find_default_mtk_da():
    candidates = [
        os.path.join(RES_DIR, "mtkclient", "Loader", "MTK_AllInOne_DA.bin"),
        os.path.join(APP_DIR, "mtkclient", "Loader", "MTK_AllInOne_DA.bin"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    loader_dir = os.path.join(RES_DIR, "mtkclient", "Loader")
    if os.path.exists(loader_dir):
        for fn in os.listdir(loader_dir):
            if fn.lower().endswith(".bin") and "da" in fn.lower():
                return os.path.join(loader_dir, fn)
    return ""


def format_size_human(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "—"
    if size_bytes >= 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 ** 3):.2f} GB"
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 ** 2):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes} B"


class SPFTCenterWidget(QWidget):
    """Самописный SP Flash Tool с авто-байпасом SLA/DAA и Health Check"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.readyReadStandardError.connect(self.handle_stderr)
        self.process.finished.connect(self.process_finished)

        self.default_da_path = find_default_mtk_da()
        self.using_default_da = True
        self.scatter_dir = ""
        self.current_op_mode = None
        self.current_flashing_part = ""
        self.stdout_buffer = ""

        self.init_ui()
        self.apply_spft_theme()
        self._refresh_da_status()  # показать статус DA сразу при запуске

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        # 1. ВЕРХНИЙ БЛОК: СТРОГО ВЫРОВНЕННЫЕ РЯДЫ
        cfg_box = QGroupBox("Конфигурация SP Flash Tool (Встроенный обход SLA / DAA)")
        cfg_layout = QVBoxLayout(cfg_box)
        cfg_layout.setContentsMargins(12, 14, 12, 10)
        cfg_layout.setSpacing(8)

        # Ряд 1: Download Agent (DA)
        da_row = QHBoxLayout()
        da_row.setSpacing(8)
        lbl_da = QLabel("Download Agent:")
        lbl_da.setFixedWidth(115)
        self.edit_da = QLineEdit()
        self.set_default_da_ui()

        self.btn_browse_da = AnimatedPillButton("Выбрать DA...", role="spft_sec")
        self.btn_browse_da.setFixedSize(130, 28)
        self.btn_browse_da.clicked.connect(self.browse_custom_da)

        self.btn_reset_da = AnimatedPillButton("По умолч. (MTK BP)", role="spft_primary")
        self.btn_reset_da.setFixedSize(145, 28)
        self.btn_reset_da.clicked.connect(self.set_default_da_ui)

        da_row.addWidget(lbl_da)
        da_row.addWidget(self.edit_da, stretch=1)
        da_row.addWidget(self.btn_browse_da)
        da_row.addWidget(self.btn_reset_da)

        # DA-поле + компактная подпись-«чип» под ним (проверка DA + живая скорость),
        # сгруппированы вплотную, чтобы не висела отдельным бревном.
        da_block = QVBoxLayout()
        da_block.setSpacing(4)
        da_block.addLayout(da_row)

        da_status_row = QHBoxLayout()
        da_status_row.setContentsMargins(123, 0, 0, 0)
        self.lbl_da_status = QLabel()
        self.lbl_da_status.setStyleSheet(
            "color: #8b93a7; font-size: 10px; font-weight: 600;"
            "background-color: #17131f; border: 1px solid #2a2440;"
            "border-radius: 7px; padding: 3px 10px;"
        )
        da_status_row.addWidget(self.lbl_da_status)
        da_status_row.addStretch()
        da_block.addLayout(da_status_row)
        cfg_layout.addLayout(da_block)

        # Ряд 2: Scatter-файл
        sc_row = QHBoxLayout()
        sc_row.setSpacing(8)
        lbl_sc = QLabel("Scatter-файл:")
        lbl_sc.setFixedWidth(115)
        self.edit_scatter = QLineEdit()
        self.edit_scatter.setPlaceholderText("Выберите *scatter*.txt или scatter.xml из папки прошивки...")

        self.btn_browse_scatter = AnimatedPillButton("📂 Загрузить Scatter", role="spft_primary")
        self.btn_browse_scatter.setFixedSize(160, 28)
        self.btn_browse_scatter.clicked.connect(self.browse_scatter_file)

        sc_row.addWidget(lbl_sc)
        sc_row.addWidget(self.edit_scatter, stretch=1)
        sc_row.addWidget(self.btn_browse_scatter)
        cfg_layout.addLayout(sc_row)

        # Ряд 3: Auth-файл
        auth_row = QHBoxLayout()
        auth_row.setSpacing(8)
        lbl_auth = QLabel("Auth-файл:")
        lbl_auth.setFixedWidth(115)
        self.edit_auth = QLineEdit()
        self.edit_auth.setPlaceholderText("Не требуется (Активен автоматический обход защиты SLA / DAA)")

        self.btn_browse_auth = AnimatedPillButton("Выбрать Auth...", role="spft_sec")
        self.btn_browse_auth.setFixedSize(130, 28)
        self.btn_browse_auth.clicked.connect(self.browse_auth_file)

        self.btn_clear_auth = AnimatedPillButton("Сбросить", role="spft_sec")
        self.btn_clear_auth.setFixedSize(100, 28)
        self.btn_clear_auth.clicked.connect(lambda: self.edit_auth.clear())

        auth_row.addWidget(lbl_auth)
        auth_row.addWidget(self.edit_auth, stretch=1)
        auth_row.addWidget(self.btn_browse_auth)
        auth_row.addWidget(self.btn_clear_auth)
        cfg_layout.addLayout(auth_row)

        # Ряд 4: Опции
        flags_row = QHBoxLayout()
        flags_row.setSpacing(18)

        self.chk_bypass_sla = QCheckBox("⚡ Авто-обход защиты SLA / DAA")
        self.chk_bypass_sla.setChecked(True)
        self.chk_bypass_sla.setStyleSheet("color: #c4b5fd; font-weight: 700;")

        self.chk_autoreboot = QCheckBox("🔄 Авторебут в систему после завершения")
        self.chk_autoreboot.setChecked(True)
        self.chk_autoreboot.setStyleSheet("color: #34d399; font-weight: 700;")

        flags_row.addWidget(self.chk_bypass_sla)
        flags_row.addWidget(self.chk_autoreboot)
        flags_row.addStretch()
        cfg_layout.addLayout(flags_row)

        # Ряд 5: Переключатели подвкладок
        sub_nav = QHBoxLayout()
        sub_nav.setSpacing(10)

        self.btn_sub_flash = AnimatedPillButton("🗂 Таблица прошивки (Scatter)", role="spft_primary")
        self.btn_sub_flash.setFixedSize(235, 32)
        self.btn_sub_flash.clicked.connect(lambda: self.switch_sub_view(0))

        self.btn_sub_health = AnimatedPillButton("🩺 Проверка здоровья памяти (Health Check)", role="spft_sec")
        self.btn_sub_health.setFixedSize(300, 32)
        self.btn_sub_health.clicked.connect(lambda: self.switch_sub_view(1))

        sub_nav.addWidget(self.btn_sub_flash)
        sub_nav.addWidget(self.btn_sub_health)
        sub_nav.addStretch()
        cfg_layout.addLayout(sub_nav)

        main_layout.addWidget(cfg_box)

        # 2. ОСНОВНОЙ СПЛИТТЕР
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_container = QWidget()
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(8)

        self.sub_stack = QStackedWidget()

        # --- ПОДВКЛАДКА 0: ТАБЛИЦА ПРОШИВКИ SCATTER ---
        page_flash = QWidget()
        pf_layout = QVBoxLayout(page_flash)
        pf_layout.setContentsMargins(0, 0, 0, 0)
        pf_layout.setSpacing(8)

        tbl_tools = QHBoxLayout()
        self.btn_sel_all = AnimatedPillButton("☑ Отметить найденные", role="spft_sec")
        self.btn_sel_all.setFixedHeight(28)
        self.btn_sel_all.clicked.connect(self.select_all_available)

        self.btn_desel_all = AnimatedPillButton("☐ Снять все галочки", role="spft_sec")
        self.btn_desel_all.setFixedHeight(28)
        self.btn_desel_all.clicked.connect(self.deselect_all_rows)

        self.lbl_scatter_summary = QLabel("Двойной клик по строке — выбрать свой образ")
        self.lbl_scatter_summary.setStyleSheet("color: #94a3b8; font-size: 11px;")

        tbl_tools.addWidget(self.btn_sel_all)
        tbl_tools.addWidget(self.btn_desel_all)
        tbl_tools.addSpacing(8)
        tbl_tools.addWidget(self.lbl_scatter_summary, stretch=1)
        pf_layout.addLayout(tbl_tools)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["☑", "Раздел", "Адрес", "Размер", "Статус и образ"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.on_table_double_clicked)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 42)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 105)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(2, 95)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(3, 78)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        pf_layout.addWidget(self.table, stretch=1)

        flash_act_row = QHBoxLayout()
        self.btn_start_flash = AnimatedPillButton("🔥 Начать прошивку (Download)", role="success")
        self.btn_start_flash.setFixedHeight(42)
        self.btn_start_flash.clicked.connect(self.execute_scatter_flash)

        self.btn_wipe_data = AnimatedPillButton("🧹 Формат data", role="spft_sec")
        self.btn_wipe_data.setFixedHeight(42)
        self.btn_wipe_data.setToolTip(
            "Стереть userdata + metadata (вайп данных).\n"
            "Лечит вечный логотип после прошивки: старый /data зашифрован\n"
            "ключами старой системы, Android не может его смонтировать.\n"
            "После вайпа /data пересоздаётся с нуля и телефон загружается."
        )
        self.btn_wipe_data.clicked.connect(self.execute_wipe_data)

        self.btn_stop_spft = AnimatedPillButton("Остановить", role="secondary")
        self.btn_stop_spft.setFixedHeight(42)
        self.btn_stop_spft.setEnabled(False)
        self.btn_stop_spft.clicked.connect(self.stop_process)

        flash_act_row.addWidget(self.btn_start_flash, stretch=3)
        flash_act_row.addWidget(self.btn_wipe_data, stretch=2)
        flash_act_row.addWidget(self.btn_stop_spft, stretch=1)
        pf_layout.addLayout(flash_act_row)

        self.sub_stack.addWidget(page_flash)

        # --- ПОДВКЛАДКА 1: ДИАГНОСТИКА ПАМЯТИ (HEALTH CHECK) ---
        page_health = QWidget()
        ph_layout = QVBoxLayout(page_health)
        ph_layout.setContentsMargins(0, 0, 0, 0)
        ph_layout.setSpacing(10)

        hc_box = QGroupBox("Аппаратная диагностика флеш-памяти (eMMC / UFS Smart Health)")
        hc_layout = QVBoxLayout(hc_box)
        hc_layout.setSpacing(10)

        info_grid = QVBoxLayout()
        info_grid.setSpacing(6)

        self.lbl_hc_type = QLabel("💾 Тип и модель чипа:   Ожидание диагностики...")
        self.lbl_hc_type.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc;")

        self.lbl_hc_sizes = QLabel("📐 Разделы памяти:      User: —  |  Boot1: —  |  Boot2: —  |  RPMB: —")
        self.lbl_hc_sizes.setStyleSheet("font-size: 12px; color: #cbd5e1;")

        self.lbl_hc_eol = QLabel("🛡️ Статус Pre-EOL:       Не проверено (Резервные блоки контроллера)")
        self.lbl_hc_eol.setStyleSheet("font-size: 12px; font-weight: 700; color: #94a3b8;")

        info_grid.addWidget(self.lbl_hc_type)
        info_grid.addWidget(self.lbl_hc_sizes)
        info_grid.addWidget(self.lbl_hc_eol)
        hc_layout.addLayout(info_grid)

        slc_row = QHBoxLayout()
        lbl_slc = QLabel("Износ SLC-кэша (Type A):")
        lbl_slc.setFixedWidth(175)
        self.bar_slc = QProgressBar()
        self.bar_slc.setRange(0, 100)
        self.bar_slc.setValue(0)
        self.bar_slc.setFormat("Нет данных")
        self.bar_slc.setFixedHeight(22)
        slc_row.addWidget(lbl_slc)
        slc_row.addWidget(self.bar_slc, stretch=1)
        hc_layout.addLayout(slc_row)

        mlc_row = QHBoxLayout()
        lbl_mlc = QLabel("Износ MLC/TLC (Type B):")
        lbl_mlc.setFixedWidth(175)
        self.bar_mlc = QProgressBar()
        self.bar_mlc.setRange(0, 100)
        self.bar_mlc.setValue(0)
        self.bar_mlc.setFormat("Нет данных")
        self.bar_mlc.setFixedHeight(22)
        mlc_row.addWidget(lbl_mlc)
        mlc_row.addWidget(self.bar_mlc, stretch=1)
        hc_layout.addLayout(mlc_row)

        self.verdict_frame = QFrame()
        self.verdict_frame.setObjectName("verdictCard")
        v_layout = QVBoxLayout(self.verdict_frame)
        self.lbl_hc_verdict = QLabel(
            "Нажмите кнопку ниже и подключите выключенный телефон с зажатыми Vol+ и Vol-.\n"
            "Программа считает размеры областей eMMC/UFS, проверит таблицу разделов GPT и регистры износа EXT_CSD."
        )
        self.lbl_hc_verdict.setWordWrap(True)
        self.lbl_hc_verdict.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 600;")
        v_layout.addWidget(self.lbl_hc_verdict)
        hc_layout.addWidget(self.verdict_frame)

        hc_btn_row = QHBoxLayout()
        self.btn_run_health = AnimatedPillButton("🩺 Запустить проверку здоровья памяти", role="spft_primary")
        self.btn_run_health.setFixedHeight(42)
        self.btn_run_health.clicked.connect(self.execute_health_check)

        self.btn_stop_hc = AnimatedPillButton("Остановить", role="secondary")
        self.btn_stop_hc.setFixedHeight(42)
        self.btn_stop_hc.setEnabled(False)
        self.btn_stop_hc.clicked.connect(self.stop_process)

        hc_btn_row.addWidget(self.btn_run_health, stretch=2)
        hc_btn_row.addWidget(self.btn_stop_hc, stretch=1)
        hc_layout.addLayout(hc_btn_row)

        ph_layout.addWidget(hc_box)
        ph_layout.addStretch()

        self.sub_stack.addWidget(page_health)
        left_layout.addWidget(self.sub_stack, stretch=1)

        ver_row = QHBoxLayout()
        lbl_ver = QLabel("v2.0")
        lbl_ver.setStyleSheet("color: #64748b; font-size: 11px; font-weight: 700; padding-left: 8px;")
        ver_row.addWidget(lbl_ver)
        ver_row.addStretch()
        left_layout.addLayout(ver_row)

        # ПРАВАЯ ПАНЕЛЬ: ТЕРМИНАЛ SPFT + СКАНЕР С ТОЧНЫМ ИМЕНЕМ РАЗДЕЛА
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(6)

        log_top = QHBoxLayout()
        lbl_term = QLabel("Терминал SPFT & Health")
        lbl_term.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))

        self.btn_save_log = AnimatedPillButton("💾 Сохранить", role="spft_sec")
        self.btn_save_log.setFixedSize(110, 28)
        self.btn_save_log.clicked.connect(lambda: save_log_to_file(self, self.txt_log.toPlainText(), "spft_log"))

        self.btn_clear_log = AnimatedPillButton("Очистить", role="spft_sec")
        self.btn_clear_log.setFixedSize(90, 28)
        self.btn_clear_log.clicked.connect(lambda: self.txt_log.clear())

        log_top.addWidget(lbl_term)
        log_top.addStretch()
        log_top.addWidget(self.btn_save_log)
        log_top.addWidget(self.btn_clear_log)
        right_layout.addLayout(log_top)

        # Определитель чипсета (как во вкладке MTK, общий модуль chipset_db).
        soc_bar = QFrame()
        soc_bar.setObjectName("spftSocBar")
        soc_lay = QHBoxLayout(soc_bar)
        soc_lay.setContentsMargins(10, 4, 10, 4)
        self.lbl_soc_dot = QLabel("●")
        self.lbl_soc_dot.setStyleSheet("color: #64748b; font-size: 13px;")
        lbl_soc_t = QLabel("Чипсет:")
        lbl_soc_t.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")
        self.lbl_soc_val = QLabel("Ожидание подключения...")
        self.lbl_soc_val.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 700;")
        soc_lay.addWidget(self.lbl_soc_dot)
        soc_lay.addWidget(lbl_soc_t)
        soc_lay.addWidget(self.lbl_soc_val)
        soc_lay.addStretch()
        right_layout.addWidget(soc_bar)

        self.scanner_bar = CyberScannerBar(accent_hex="#8b5cf6")
        right_layout.addWidget(self.scanner_bar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Consolas", 10))
        self.highlighter = LogSyntaxHighlighter(self.txt_log.document(), accent_hex="#a78bfa")
        right_layout.addWidget(self.txt_log)

        splitter.addWidget(left_container)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 5)
        main_layout.addWidget(splitter)

    def switch_sub_view(self, idx: int):
        self.sub_stack.setCurrentIndex(idx)
        if idx == 0:
            self.btn_sub_flash.set_role("spft_primary")
            self.btn_sub_health.set_role("spft_sec")
        else:
            self.btn_sub_flash.set_role("spft_sec")
            self.btn_sub_health.set_role("spft_primary")

    def set_default_da_ui(self):
        self.using_default_da = True
        if self.default_da_path and os.path.exists(self.default_da_path):
            da_name = os.path.basename(self.default_da_path)
            self.edit_da.setText(f"✔ Встроенный агент: {da_name} (Авто-обход SLA/DAA)")
            self.edit_da.setToolTip(self.default_da_path)
        else:
            self.edit_da.setText("✔ Авто-выбор DA внутри mtkclient (Авто-обход SLA/DAA)")
        self._refresh_da_status()

    def browse_custom_da(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите кастомный Download Agent (DA)", APP_DIR, "DA Binary (*.bin);;All Files (*.*)"
        )
        if path:
            self.using_default_da = False
            self.edit_da.setText(path)
            self.edit_da.setToolTip(path)
            self._refresh_da_status()

    def _da_check_text(self):
        """Проверка DA: что за агент и валиден ли он (есть на диске)."""
        if self.using_default_da:
            if self.default_da_path and os.path.exists(self.default_da_path):
                return f"✔ DA: встроенный {os.path.basename(self.default_da_path)} · обход SLA/DAA активен"
            return "✔ DA: авто-выбор внутри mtkclient · обход SLA/DAA активен"
        custom = self.edit_da.text().strip()
        if custom and os.path.exists(custom):
            return f"✔ DA: внешний {os.path.basename(custom)} · официальный режим (нужен auth на залоч.)"
        return "✖ DA: файл не найден — проверьте путь"

    def _refresh_da_status(self, speed_text: str = None):
        """Обновляет подпись под путём к DA: статус DA + живая скорость обмена."""
        if not hasattr(self, "lbl_da_status"):
            return
        base = self._da_check_text()
        if speed_text:
            base += f"   |   Обмен: {speed_text}"
        self.lbl_da_status.setText(base)

    def browse_auth_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл авторизации (.auth)", APP_DIR, "Auth File (*.auth *.bin);;All Files (*.*)"
        )
        if path:
            self.edit_auth.setText(path)

    def browse_scatter_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите Scatter-файл прошивки", APP_DIR,
            "Scatter Files (*scatter*.txt *.xml *.txt);;All Files (*.*)"
        )
        if path:
            self.edit_scatter.setText(path)
            self.edit_scatter.setToolTip(path)
            self.load_scatter_file(path)
            self.switch_sub_view(0)

    def load_scatter_file(self, scatter_path: str):
        if not os.path.exists(scatter_path):
            return

        self.scatter_dir = os.path.dirname(os.path.abspath(scatter_path))
        entries = []

        try:
            with open(scatter_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()

            if content.lstrip().startswith("<"):
                root = ET.fromstring(content)
                for node in root.findall(".//entry") + root.findall(".//partition"):
                    pname = node.attrib.get("name") or node.attrib.get("partition_name") or ""
                    fname = node.attrib.get("file") or node.attrib.get("file_name") or "NONE"
                    offset = node.attrib.get("offset") or node.attrib.get("linear_start_addr") or "0x0"
                    size = node.attrib.get("size") or node.attrib.get("partition_size") or "0x0"
                    if pname:
                        entries.append((pname, fname, offset, size, True))
            else:
                blocks = re.split(r"-\s*partition_index\s*:", content)
                for blk in blocks[1:]:
                    m_name = re.search(r"partition_name\s*:\s*([^\s\r\n]+)", blk)
                    m_file = re.search(r"file_name\s*:\s*([^\s\r\n]+)", blk)
                    m_addr = re.search(r"linear_start_addr\s*:\s*(0x[0-9a-fA-F]+|\d+)", blk)
                    m_size = re.search(r"partition_size\s*:\s*(0x[0-9a-fA-F]+|\d+)", blk)
                    m_dl = re.search(r"is_download\s*:\s*(true|false)", blk, re.IGNORECASE)

                    if m_name:
                        pname = m_name.group(1).strip()
                        fname = m_file.group(1).strip() if m_file else "NONE"
                        addr = m_addr.group(1).strip() if m_addr else "0x0"
                        sz = m_size.group(1).strip() if m_size else "0x0"
                        is_dl = (m_dl.group(1).lower() == "true") if m_dl else (fname.upper() != "NONE")
                        entries.append((pname, fname, addr, sz, is_dl))
        except Exception as e:
            QMessageBox.critical(self, "Ошибка чтения Scatter", f"Не удалось разобрать файл:\n{e}")
            return

        self.table.setRowCount(0)
        found_count = 0

        for pname, fname, addr, sz_str, is_dl in entries:
            row = self.table.rowCount()
            self.table.insertRow(row)

            try:
                sz_int = int(sz_str, 16) if sz_str.lower().startswith("0x") else int(sz_str)
            except Exception:
                sz_int = 0

            full_img_path = ""
            file_exists = False
            if fname and fname.upper() != "NONE":
                cand = os.path.join(self.scatter_dir, fname)
                if os.path.exists(cand):
                    full_img_path = cand
                    file_exists = True
                    found_count += 1

            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            should_check = file_exists and is_dl and (pname.lower() not in SAFE_SKIP_PARTITIONS)
            chk_item.setCheckState(Qt.CheckState.Checked if should_check else Qt.CheckState.Unchecked)

            name_item = QTableWidgetItem(pname)
            name_item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            if pname.lower() in SAFE_SKIP_PARTITIONS:
                name_item.setForeground(QColor("#fbbf24"))
            elif file_exists:
                name_item.setForeground(QColor("#34d399"))
            else:
                name_item.setForeground(QColor("#64748b"))

            addr_item = QTableWidgetItem(addr)
            addr_item.setFont(QFont("Consolas", 9))
            addr_item.setForeground(QColor("#c084fc"))

            size_item = QTableWidgetItem(format_size_human(sz_int))
            size_item.setForeground(QColor("#94a3b8"))

            if file_exists:
                short_name = os.path.basename(full_img_path)
                path_display = f"✔ {short_name}"
            else:
                path_display = "✖ Отсутствует"

            path_item = QTableWidgetItem(path_display)
            path_item.setData(Qt.ItemDataRole.UserRole, full_img_path if file_exists else "")
            path_item.setToolTip(full_img_path if file_exists else "Файл образа отсутствует в папке прошивки (двойной клик для выбора вручную)")
            path_item.setForeground(QColor("#34d399") if file_exists else QColor("#64748b"))

            self.table.setItem(row, 0, chk_item)
            self.table.setItem(row, 1, name_item)
            self.table.setItem(row, 2, addr_item)
            self.table.setItem(row, 3, size_item)
            self.table.setItem(row, 4, path_item)

        self.lbl_scatter_summary.setText(
            f"Разделов: {len(entries)} | Найдено: {found_count} (NV и preloader сняты)"
        )
        self.txt_log.appendPlainText(
            f"[SPFT] Загружен Scatter: {os.path.basename(scatter_path)} "
            f"(Всего разделов: {len(entries)}, найдено образов: {found_count})"
        )

    def on_table_double_clicked(self, row: int, col: int):
        pname = self.table.item(row, 1).text()
        start_dir = self.scatter_dir if self.scatter_dir else APP_DIR
        path, _ = QFileDialog.getOpenFileName(
            self, f"Выберите образ для раздела '{pname}'", start_dir,
            "Images (*.img *.bin);;All Files (*.*)"
        )
        if path and os.path.exists(path):
            short_name = os.path.basename(path)
            path_item = self.table.item(row, 4)
            path_item.setText(f"✔ {short_name}")
            path_item.setData(Qt.ItemDataRole.UserRole, path)
            path_item.setToolTip(path)
            path_item.setForeground(QColor("#34d399"))
            self.table.item(row, 1).setForeground(QColor("#34d399"))
            self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)

    def select_all_available(self):
        for r in range(self.table.rowCount()):
            pname = self.table.item(r, 1).text().lower()
            fpath = self.table.item(r, 4).data(Qt.ItemDataRole.UserRole)
            if fpath and os.path.exists(fpath) and pname not in SAFE_SKIP_PARTITIONS:
                self.table.item(r, 0).setCheckState(Qt.CheckState.Checked)

    def deselect_all_rows(self):
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.CheckState.Unchecked)

    def _conn_flags(self):
        """Флаги соединения (--loader/--auth). ДОЛЖНЫ идти ДО подкоманды,
        т.к. multi/script не наследуют базовый парсер mtkclient."""
        flags = []
        if not self.using_default_da:
            custom_da = self.edit_da.text().strip()
            if os.path.exists(custom_da):
                flags.extend(["--loader", custom_da])
        auth_p = self.edit_auth.text().strip()
        if auth_p and os.path.exists(auth_p):
            flags.extend(["--auth", auth_p])
        return flags

    def _build_common_mtk_flags(self):
        # Для health-check нужны только флаги соединения (--loader/--auth).
        # Режимных флагов больше нет: галочку скорости убрали, авторебут —
        # отдельной командой reset в конце очереди прошивки.
        return self._conn_flags()

    def _build_cli_invocation(self, mtk_sub_args: list, pre_args: list = None):
        """pre_args — глобальные флаги, вставляются МЕЖДУ mtk.py и подкомандой."""
        pre_args = pre_args or []
        exec_bin = sys.executable
        if getattr(sys, 'frozen', False):
            full_args = ["--mtk-cli", MTK_SCRIPT] + pre_args + mtk_sub_args
        else:
            full_args = [MAIN_ENTRY_SCRIPT, "--mtk-cli", MTK_SCRIPT] + pre_args + mtk_sub_args
        return exec_bin, full_args

    def execute_scatter_flash(self):
        # Собираем отмеченные строки: имя + адрес из scatter + путь к образу.
        rows = []
        nv_touched = []
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).checkState() != Qt.CheckState.Checked:
                continue
            pname = self.table.item(r, 1).text().strip()
            addr = self.table.item(r, 2).text().strip()
            fpath = self.table.item(r, 4).data(Qt.ItemDataRole.UserRole)
            if fpath and os.path.exists(fpath):
                rows.append({"name": pname, "addr": addr, "file": fpath})
                if pname.lower() in {"nvram", "nvdata", "nvcfg", "protect1", "protect2", "proinfo"}:
                    nv_touched.append(pname)

        if not rows:
            QMessageBox.warning(
                self, "SP Flash Tool",
                "Не выбран ни один раздел с существующим файлом образа!\n"
                "Загрузите Scatter-файл или отметьте нужные разделы галочками."
            )
            return

        if nv_touched:
            msg = QMessageBox(self)
            msg.setWindowTitle("Предупреждение о защите сети (NV Guard)")
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setText(
                f"Внимание: вы отметили разделы калибровок сети ({', '.join(nv_touched)}).\n"
                "Запись чужих калибровок может стереть родной IMEI.\n\n"
                "Продолжить прошивку?"
            )
            btn_yes = msg.addButton("Продолжить", QMessageBox.ButtonRole.AcceptRole)
            msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
            msg.setDefaultButton(msg.buttons()[-1])
            msg.exec()
            if msg.clickedButton() != btn_yes:
                return

        # Строим план: preloader->boot1, pgpt->offset 0, остальное->wo <addr>.
        # Это и есть поведение настоящего SP Flash Tool: пишем по адресу,
        # а не ищем раздел по имени в GPT. Чинит preloader/pgpt/boot_a/boot_b.
        plan, skipped = build_scatter_flash_plan(rows)
        if not plan:
            QMessageBox.warning(
                self, "SP Flash Tool",
                "После фильтрации не осталось разделов для записи "
                "(например, выбран только sgpt — он восстанавливается автоматически)."
            )
            return

        # Предупреждение «preloader без pgpt»: для оживления убитого телефона
        # нужны ОБА — preloader (чтобы включился) и pgpt/таблица разделов (чтобы
        # загрузился дальше лого). Если в таблице есть pgpt-строка с файлом, но
        # она НЕ отмечена — предупреждаем (ровно случай с фото 3).
        has_preloader = any(k == "preloader" for k, *_ in plan)
        has_pgpt = any(k == "gpt" for k, *_ in plan)
        pgpt_available_unchecked = False
        for r in range(self.table.rowCount()):
            nm = self.table.item(r, 1).text().strip().lower()
            if nm in ("pgpt", "gpt", "ppt"):
                fpath = self.table.item(r, 4).data(Qt.ItemDataRole.UserRole)
                checked = self.table.item(r, 0).checkState() == Qt.CheckState.Checked
                if fpath and os.path.exists(fpath) and not checked:
                    pgpt_available_unchecked = True
                break
        if has_preloader and not has_pgpt and pgpt_available_unchecked:
            msg = QMessageBox(self)
            msg.setWindowTitle("Таблица разделов (pgpt) не отмечена")
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setText(
                "Ты шьёшь preloader, но pgpt (таблица разделов GPT) НЕ отмечен.\n\n"
                "Без неё телефон включится, но зависнет на лого — он не поймёт,\n"
                "что и откуда грузить. Для оживления нужны ОБА: preloader + pgpt.\n\n"
                "Отметить pgpt и прошить вместе?"
            )
            b_add = msg.addButton("Отметить pgpt и прошить", QMessageBox.ButtonRole.AcceptRole)
            msg.addButton("Шить без pgpt", QMessageBox.ButtonRole.DestructiveRole)
            b_cancel = msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
            msg.setDefaultButton(b_add)
            msg.exec()
            clicked = msg.clickedButton()
            if clicked == b_cancel:
                return
            if clicked == b_add:
                # отмечаем pgpt в таблице и пересобираем выбор
                for r in range(self.table.rowCount()):
                    nm = self.table.item(r, 1).text().strip().lower()
                    if nm in ("pgpt", "gpt", "ppt"):
                        self.table.item(r, 0).setCheckState(Qt.CheckState.Checked)
                        break
                # перезапускаем сбор строк с уже отмеченным pgpt
                self.execute_scatter_flash()
                return

        try:
            staging, subcmds, name_map, preloader_path = stage_images(plan, self.scatter_dir or APP_DIR)
        except Exception as e:
            QMessageBox.critical(self, "SP Flash Tool", f"Не удалось подготовить образы:\n{e}")
            return

        # Авторебут — как ОТДЕЛЬНАЯ команда reset В КОНЦЕ очереди, в той же
        # DA-сессии. Раньше флаг --autoreboot срабатывал после ПЕРВОГО раздела
        # (preloader) и убивал сессию — отсюда баг на 4-м фото.
        reboot_after = self.chk_autoreboot.isChecked()
        if reboot_after:
            subcmds = list(subcmds) + ["reset"]

        multi_arg = ";".join(subcmds)
        pre = self._conn_flags()  # только соединение; скорость/ребут флагами не шлём
        # Если в прошивке есть preloader — отдаём его mtkclient через --preloader:
        # DRAM/EMI-конфиг берётся сразу правильный, без перебора из библиотеки,
        # и уходит сообщение "Failed to dump preloader from ram".
        if preloader_path and os.path.exists(preloader_path):
            pre += ["--preloader", preloader_path]
        sub_args = ["multi", multi_arg]
        exec_bin, full_args = self._build_cli_invocation(sub_args, pre_args=pre)

        self.current_op_mode = "spft_flash"
        self.current_flashing_part = plan[0][1]
        self.stdout_buffer = ""
        # Флаги честного итога (ложный «успешно» при обрыве кабеля — фото 3).
        self._flash_error = False
        self._flash_error_msg = ""
        self._user_stopped = False
        self._preloader_requested = any(k == "preloader" for k, *_ in plan)

        # Подсчёт завершённых разделов — через МНОЖЕСТВО имён, а не счётчик:
        # preloader пишется дважды (boot1+boot2), но это один раздел плана.
        self._flash_total = len(plan)
        self._flash_done = 0
        self._flash_done_parts = set()
        self._addr2name = {}
        for kind, name, addr, _f in plan:
            if kind == "gpt":
                self._addr2name[0] = name
            elif kind == "offset":
                self._addr2name[addr] = name
        # ascii-имя образа -> имя раздела (из stage_images), для "Wrote X"
        self._file2name = dict(name_map)

        plan_lines = "\n".join(
            f"   {kind:9} {name}  →  "
            + ("boot1 + boot2 (основная + резервная копии)" if kind == "preloader"
               else "offset 0x0 (GPT / переразметка)" if kind == "gpt"
               else f"offset {hex(addr)}")
            for kind, name, addr, f in plan
        )
        self.txt_log.appendPlainText(
            f"\n[SPFT] Прошивка по адресам Scatter ({len(plan)} разделов):\n{plan_lines}\n"
            + ("[SPFT] 🛡️ Preloader будет записан в ОБЕ копии (boot1+boot2) — "
               "телефон оживёт даже при повреждённой основной.\n" if self._preloader_requested else "")
            + f"[SPFT] Авторебут после записи: {'Да (reset в конце очереди)' if reboot_after else 'Нет'}"
        )
        if skipped:
            self.txt_log.appendPlainText(
                "[SPFT] Пропущено: " + ", ".join(f"{n} ({why})" for n, why in skipped)
            )
        self.txt_log.appendPlainText(
            "⏳ Подключите выключенный телефон с зажатыми Vol+ и Vol-...\n"
        )

        self.set_busy(True)
        self.scanner_bar.start_scanning(
            f"Ожидание телефона (первый раздел: {self.current_flashing_part})..."
        )
        self.process.setWorkingDirectory(staging)  # cwd = папка с ASCII-копиями образов
        self.process.start(exec_bin, full_args)

    def execute_wipe_data(self):
        """Формат (вайп) userdata + metadata — лечит вечный логотип после прошивки
        (старый /data зашифрован ключами старой системы, Android не монтирует его)."""
        msg = QMessageBox(self)
        msg.setWindowTitle("Формат data")
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setText(
            "Будут стёрты разделы userdata и metadata (все данные пользователя).\n"
            "Это лечит вечный логотип после прошивки (сброс шифрования /data).\n\n"
            "Продолжить?"
        )
        b_yes = msg.addButton("Стереть data", QMessageBox.ButtonRole.AcceptRole)
        msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(msg.buttons()[-1])
        msg.exec()
        if msg.clickedButton() != b_yes:
            return

        reboot_after = self.chk_autoreboot.isChecked()
        cmds = ["e userdata,metadata"]
        if reboot_after:
            cmds.append("reset")
        pre = self._conn_flags()
        exec_bin, full_args = self._build_cli_invocation(["multi", ";".join(cmds)], pre_args=pre)

        self.current_op_mode = "wipe_data"
        self.current_flashing_part = "userdata/metadata"
        self.stdout_buffer = ""
        self._flash_error = False
        self._flash_error_msg = ""
        self._user_stopped = False

        self.txt_log.appendPlainText(
            "\n[SPFT] 🧹 Формат data: стираю userdata + metadata...\n"
            "⏳ Подключите выключенный телефон с зажатыми Vol+ и Vol-...\n"
        )
        self.set_busy(True)
        self.scanner_bar.start_scanning("Формат data (userdata + metadata)...")
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(exec_bin, full_args)

    def execute_health_check(self):
        sub_args = ["printgpt", "--health-check"] + self._build_common_mtk_flags()
        exec_bin, full_args = self._build_cli_invocation(sub_args)

        self.current_op_mode = "health_check"
        self.stdout_buffer = ""
        self.reset_health_ui_cards()

        self.txt_log.appendPlainText(
            "\n[HEALTH] Инициализация диагностики флеш-памяти (eMMC / UFS Smart Check)...\n"
            "⏳ Подключите выключенный телефон с зажатыми кнопками Vol+ и Vol-...\n"
        )

        self.set_busy(True)
        self.scanner_bar.start_scanning("Health Check: Ожидание подключения телефона...")
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(exec_bin, full_args)

    def reset_health_ui_cards(self):
        self._hc_user = "—"
        self._hc_b1 = "—"
        self._hc_b2 = "—"
        self._hc_rpmb = "—"
        self._hc_got_ext = False
        self.lbl_hc_type.setText("💾 Тип и модель чипа:   Сканирование памяти...")
        self.lbl_hc_sizes.setText("📐 Разделы памяти:      Ожидание ответа DA...")
        self.lbl_hc_eol.setText("🛡️ Статус Pre-EOL:       Опрос регистров...")
        self.bar_slc.setValue(0)
        self.bar_slc.setFormat("Ожидание...")
        self.bar_mlc.setValue(0)
        self.bar_mlc.setFormat("Ожидание...")
        self.lbl_hc_verdict.setText("Выполняется чтение структуры накопителя и регистров состояния...")
        self.lbl_hc_verdict.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 600;")

    def parse_health_telemetry(self, text: str):
        user_sz = getattr(self, "_hc_user", "—")
        boot1_sz = getattr(self, "_hc_b1", "—")
        boot2_sz = getattr(self, "_hc_b2", "—")
        rpmb_sz = getattr(self, "_hc_rpmb", "—")
        storage_type = getattr(self, "_hc_stype", "eMMC Flash")
        chip_id = getattr(self, "_hc_cid", "")

        for line in text.splitlines():
            s = line.strip()

            m_u = re.search(r"EMMC\s+USER\s+Size\s*:\s*(0x[0-9a-fA-F]+)", s, re.IGNORECASE)
            if m_u:
                user_sz = format_size_human(int(m_u.group(1), 16))
                self._hc_user = user_sz

            m_b1 = re.search(r"EMMC\s+BOOT1\s+Size\s*:\s*(0x[0-9a-fA-F]+)", s, re.IGNORECASE)
            if m_b1:
                boot1_sz = format_size_human(int(m_b1.group(1), 16))
                self._hc_b1 = boot1_sz

            m_b2 = re.search(r"EMMC\s+BOOT2\s+Size\s*:\s*(0x[0-9a-fA-F]+)", s, re.IGNORECASE)
            if m_b2:
                boot2_sz = format_size_human(int(m_b2.group(1), 16))
                self._hc_b2 = boot2_sz

            m_r = re.search(r"EMMC\s+RPMB\s+Size\s*:\s*(0x[0-9a-fA-F]+)", s, re.IGNORECASE)
            if m_r:
                rpmb_sz = format_size_human(int(m_r.group(1), 16))
                self._hc_rpmb = rpmb_sz

            if "UFS" in s.upper() and "SIZE" in s.upper():
                storage_type = "UFS Storage"
                self._hc_stype = storage_type

            m_cid = re.search(r"\[HEALTH\]\s*CID_NAME\s*=\s*(.+)", s)
            if m_cid:
                chip_id = m_cid.group(1).strip()
                self._hc_cid = chip_id

            m_life = re.search(r"\[HEALTH\]\s*PRE_EOL=(\d+)\s+LIFE_A=(\d+)\s+LIFE_B=(\d+)", s)
            if m_life:
                eol = int(m_life.group(1))
                la = int(m_life.group(2))
                lb = int(m_life.group(3))
                self._apply_ext_csd_values(eol, la, lb)

        if user_sz != "—":
            title_chip = f"{storage_type} ({user_sz})" + (f" | ID: {chip_id}" if chip_id else "")
            self.lbl_hc_type.setText(f"💾 Накопитель:          {title_chip}")
            self.lbl_hc_sizes.setText(
                f"📐 Разделы памяти:      User: {user_sz}  |  Boot1: {boot1_sz}  |  Boot2: {boot2_sz}  |  RPMB: {rpmb_sz}"
            )

    def _apply_ext_csd_values(self, eol: int, la: int, lb: int):
        self._hc_got_ext = True
        if eol == 1:
            self.lbl_hc_eol.setText("🛡️ Статус Pre-EOL:       ✔ 0x01 Normal (Резервные блоки в норме)")
            self.lbl_hc_eol.setStyleSheet("font-size: 12px; font-weight: 700; color: #34d399;")
        elif eol == 2:
            self.lbl_hc_eol.setText("🛡️ Статус Pre-EOL:       ⚠️ 0x02 Warning (Израсходовано >80% резерва)")
            self.lbl_hc_eol.setStyleSheet("font-size: 12px; font-weight: 700; color: #fbbf24;")
        elif eol >= 3:
            self.lbl_hc_eol.setText("🛡️ Статус Pre-EOL:       ✖ 0x03 Urgent (Критический износ / Риск Read-Only!)")
            self.lbl_hc_eol.setStyleSheet("font-size: 12px; font-weight: 700; color: #f87171;")

        def set_bar(bar: QProgressBar, code: int):
            if 1 <= code <= 10:
                pct = code * 10
                bar.setValue(pct)
                bar.setFormat(f"{pct - 10}% - {pct}% износа (0x0{code:X})")
            elif code == 11:
                bar.setValue(100)
                bar.setFormat("100% — Ресурс превышен! (0x0B)")
            else:
                bar.setValue(10)
                bar.setFormat("0% - 10% (Отличное состояние)")

        set_bar(self.bar_slc, la)
        set_bar(self.bar_mlc, lb)

    def finalize_health_verdict(self, exit_code: int):
        user_sz = getattr(self, "_hc_user", "—")
        got_ext = getattr(self, "_hc_got_ext", False)

        if exit_code == 0 and user_sz != "—":
            if got_ext:
                # Регистры износа реально прочитаны — вердикт по ним.
                self.lbl_hc_verdict.setText(
                    f"✔ Вердикт: Флеш-память ({user_sz}) инициализирована, контроллер отвечает, "
                    "таблица GPT читаема. Оценка износа — по регистрам EXT_CSD выше."
                )
                self.lbl_hc_verdict.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700;")
            else:
                # Размеры есть, но регистры износа НЕ пришли — не выдумываем «здорова».
                self.bar_slc.setValue(0)
                self.bar_slc.setFormat("Нет данных EXT_CSD")
                self.bar_mlc.setValue(0)
                self.bar_mlc.setFormat("Нет данных EXT_CSD")
                self.lbl_hc_eol.setText("🛡️ Статус Pre-EOL:       Регистры износа не прочитаны этим DA")
                self.lbl_hc_eol.setStyleSheet("font-size: 12px; font-weight: 700; color: #fbbf24;")
                self.lbl_hc_verdict.setText(
                    f"⚠️ Память ({user_sz}) определилась и GPT читается, но этот DA/модель не вернули "
                    "регистры ресурса EXT_CSD. Данные об износе недоступны — вывод о сроке службы не делается."
                )
                self.lbl_hc_verdict.setStyleSheet("color: #fbbf24; font-size: 12px; font-weight: 700;")
        else:
            self.lbl_hc_verdict.setText(
                "✖ Вердикт: Диагностика не завершена или возникла ошибка инициализации флеш-памяти. "
                "Проверьте подключение устройства и лог терминала."
            )
            self.lbl_hc_verdict.setStyleSheet("color: #f87171; font-size: 12px; font-weight: 700;")

    def stop_process(self):
        self._user_stopped = True
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.kill()
        self.set_busy(False)
        self.scanner_bar.set_idle("Остановлено пользователем")
        self.txt_log.appendPlainText("\n[STOP] Процесс SPFT прерван пользователем.\n")

    def _update_live_progress(self, text: str):
        # 1a. Маркер [SPFT_PART] (если вдруг есть).
        m_part = re.findall(r"\[SPFT_PART\]\s*([a-zA-Z0-9_\-]+)", text)
        if m_part:
            self.current_flashing_part = m_part[-1].strip()

        # 1b. Основной сигнал в режиме multi: "Writing offset 0xADDR ...".
        #     Сопоставляем адрес с именем раздела из scatter-плана.
        addr2name = getattr(self, "_addr2name", None)
        if addr2name:
            for m in re.finditer(r"Writing offset\s+0x([0-9a-fA-F]+)", text):
                nm = addr2name.get(int(m.group(1), 16))
                if nm:
                    self.current_flashing_part = nm

        # 1c. Подтверждение "Wrote <file> to offset/sector" — по имени образа,
        #     завершённые разделы считаем через множество (preloader пишется
        #     дважды в boot1+boot2, но это один раздел — не задваиваем счёт).
        file2name = getattr(self, "_file2name", None)
        done_parts = getattr(self, "_flash_done_parts", None)
        for m in re.finditer(r"Wrote\s+([^\s]+)\s+to\s+(?:offset|sector)", text):
            nm = None
            if file2name:
                nm = file2name.get(os.path.basename(m.group(1)).lower())
                if nm:
                    self.current_flashing_part = nm
            if done_parts is not None:
                done_parts.add(nm or os.path.basename(m.group(1)).lower())
                self._flash_done = len(done_parts)
            else:
                self._flash_done = getattr(self, "_flash_done", 0) + 1

        # 2. Обновляем процент и скорость на полосе прогресса
        matches = re.findall(r"(\d+(?:\.\d+)?)%", text)
        if matches:
            try:
                pct = float(matches[-1])
                m_spd = re.findall(r"(\d+(?:\.\d+)?\s*(?:MB/s|KB/s))", text)
                spd_suffix = f" ({m_spd[-1]})" if m_spd else ""
                if self.current_op_mode == "spft_flash" and self.current_flashing_part:
                    total = getattr(self, "_flash_total", 0)
                    done = getattr(self, "_flash_done", 0)
                    counter = f"[{min(done + 1, total)}/{total}] " if total else ""
                    label = f"{counter}Запись [{self.current_flashing_part}]{spd_suffix}"
                elif self.current_op_mode == "health_check":
                    label = "Диагностика памяти"
                else:
                    label = f"Прошивка SPFT{spd_suffix}"
                self.scanner_bar.set_progress(pct, label)
            except Exception:
                pass

    # Маркеры реального провала операции (а не просто exit-кода 0).
    _ERR_MARKERS = (
        "Failed to write", "USBError", "Input/Output Error",
        "[FATAL CLI ERROR]", "unpack requires a buffer",
        "write_packet_length", "Error on writing",
        "Failed to format", "Couldn't detect partition",
    )

    def _set_soc(self, soc, hw):
        if soc and hw:
            txt = f"{soc} | HW: {hw}"
        elif soc:
            txt = soc
        elif hw:
            txt = f"Неизвестный MTK | HW: {hw}"
        else:
            return
        self.lbl_soc_dot.setStyleSheet("color: #34d399; font-size: 13px;")
        self.lbl_soc_val.setText(txt)
        self.lbl_soc_val.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700;")

    def _scan_stream(self, data: str):
        # 0) Ошибка USB-драйвера (UsbDk/WinUSB) — показываем понятную подсказку.
        hint = usb_driver_hint(data, owner=self)
        if hint:
            self.txt_log.appendPlainText(hint)
            self.scanner_bar.set_idle("Проблема USB-драйвера — см. подсказку в логе")
        # 1) Чипсет (общий детектор, как во вкладке MTK).
        soc, hw = detect_soc_from_text(data)
        if soc or hw:
            self._set_soc(soc, hw)
        # 2) Реальные ошибки в логе.
        done_parts = getattr(self, "_flash_done_parts", set())
        low = data.lower()
        for mk in self._ERR_MARKERS:
            if mk in data:
                # Падение РЕЗЕРВНОЙ копии preloader (boot2) не критично,
                # если основная (boot1) уже записана — на устройствах без boot2.
                if (mk == "Failed to write" and "preloader" in low
                        and "preloader" in done_parts):
                    self.txt_log.appendPlainText(
                        "[SPFT] ⚠️ Резервная копия preloader (boot2) не записана — "
                        "это не критично, основная (boot1) на месте.\n"
                    )
                    continue
                self._flash_error = True
                self._flash_error_msg = mk
                break
        # 3) Живая скорость обмена -> подпись под путём к DA.
        if self.current_op_mode == "spft_flash":
            m = re.findall(r"(\d+(?:\.\d+)?)\s*(MB/s|KB/s)", data)
            if m:
                val, unit = m[-1]
                unit_ru = "МБ/с" if unit == "MB/s" else "КБ/с"
                self._refresh_da_status(speed_text=f"{val} {unit_ru}")

    def handle_stdout(self):
        raw = self.process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        data = strip_ansi_codes(raw)
        self._update_live_progress(data)
        self._scan_stream(data)
        if self.current_op_mode == "health_check":
            self.parse_health_telemetry(data)
        append_smart_log(self.txt_log, data)

    def handle_stderr(self):
        raw = self.process.readAllStandardError().data().decode("utf-8", errors="replace")
        data = strip_ansi_codes(raw)
        self._update_live_progress(data)
        self._scan_stream(data)
        if self.current_op_mode == "health_check":
            self.parse_health_telemetry(data)
        append_smart_log(self.txt_log, data)

    def process_finished(self, exit_code, exit_status):
        self.set_busy(False)
        self.txt_log.appendPlainText(f"\n[DONE] Операция SPFT завершена (код: {exit_code})\n")

        if self.current_op_mode == "health_check":
            self.scanner_bar.set_idle(f"Завершено (код: {exit_code})")
            self.finalize_health_verdict(exit_code)
            self.current_op_mode = None
            return

        if self.current_op_mode == "wipe_data":
            err = getattr(self, "_flash_error", False)
            stopped = getattr(self, "_user_stopped", False)
            if stopped:
                self.scanner_bar.set_idle("Остановлено пользователем")
            elif err or exit_code != 0:
                self.scanner_bar.set_idle("Ошибка форматирования data")
                QMessageBox.critical(
                    self, "Формат data",
                    f"Не удалось стереть data.\nОшибка: {getattr(self, '_flash_error_msg', '')}\n"
                    "Проверьте подключение и лог."
                )
            else:
                self.scanner_bar.set_idle("data отформатирована")
                QMessageBox.information(
                    self, "Формат data",
                    "userdata + metadata стёрты. Теперь телефон должен загрузиться\n"
                    "за логотип — Android пересоздаст /data при первом запуске."
                )
            self.current_op_mode = None
            return

        if self.current_op_mode == "spft_flash":
            total = getattr(self, "_flash_total", 0)
            done = getattr(self, "_flash_done", 0)
            err = getattr(self, "_flash_error", False)
            stopped = getattr(self, "_user_stopped", False)

            if stopped:
                self.scanner_bar.set_idle("Остановлено пользователем")
            elif err or (total and done < total) or exit_code != 0:
                # НЕ успех — честно сообщаем, даже если код выхода 0
                # (обрыв USB-кабеля даёт код 0, но запись оборвана — фото 3).
                self.scanner_bar.set_idle(f"Ошибка на разделе [{self.current_flashing_part}]")
                lines = ["Прошивка НЕ завершена успешно.", "",
                         f"Записано разделов: {done} из {total}."]
                if err:
                    lines.append(f"Ошибка в логе: {getattr(self, '_flash_error_msg', '')}")
                if total and done < total:
                    lines.append(
                        f"Оборвано на разделе [{self.current_flashing_part}]. "
                        "Вероятен обрыв USB-кабеля или сбой DA — проверьте кабель и повторите."
                    )
                QMessageBox.critical(self, "SP Flash Tool (BP)", "\n".join(lines))
            else:
                self.scanner_bar.set_idle("Прошивка успешно завершена")
                done_parts = getattr(self, "_flash_done_parts", set())
                extra = ""
                if getattr(self, "_preloader_requested", False):
                    if "preloader" in done_parts:
                        extra = "\n🛡️ Preloader записан в boot1 + boot2 (основная + резервная)."
                    else:
                        extra = "\n⚠️ Preloader был отмечен, но подтверждения записи в логе нет — проверьте лог!"
                QMessageBox.information(
                    self, "SP Flash Tool (BP)",
                    f"Прошивка по Scatter успешно завершена!\n"
                    f"Записано разделов: {done} из {total}.{extra}"
                )
        self.current_op_mode = None

    def set_busy(self, is_busy: bool):
        self.btn_start_flash.setEnabled(not is_busy)
        self.btn_wipe_data.setEnabled(not is_busy)
        self.btn_run_health.setEnabled(not is_busy)
        self.btn_browse_scatter.setEnabled(not is_busy)
        self.btn_browse_da.setEnabled(not is_busy)
        self.btn_reset_da.setEnabled(not is_busy)
        self.btn_stop_spft.setEnabled(is_busy)
        self.btn_stop_hc.setEnabled(is_busy)
        self.btn_stop_spft.set_role("danger_act" if is_busy else "secondary")
        self.btn_stop_hc.set_role("danger_act" if is_busy else "secondary")

    def apply_spft_theme(self):
        style = """
            QGroupBox {
                border: 1px solid #28203d;
                border-radius: 14px;
                margin-top: 10px;
                font-weight: 700;
                padding-top: 14px;
                background-color: #13111c;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 14px;
                padding: 0 6px;
                color: #a78bfa;
            }
            #verdictCard {
                background-color: #181524;
                border: 1px solid #2e2647;
                border-radius: 12px;
                padding: 8px;
            }
            QTableWidget {
                background-color: #0b0a10;
                border: 1px solid #251e38;
                border-radius: 12px;
                gridline-color: #1b1629;
                color: #f8fafc;
                selection-background-color: #4c1d95;
            }
            QHeaderView::section {
                background-color: #181424;
                color: #c4b5fd;
                font-weight: 700;
                border: none;
                border-bottom: 1px solid #2e2546;
                padding: 6px;
            }
            QProgressBar {
                background-color: #0b0a10;
                border: 1px solid #2d2546;
                border-radius: 8px;
                text-align: center;
                color: #f8fafc;
                font-weight: 700;
            }
            QProgressBar::chunk {
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6d28d9, stop:1 #10b981);
                border-radius: 7px;
            }
            QLineEdit {
                background-color: #0b0a10;
                border: 1px solid #29213d;
                border-radius: 10px;
                padding: 5px 10px;
                color: #f8fafc;
                selection-background-color: #7c3aed;
            }
            QLineEdit:focus {
                border-color: #8b5cf6;
            }
            QPlainTextEdit {
                background-color: #09080d;
                border: 1px solid #241d36;
                border-radius: 12px;
                color: #ddd6fe;
                padding: 10px;
            }
        """
        self.setStyleSheet(style)
