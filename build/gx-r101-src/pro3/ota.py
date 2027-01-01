"""The version check is silent until a newer signed release is available."""
from pathlib import Path
import sys

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QApplication, QProgressDialog, QFileDialog

from . import RELEASE, trust, update, display_version
from .firmware import pretty
from .panels import notice
from .work import Task, Interrupted


def check_updates(owner, auto=False):
    if not owner.session:
        if not auto:
            notice(owner, "Программа открыта офлайн", "Для обновлений войдите в Guard через интернет.")
        return
    if getattr(owner, "version_task", None) and owner.version_task.running:
        return
    btn = owner.shell.rail.update_button
    btn.setEnabled(False)
    btn.setToolTip("Проверка обновлений…")

    def ready(pair):
        if owner.closing:
            return
        payload, signed = pair
        if trust.version(payload["version"]) == RELEASE:
            btn.setToolTip("Установлена последняя версия")
            if not auto and not owner.devices_busy() and not owner.updating:
                if getattr(sys,"frozen",False):
                    offer_migration(owner,signed,payload)
                else:
                    notice(owner, "Установлена последняя версия", "GSMXAR Tool " + display_version(payload["version"]))
            return
        text = f"Доступна GSMXAR Tool {display_version(payload['version'])}"
        btn.setToolTip(text)
        btn.set_role("active")
        # Never cover a modal prompt or interrupt an active USB transaction.
        if owner.devices_busy() or owner.updating or QApplication.activeModalWidget():
            return
        if not getattr(sys, "frozen", False):
            if not auto:
                notice(owner, text, "Установка обновлений доступна в собранном EXE.")
            return
        body = (payload["notes"] + "\n\nЗагрузка   " + pretty(payload["file"]["size"]) +
                "\nПрограмма перезапустится. Предыдущая версия останется рядом с расширением .old.")
        if notice(owner, text, body, True, payload["file"]["sha256"], "Обновить"):
            download(owner, signed)

    def failed(exc):
        btn.setToolTip("Обновления   ·   Повторить проверку")
        if not auto and not owner.closing:
            notice(owner, "Не удалось проверить обновления", str(exc))

    owner.version_task = Task(owner, lambda _: update.check(owner.session), ready, failed, cleanup=owner.sync_lock)


def offer_migration(owner, signed, payload):
    title = "Установлена GSMXAR Tool " + display_version(payload["version"])
    body = "Прежнюю копию MTKClient Pro V2 или V3 можно обновить отдельно. При замене её имя и ярлыки сохранятся."
    if not notice(owner,title,body,True,action="Выбрать старую версию"):
        return
    path,_ = QFileDialog.getOpenFileName(owner,"Укажите MTKClient Pro V2 или V3", "", "Windows (*.exe)")
    if not path or owner.devices_busy() or owner.updating:
        return
    if not notice(owner,"Обновить эту копию программы?",path + "\n\nСтарая версия останется рядом как .exe.old.",
                  True,action="Заменить на GSMXAR Tool"):
        return
    owner.updating=True
    owner.sync_lock()
    def done():
        owner.updating=False
        owner.sync_lock()
    owner.install_task = Task(owner, lambda _: update.migrate_legacy(path,sys.executable,signed),
        lambda p:notice(owner,"Копия обновлена", "Резервная копия\n" + str(p)),
        lambda exc:notice(owner,"Не удалось заменить копию",str(exc)),cleanup=done)


def download(owner, signed):
    if owner.closing or owner.devices_busy() or owner.updating:
        return
    owner.fb_page.cancel_probe()
    owner.updating = True
    owner.sync_lock()
    window = QProgressDialog("Подготовка…", "Отмена", 0, 1000, owner)
    window.setWindowTitle("Обновление GSMXAR Tool")
    window.setMinimumWidth(420)
    window.setAutoClose(False)
    window.setAutoReset(False)
    window.setWindowModality(Qt.WindowModality.WindowModal)
    window.setMinimumDuration(0)
    window.setValue(0)
    window.show()

    def progress(done, total):
        if total:
            window.setLabelText("Загрузка   ·   " + pretty(done) + " / " + pretty(total))
            window.setValue(int(done*1000/total))
        else:
            window.setCancelButton(None)
            window.setLabelText("Подготовка к перезапуску…")
            window.setRange(0,0)

    def end():
        window.hide()
        window.deleteLater()
        owner.updating = False
        owner.sync_lock()

    def failed(exc):
        end()
        if not isinstance(exc, Interrupted):
            notice(owner, "Обновление не установлено", str(exc) + "\nТекущая версия сохранена.")

    def restart(pending):
        if owner.devices_busy():
            failed("Дождитесь окончания операции и повторите обновление.")
            return
        try:
            pending.commit()
        except (ValueError, OSError) as exc:
            failed(exc)
            return
        end()
        owner.close()
        QApplication.quit()

    job = Task(owner, lambda tick: update.prepare(Path(sys.executable), signed, owner.session, tick),
               restart, failed, progress)
    window.canceled.connect(job.cancel)
    owner.install_task = job


def confirm_startup(dialog):
    if not (getattr(sys, "frozen", False) and len(sys.argv)==3 and sys.argv[1] in ("--installed", "--restored")):
        return
    restored = sys.argv[1] == "--restored"
    target, nonce = Path(sys.executable), sys.argv[2]

    def clean(attempt=0):
        if not update.cleanup(target, nonce) and attempt < 12:
            QTimer.singleShot(2200, lambda: clean(attempt+1))

    def acknowledge():
        nonlocal target
        try:
            target = update.location(target)
            update.acknowledge(target, nonce, restored)
        except (OSError, ValueError):
            dialog.reject()
            return
        QTimer.singleShot(2500, clean)
        if restored:
            notice(dialog, "Предыдущая версия восстановлена", "Новая программа не подтвердила запуск.")

    QTimer.singleShot(0, acknowledge)
