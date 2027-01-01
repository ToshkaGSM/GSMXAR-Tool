"""Same DA controls on both tabs. Only signed metadata and package candidates are shared."""
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

from pro_ui import Button, FitLabel, label
from . import agents, catalog
from .agent_picker import AgentPicker
from .panels import narrow, notice, small


def _key(value):
    return value["id"] if isinstance(value, dict) else value


class AgentControls:
    service_mode = False

    def init_agents(self):
        self.custom_da, self.custom_auth = "", ""
        self.preferred = "auto"
        self.last_chip = ()
        self.agent = AgentPicker()
        self.agent.setMaxVisibleItems(16)
        self.agent.currentIndexChanged.connect(self._agent_status)
        self.agent.activated.connect(self._on_agent)
        self.update_catalog = small("refresh", "Обновить подписанный каталог DA и Auth", self.fetch_profiles)
        self.detect_da = Button("Определить", symbol="scan")
        self.detect_da.setToolTip("Определить чип выключенного телефона по USB и показать подходящий DA.\n"
                                  "Без запуска DA и записи. Для следующей операции подключите телефон заново.")
        self.detect_da.clicked.connect(self.identify)
        self.choose_da = Button("Свой DA", symbol="folder")
        self.choose_da.clicked.connect(self.browse_custom_da)
        self.choose_auth = Button("Auth", symbol="lock")
        self.choose_auth.clicked.connect(self.browse_auth_file)
        self.detail = narrow(FitLabel(), 64)

    def hint(self):
        return agents.Hint.from_scatter(self.fw.scatter if self.fw else None)

    def _on_agent(self, index):
        if self.agent.itemData(index) == "manual" and not self.custom_da:
            self.browse_custom_da()

    def _list(self):
        if self.agent.popup.isVisible():
            self.agent.hidePopup()
        sc = self.fw.scatter if self.fw and not self.service_mode else None
        hint = self.hint()
        suggestion = self.suggestion = agents.recommend(self.models, hint, self.last_chip)
        pinned = [p["id"] for p in suggestion.candidates]
        matches = [p for p in self.models if catalog.matches(p, sc)]
        matches.sort(key=lambda p: (p["id"] not in pinned, p["platform"] not in self.last_chip,
                                    not p["tested"], not p["projects"], p["model"].casefold()))
        with QSignalBlocker(self.agent):
            self.agent.clear()
            auto_name = ("Авто  ·  " + suggestion.label if suggestion.profile else
                         "Авто  ·  Уточните профиль" if suggestion.reason else "Автоподбор по чипу")
            self.agent.addItem(auto_name, "auto")
            for profile in matches:
                title = profile["model"]
                if profile["platform"] not in title:
                    title += "  ·  " + profile["platform"]
                title += "  ·  " + ("DA + Auth" if profile["auth"] else catalog.source_title(profile))
                self.agent.addItem(title, profile)
            for candidate in self.fw.agents if self.fw else ():
                title = "Из прошивки  ·  " + candidate.da.name + ("  +  Auth" if candidate.auth else "")
                self.agent.addItem(title, candidate)
            self.agent.addItem("Свой DA" + ("  ·  " + Path(self.custom_da).name if self.custom_da else ""), "manual")
            self.agent.addItem("Универсальный DA  ·  mtkclient", "universal")
            idx = next((i for i in range(self.agent.count())
                        if _key(self.agent.itemData(i)) == self.preferred), None)
            if idx is None and self.preferred not in ("auto", None):
                # If a refreshed catalog or a new Scatter removed a deliberate
                # choice, require another selection instead of switching silently.
                self.agent.insertItem(1, "Выберите DA заново", "missing")
                idx = 1
            self.agent.setCurrentIndex(idx or 0)
        self._agent_status()

    def _agent_status(self):
        selected = self.agent.currentData()
        if selected != "missing":
            self.preferred = _key(selected)
        manual = selected == "manual"
        auto = selected == "auto"
        profile = self.suggestion.profile if auto else selected
        has_auth = (manual and self.custom_auth or isinstance(profile, catalog.PackageAgent) and profile.auth
                    or isinstance(profile, dict) and profile["auth"])
        self.choose_auth.setEnabled(not self.busy and manual and bool(self.custom_da))
        self.choose_auth.setText("Auth  ✓" if has_auth else "Auth")
        self.choose_auth.setToolTip(self.custom_auth + "\nНажмите, чтобы сменить или убрать Auth."
                                    if manual and self.custom_auth else "Выберите парный Auth для своего DA."
                                    if manual else "Для ручного выбора Auth сначала укажите свой DA.")
        warn = False
        if isinstance(profile, dict):
            status = catalog.source_title(profile)
            if auto:
                status = ("Проект " + self.hint().project if self.suggestion.scope == "project"
                          else "Чип " + profile["platform"])
            name = profile["bundled"] or profile["origin"]
            details = f"{status}  ·  {name}  ·  " + ("DA + Auth" if profile["auth"] else "Без Auth")
            tip = (profile["origin"] + "\n" + profile["da"]["sha256"] + "\n" +
                   ("Проверен на устройстве." if profile["tested"] else "На этой модели работа не подтверждена."))
        elif isinstance(profile, catalog.PackageAgent):
            details = "Из папки прошивки   ·   " + ("DA + Auth" if profile.auth else "Без Auth")
            tip = str(profile.da) + "\n" + str(profile.auth or "") + "\nПодлинность комплекта не проверена."
        elif manual:
            details = ("Свой DA" if self.custom_da else "Укажите DA") + ("   +   Auth" if self.custom_auth else "   ·   Без Auth")
            tip = self.custom_da + "\n" + self.custom_auth
        elif auto:
            warn = bool(self.suggestion.reason)
            details = self.suggestion.reason or "Подбор DA при подключении телефона"
            tip = "Автоподбор по проекту и чипу. Проверка при каждом подключении. Файлы из прошивки выбираются вручную."
        elif selected == "universal":
            details = "Встроенные DA mtkclient  ·  Без Auth"
            tip = "Выбор по идентификатору и ревизии чипа без каталога моделей."
        else:
            warn = True
            details = tip = "Выбранный DA больше недоступен. Выберите другой профиль."
        if self.last_chip and not auto:
            tip += "\nПоследнее определение   ·   " + " / ".join(self.last_chip) + ". Ручной выбор сохранён."
        if self.busy_catalog:
            details = "Обновление каталога…"
        if self.catalog_note:
            tip += "\n" + self.catalog_note
        self.detail.setText(details)
        self.detail.setStyleSheet("color:#ffc480" if warn else "")
        self.agent.setToolTip(details + "\n" + tip)
        self.detail.setToolTip(details + "\n" + tip)
        self.refresh()

    def selection(self, *, check_only=False):
        selected = self.agent.currentData()
        if isinstance(selected, catalog.PackageAgent) and not check_only:
            details = str(selected.da) + ("\n" + str(selected.auth) if selected.auth else "")
            if not notice(self, "Использовать DA из папки прошивки?", details +
                          "\n\nПроверьте модель и ревизию платы. Подлинность комплекта не проверена. "
                          "Используйте только файлы производителя.", True, selected.digest, "Использовать"):
                return None
        try:
            return agents.selected_options(selected, self.models, self.hint(), self.custom_da, self.custom_auth)
        except ValueError as exc:
            notice(self, "Проверьте выбор DA", str(exc))
            return None

    def forget_detection(self):
        if self.last_chip:
            self.last_chip = ()
            self._list()

    def detected(self, name, hw):
        self.last_chip = agents.platforms(name)
        self._list()
        result = self.suggestion
        self.log(f"Обнаружен чип   ·   {name}   ·   {hw}")
        if result.profile:
            file = result.profile["bundled"] or result.profile["origin"]
            self.log(f"Рекомендация   ·   {result.label}   ·   {file}")
            if result.scope == "chip":
                self.log("Точная модель по коду чипа не определяется.")
        else:
            self.log(result.reason or "Нет подходящего профиля DA.")
            if result.candidates:
                self.log("Варианты   ·   " + ", ".join(p["model"] for p in result.candidates[:12]))
        if self.agent.currentData() != "auto":
            self.log("Ручной выбор сохранён. Чтобы включить автоподбор, выберите первую строку списка.")
        self.log("DA не запускался. Перед следующей операцией подключите телефон заново.")
        return result

    def browse_custom_da(self):
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Заводской агент MediaTek", "", "Загрузчик (*.bin *.da);;Все файлы (*)")
        if path:
            try:
                catalog.da_codes(path)
            except (OSError, ValueError) as exc:
                notice(self, "Не удалось открыть DA", str(exc))
                return
            self.custom_da, self.custom_auth = path, ""
            self.preferred = "manual"
        elif not self.custom_da and self.preferred == "manual":
            self.preferred = "auto"
        self._list()

    def browse_auth_file(self):
        if self.busy or not self.custom_da or self.agent.currentData() != "manual":
            return
        if self.custom_auth and notice(self, "Убрать текущий Auth?", Path(self.custom_auth).name, True, action="Убрать"):
            self.custom_auth = ""
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Парный Auth для выбранного DA", "", "Auth (*.auth *.bin)")
            if path:
                self.custom_auth = path
        self._agent_status()


