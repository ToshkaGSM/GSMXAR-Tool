"""GSMXAR Tool • shared desktop theme. Keep typography in device independent pixels."""
from pathlib import Path

THEME = """
QMainWindow, QDialog, QWidget#root, QMessageBox { background:#0f1013; }
QWidget { color:#ebecef; font-family:'Manrope','Segoe UI'; font-size:13px; font-weight:500;
          selection-background-color:#70422f; selection-color:white; }
QWidget:disabled { color:#777b83; }
QLabel { background:transparent; border:none; }
QLabel#brand { font-size:17px; font-weight:800; color:#f8f8fa; }
QLabel#pro { color:#ff8855; font-weight:700; }
QLabel#pageTitle { font-size:24px; font-weight:800; color:#f8f8fa; }
QLabel#heroTitle { font-size:31px; font-weight:800; color:#ffffff; }
QLabel#headline { font-size:20px; font-weight:800; color:#f7f7f8; }
QLabel#section { font-size:16px; font-weight:700; color:#f5f5f7; }
QLabel#emptyTitle { font-size:15px; font-weight:700; color:#e4e6eb; }
QLabel#eyebrow, QLabel#muted { color:#aeb2bb; }
QLabel#note { color:#b6bac1; }
QLabel#strong, QLabel#cardValue { color:#eeeef1; font-weight:700; font-size:14px; }
QLabel#mono, QLabel#navVersion, QLabel#metric, QLabel#micro, QLabel#overline, QLabel#key, QLineEdit#command, QLineEdit#code,
QLineEdit#hash, QPlainTextEdit { font-family:'JetBrains Mono','Consolas'; }
QLabel#navVersion, QLabel#micro { color:#a4a9b3; font-size:11px; letter-spacing:1px; }
QLabel#micro { letter-spacing:0.3px; }
QLabel#mono { color:#c0c3ca; }
QLabel#metric { color:white; font-size:20px; font-weight:600; }
QLabel#overline { color:#ff8a55; font-size:11px; font-weight:600; letter-spacing:1px; }
QLabel#ready { color:#63ddb1; font-weight:600; }
QLabel#warning { color:#ffbb70; }
QLabel#err { color:#ff8b89; }
QLabel#tag, QLabel#purple, QLabel#key, QLabel#chip { font-weight:600; font-size:12px; border-radius:6px; padding:4px 8px; }
QLabel#tag { color:#68deb1; background:#18352c; }
QLabel#purple { color:#c7bcff; background:#2e2942; }
QLabel#chip { color:#ff995f; background:#38251e; }
QLabel#key { color:#bfc3cc; background:#26282f; border:1px solid #373a41; font-size:11px; padding:2px 6px; }
QFrame#rail { background:#141519; border:none; border-right:1px solid #282a30; }
QFrame#top { background:transparent; border:none; }
QFrame#segments, QFrame#portBadge, QFrame#socBar, QFrame#spftSocBar, QFrame#inset {
    background:#111216; border:1px solid #2b2d33; border-radius:9px; }
QFrame#portBadge { background:#191a1f; border-color:#303139; }
QFrame#statusCard, QFrame#panel, QFrame#fbConsoleFrame, QFrame#verdictCard, QFrame#card, QFrame#guardBox {
    background:#191a1f; border:1px solid #2c2e35; border-radius:13px; }
QFrame#source { background:qlineargradient(x1:0,y1:0,x2:0.8,y2:1,stop:0 #202126,stop:1 #191a1f);
                border:1px solid #34353d; border-radius:12px; }
QFrame#source[drop="true"], QFrame#gridEmpty[drop="true"] { border-color:#ff7944; background:#2b201d; }
QFrame#rule { background:#2b2d33; border:none; }
QFrame#gridEmpty { background:#14151a; border:1px dashed #3b3e46; border-radius:11px; }
QGroupBox { background:#191a1f; border:1px solid #2c2e35; border-radius:13px; font-size:14px;
            font-weight:700; color:#f4f4f6; padding:31px 5px 5px 5px; margin:0; }
QGroupBox::title { subcontrol-origin:border; subcontrol-position:top left; top:10px; left:15px; }
QPushButton { background:#25272e; border:1px solid #393b43; border-radius:8px; color:#e4e6eb;
              padding:5px 10px; font-weight:600; }
QPushButton:hover { background:#303139; border-color:#4b4d57; color:white; }
QPushButton:pressed { background:#1b1c21; }
QPushButton[variant="primary"] { background:#ff753c; color:#211008; border:1px solid #ff894d; font-weight:800; font-size:13px; }
QPushButton[variant="primary"]:hover { background:#ff9058; border-color:#ffa16c; }
QPushButton[variant="primary"]:pressed { background:#e55c27; }
QPushButton[variant="tab"], QPushButton[variant="active"] { padding:5px 10px; font-size:13px; }
QPushButton[variant="tab"] { background:transparent; color:#b0b4bd; border-color:transparent; }
QPushButton[variant="tab"]:hover { background:#23252b; color:#f8f8f9; }
QPushButton[variant="active"] { background:#3a261f; color:#ff9461; border-color:#543225; }
QPushButton[variant="danger"] { color:#ff9e9a; background:#342123; border-color:#5b3437; }
QPushButton[variant="danger"]:hover { background:#472629; border-color:#884043; }
QPushButton:disabled, QPushButton[variant="primary"]:disabled, QPushButton[variant="danger"]:disabled {
    color:#7f828c; background:#1b1c21; border-color:#2b2d33; }
QPushButton[variant="locked"]:disabled { background:#342921; border-color:#58422b; color:#f3bf85; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QCheckBox:focus, QListWidget:focus { border-color:#ff9968; }
QPushButton[variant="primary"]:focus { border-color:#ffe0cc; }
QPushButton#adbCommand { text-align:left; padding:5px 10px; background:#202127; border-color:#303139; }
QPushButton#adbCommand:hover { border-color:#805038; background:#32251f; color:#ffb18a; }
QPushButton#adbCommand:focus { border-color:#ff8b52; }
QPushButton#adbCommand:disabled { background:#1b1c21; border-color:#2b2c33; color:#888d98; }
QPushButton#recoveryQuick { padding:4px 21px 4px 9px; font-size:13px; }
QPushButton#recoveryQuick::menu-indicator { image:url("%DIR%/drop.svg"); width:13px; height:13px;
    subcontrol-origin:padding; subcontrol-position:center right; right:6px; }
QListWidget#recoveryFiles { padding:4px; background:#121318; }
QListWidget#recoveryFiles::item { padding:0 3px; border:1px solid transparent; }
QListWidget#recoveryFiles::item:hover { background:#202127; }
QListWidget#recoveryFiles::item:selected { background:#30231f; border:1px solid #895034; }
QListWidget#recoveryFiles[drop="true"] { border-color:#ff7944; }
QPushButton#navButton { text-align:left; padding:6px 12px; border-radius:8px; }
QPushButton#navButton[variant="active"] { background:#35241e; color:#ff8b52; border-color:#493025; }
QPushButton#navButton[compact="true"] { text-align:center; padding:4px; }
QPushButton#navButton[variant="tab"]:focus { border-color:#454750; }
QPushButton#navButton:disabled { background:transparent; border-color:transparent; color:#777a83; }
QPushButton#searchButton { text-align:left; border:1px solid #303138; color:#9fa3ad; padding-left:12px; background:#191a1f; }
QPushButton#searchButton:hover { background:#23252c; color:white; border-color:#484951; }
QPushButton#searchButton:focus { border-color:#ff8b52; }
QPushButton#tile, QPushButton#shortcut { text-align:left; padding:0; border-radius:12px; background:#191a1f; border-color:#2c2e35; }
QPushButton#shortcut { background:transparent; border-color:transparent; border-radius:8px; }
QPushButton#tile:hover, QPushButton#shortcut:hover { background:#23252b; border-color:#41444e; }
QPushButton#tile:focus, QPushButton#shortcut:focus { border-color:#f58a53; }
QPushButton#tile:pressed, QPushButton#shortcut:pressed { background:#272930; }
QPushButton#circle { padding:0; background:#24252c; border-radius:16px; border-color:#404249; }
QPushButton#circle:hover { background:#37383e; }
QPushButton::menu-indicator { width:14px; height:14px; }
QLineEdit, QComboBox, QTableWidget, QPlainTextEdit, QListWidget {
    background:#101115; color:#e7e8ee; border:1px solid #34363f; border-radius:8px; padding:6px 9px; }
QLineEdit:read-only { color:#c2c6cd; }
QLineEdit:disabled, QComboBox:disabled { background:#16171c; color:#808490; border-color:#2c2e34; }
QLineEdit#command { color:#ff9966; }
QLineEdit#code { font-size:19px; font-weight:700; color:#ff9863; padding:8px; }
QComboBox { combobox-popup:0; padding-right:25px; }
QComboBox QLineEdit { padding:0; border:none; }
QComboBox::down-arrow { image:url("%DIR%/drop.svg"); width:14px; height:14px; }
QComboBox::drop-down { subcontrol-origin:border; subcontrol-position:center right; width:27px; border:none; }
QComboBox QAbstractItemView, QMenu { background:#202127; color:#e8e9ed; border:1px solid #41434d; padding:4px; outline:none; }
QComboBox QAbstractItemView::item, QMenu::item, QListWidget::item { padding:6px 10px; border-radius:6px; }
QComboBox QAbstractItemView::item:selected, QMenu::item:selected, QListWidget::item:selected { background:#493024; color:white; }
QMenu::item:disabled { color:#848792; }
QMenu::separator { height:1px; background:#393b42; margin:4px 8px; }
QPlainTextEdit { background:#101115; padding:10px; color:#c4c9d2; border-radius:10px; border-color:#2a2c33; }
QTableWidget { gridline-color:#272930; padding:0; alternate-background-color:#17181d; selection-background-color:#422c23; outline:none; }
QTableWidget::item { padding:3px; border-bottom:1px solid #23252b; }
QTableWidget::item:selected { background:#422c23; color:#fff1e9; }
QTableView#zipFiles { background:#121318; alternate-background-color:#16171c; color:#e7e8ee;
    gridline-color:#272930; border:1px solid #30313b; border-radius:8px; padding:0; outline:none; }
QTableView#zipFiles::item { border-bottom:1px solid #23252b; padding:3px 7px; }
QTableView#zipFiles::item:hover { background:#202229; }
QTableView#zipFiles::item:selected { background:#422c23; color:#fff1e9; }
QTableView#zipFiles QHeaderView::section { padding:7px; }
QHeaderView::section { background:#22242a; border:none; border-bottom:1px solid #35373f; color:#bbbfc8; padding:7px 4px; font-size:13px; font-weight:600; }
QTableCornerButton::section { background:#22242a; border:none; }
QScrollArea, QScrollArea > QWidget > QWidget, QScrollArea > QWidget, QSplitter { background:transparent; border:none; }
QSplitter::handle { background:#303139; margin:5px 1px; border-radius:1px; }
QSplitter::handle:hover { background:#d86e40; }
QScrollBar:vertical { width:9px; background:transparent; }
QScrollBar:horizontal { height:9px; background:transparent; }
QScrollBar::handle { background:#41444e; border-radius:4px; min-height:24px; min-width:24px; }
QScrollBar::handle:hover { background:#666a76; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
QCheckBox { spacing:7px; }
QTableWidget::indicator, QCheckBox::indicator { width:16px; height:16px; }
QTableWidget::indicator:unchecked, QCheckBox::indicator:unchecked { border-radius:4px; background:#101115; border:1px solid #575c66; }
QTableWidget::indicator:unchecked:hover, QCheckBox::indicator:unchecked:hover { border-color:#ff874f; }
QTableWidget::indicator:checked, QCheckBox::indicator:checked { border:1px solid transparent; image:url("%DIR%/checked.svg"); }
QTableWidget::indicator:indeterminate { border:1px solid #49372b; }
QCheckBox::indicator:unchecked:disabled { border-color:#36383f; background:#1c1e23; }
QProgressBar { background:#292b32; border:0; border-radius:4px; text-align:center; }
QProgressBar::chunk { background:#ff773b; border-radius:4px; }
QToolTip { color:white; background:#292b32; border:1px solid #454851; padding:6px; }
""".replace("%DIR%", (Path(__file__).resolve().parent / "icons").as_posix())
