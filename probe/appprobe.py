"""Frozen entry: the real app, signing in, then restarting through the real update swap."""
import os
import shutil
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

WORK = Path(os.environ["PROBE_DIR"])
with open(WORK / "log.txt", "a", encoding="utf-8") as _out:
    _out.write("process started\n")


def say(text):
    with open(WORK / "log.txt", "a", encoding="utf-8") as out:
        out.write(text + "\n")


def main():
    import gui_main  # noqa: F401 -- the release's own start-up configuration

    second = (WORK / "phase").exists()
    say(f"{'second' if second else 'first'}: pid {os.getpid()} exe {sys.executable}")
    app = QApplication(sys.argv[:1])
    from gui import site_browser
    from gui.main_window_pyside import MainWindow
    from shared.updater import arm_install, staging_dir

    window = MainWindow()
    pm = window.profile_manager
    if pm.load_client_config("M") is None:
        pm.create_client_profile("M", "M Cosmetics")
        address = f"https://127.0.0.1:{os.environ['PROBE_PORT']}"

        def add(config):
            config["shops"] = [{"type": "woocommerce", "name": "Woo", "address": address, "counts": []}]

        pm.modify_client_config("M", add)
    window.show()
    done = []

    def finish():
        if done:
            return
        done.append(True)
        if second:
            (WORK / "done").write_text("ok")
        else:
            (WORK / "phase").write_text("second")
            app_dir = Path(sys.executable).parent
            shutil.copytree(app_dir, staging_dir(app_dir))
            arm_install(app_dir, staging_dir(app_dir), Path(sys.executable).name, "9.9.9")
        say(f"closed: {window.close()}")

    def open_sites():
        sites = window.ui_manager._show_client_sites("M")
        view = sites.current_view()
        say(f"opened {view is not None}, storage {sites.profile.persistentStoragePath()}")
        view.loadFinished.connect(
            lambda ok: QTimer.singleShot(1000, finish)
            if second or "wp-login" not in view.url().toString() else None
        )

    QTimer.singleShot(200, open_sites)
    QTimer.singleShot(40000, finish)
    code = app.exec()
    say(f"exit {code}")
    sys.exit(code)


try:
    main()
except Exception:
    say(traceback.format_exc())
    raise