class ServiceAgents(QWidget, AgentControls):
    """MediaTek selection never inherits a model, DA or Auth chosen on another tab."""
    service_mode = True
    changed = pyqtSignal()

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.models, self.fw = [], None
        self.busy_catalog, self.catalog_note = False, ""
        self.init_agents()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(label("Агент DA", "strong"))
        top.addWidget(self.agent, 1)
        top.addWidget(self.update_catalog)
        box.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(6)
        for button in (self.detect_da, self.choose_da, self.choose_auth):
            row.addWidget(button, 1)
        box.addLayout(row)
        box.addWidget(self.detail)
        self._list()

    @property
    def busy(self):
        return self.owner.service.busy

    def identify(self):
        self.owner.service.request("detect")

    def log(self, text):
        self.owner.log(text)

    def fetch_profiles(self):
        if not self.busy:
            self.owner.spft_page.fetch_profiles(reporter=self.log)

    def hint(self):
        return agents.Hint.from_memory(self.owner.preloader_picker.profile
                                       if self.owner.chk_preloader.isChecked() else None)

    def sync(self):
        peer = self.owner.spft_page
        self.models, self.fw = peer.models, peer.fw
        self.busy_catalog, self.catalog_note = peer.busy_catalog, peer.catalog_note
        self.update_catalog.setEnabled(not self.busy_catalog)
        self._list()

    def refresh(self):
        self.changed.emit()
