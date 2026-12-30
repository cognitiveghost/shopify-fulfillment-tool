"""File-server connection path: resolution, persistence, and UI.

Canonical copy lives in shopify-fulfillment-tool/shared/; mirrored into
packing-tool/shared/ by packing-tool/scripts/sync_shared.py.

Effective path priority (highest first):
    1. Env var (e.g. FULFILLMENT_SERVER_PATH)
    2. Value saved via the UI below (QSettings)
    3. Caller-supplied fallback (config.ini / hardcoded production path)

A test build (packaged, but no release version stamped) skips all three: see
enable_test_build_mode.
"""
import os
import stat
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from shared.components.dialog import DialogFrame, field
from shared.i18n import _
from shared.theme import current_tokens, set_button_role

_SETTINGS_KEY = "server_path"

# Where a test build keeps its data. One folder for both apps: Packer reads the
# packing lists Fulfilment writes.
TEST_SERVER_DIR_NAME = "FulfilmentTestServer"
# Lets a tester seed a test build elsewhere. Deliberately not the live app's
# variable, which may be set machine-wide to the live server.
TEST_SERVER_ENV_VAR = "FULFILLMENT_TEST_SERVER_PATH"
_test_server_path: str | None = None


def enable_test_build_mode(version: str) -> str | None:
    """Pin a test build to a local folder. Call once, before the path is resolved.

    A test build is a packaged app with no release version stamped in (a pull
    request's windows-build artifact). From then on the saved path, the app's
    environment variable and the fallback are ignored, and nothing is saved, so
    the installed app's settings stay as they are. Releases and source runs are
    not affected. Returns the folder, or None outside a test build.
    """
    global _test_server_path
    if not getattr(sys, "frozen", False) or version != "dev":
        return None
    seeded = os.environ.get(TEST_SERVER_ENV_VAR)
    _test_server_path = seeded or str(Path.home() / TEST_SERVER_DIR_NAME)
    # The apps never make a server folder. A test build's default one is the
    # exception; one a tester named must exist, as a real server must.
    if not seeded:
        try:
            os.makedirs(_test_server_path, exist_ok=True)
        except OSError:
            pass  # the connection check reports it
    return _test_server_path


def check_server_path(path: str, timeout: int = 5) -> str:
    """What is at `path`: "ok" (a writable folder), "empty" (no path given),
    "missing" (no such folder) or "unreachable" (anything else). Creates no
    folder; a writable one gets a .connection_test file.

    Runs the filesystem check in a worker thread and bounds the wait to
    `timeout` seconds — a dead UNC path can block far longer than that at
    the OS level, and this is called synchronously from the Qt main thread
    (startup recovery loop, dialog "Test Connection" buttons), so an
    unbounded check would freeze the GUI instead of failing fast. A timed
    out check is "unreachable"; the worker thread is daemonized and left to
    finish on its own since a blocking filesystem call can't be cancelled
    from Python.

    On Windows a server that is off can also come back as "missing".
    """
    # Path("") is the working directory, which would pass.
    if not path.strip():
        return "empty"
    result = {}

    def _check():
        try:
            if not stat.S_ISDIR(os.stat(path).st_mode):
                return
            test_file = Path(path) / ".connection_test"
            test_file.touch(exist_ok=True)
            if test_file.exists():
                result["state"] = "ok"
        except FileNotFoundError:
            result["state"] = "missing"
        except Exception:
            result["state"] = "unreachable"

    thread = threading.Thread(target=_check, daemon=True)
    thread.start()
    thread.join(timeout)
    return result.get("state", "unreachable")


def test_path_reachable(path: str, timeout: int = 5) -> bool:
    """True if `path` is a writable, reachable folder. See check_server_path."""
    return check_server_path(path, timeout) == "ok"


def is_test_build() -> bool:
    """True once enable_test_build_mode pinned the path. Anything that stored an
    absolute path on the file server has to be re-rooted then."""
    return _test_server_path is not None


def get_saved_server_path(org: str) -> str | None:
    """Path saved via the UI for `org`, or None if never set."""
    value = QSettings(org, "Connection").value(_SETTINGS_KEY, None)
    return value or None


def save_server_path(org: str, path: str) -> None:
    """Persist `path` for `org` (takes effect after restart)."""
    if _test_server_path:
        return
    QSettings(org, "Connection").setValue(_SETTINGS_KEY, path)


def resolve_server_path(org: str, env_var: str, fallback: str) -> str:
    """Effective path for `org`: env var > saved UI value > fallback.
    A test build always gets its test folder."""
    if _test_server_path:
        return _test_server_path
    env_path = os.environ.get(env_var)
    if env_path:
        return env_path
    return get_saved_server_path(org) or fallback


def _add_test_build_notice(layout):
    notice = QLabel(
        _("This is a test build. It only uses the test folder below, and leaves the installed app's server path alone.")
    )
    notice.setWordWrap(True)
    layout.addWidget(notice)
    path_label = QLabel(_test_server_path)
    path_label.setWordWrap(True)
    path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(path_label)


def _build_path_fields(layout, initial_path: str):
    """Add a path row (QLineEdit + Browse…) and the test result under it to
    `layout`. Shared by ConnectionSettingsDialog and prompt_for_recovery_path
    so both stay in sync. Returns (path_edit, test); calling test() checks the
    path and shows the result. Each caller places its own test button.
    """
    path_row = QHBoxLayout()
    path_edit = QLineEdit(initial_path)
    path_row.addWidget(path_edit)

    def _browse():
        directory = QFileDialog.getExistingDirectory(
            path_edit.parentWidget(), _("Select Server Path"), path_edit.text()
        )
        if directory:
            path_edit.setText(directory)

    browse_btn = QPushButton(_("Browse…"))
    browse_btn.clicked.connect(_browse)
    path_row.addWidget(browse_btn)
    layout.addLayout(path_row)

    result_label = QLabel("")
    result_label.setWordWrap(True)
    result_label.hide()
    layout.addWidget(result_label)

    def _test():
        # Stripped, as Save and Retry store it.
        state = check_server_path(path_edit.text().strip())
        tokens = current_tokens()
        color = tokens.status_success if state == "ok" else tokens.status_danger
        if state == "ok":
            text = _("Connected")
        elif state == "empty":
            text = _("Enter a folder path first")
        elif state == "missing":
            text = _("Folder not found. Check the path and that the server is on.")
        else:
            text = _("Not reachable")
        result_label.setStyleSheet(f"color: {color}; font-weight: bold;")
        result_label.setText(text)
        result_label.show()

    return path_edit, _test


class ConnectionSettingsDialog(DialogFrame):
    """Settings dialog: view, test, and save the server path for `org`.

    Reachable from Settings (packing-tool) / the header panel
    (shopify-fulfillment-tool, no menu bar there).
    """

    def __init__(self, parent, org: str, env_var: str, fallback: str):
        super().__init__(parent, title=_("Server connection"), width=500)
        self.org = org

        if _test_server_path:
            _add_test_build_notice(self.body)
            close = self.buttons.addButton(_("Close"), QDialogButtonBox.RejectRole)
            set_button_role(close, "primary")
            self.buttons.rejected.connect(self.reject)
            return

        env_value = os.environ.get(env_var)
        if env_value:
            warning = QLabel(_("Overridden by {env_var} environment variable", env_var=env_var))
            warning.setWordWrap(True)
            warning.setEnabled(False)
            self.body.addWidget(warning)

        column = QVBoxLayout()
        self.path_edit, test = _build_path_fields(
            column, resolve_server_path(org, env_var, fallback)
        )
        self.body.addLayout(field(_("Server folder"), column))

        test_btn = QPushButton(_("Test Connection"))
        test_btn.setAutoDefault(False)
        test_btn.clicked.connect(lambda _c=False: test())
        self.foot.insertWidget(0, test_btn)

        self.buttons.addButton(QDialogButtonBox.Save)
        self.buttons.addButton(QDialogButtonBox.Cancel)
        set_button_role(self.buttons.button(QDialogButtonBox.Save), "primary")
        self.buttons.button(QDialogButtonBox.Save).setText(_("Save"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(_("Cancel"))
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)

    def _save(self):
        save_server_path(self.org, self.path_edit.text().strip())
        QMessageBox.information(
            self,
            _("Saved"),
            _("Restart the application for the new path to take effect."),
        )
        self.accept()


def prompt_for_recovery_path(parent, attempted_path: str, org: str) -> bool:
    """Startup recovery prompt shown when connecting to the server fails.

    Same path/Browse/Test fields as ConnectionSettingsDialog, plus
    Retry/Exit. Returns True if the user saved a new path and chose Retry
    (caller should retry building ProfileManager), False if Exit (caller
    exits as before).
    """
    # Over a window that isn't showing, Windows gives a dialog no taskbar button.
    dialog = QDialog(parent if parent is not None and parent.isVisible() else None)
    dialog.setWindowFlag(Qt.WindowType.Window)
    dialog.setWindowTitle(_("Cannot Connect to Server"))
    dialog.setMinimumWidth(480)

    layout = QVBoxLayout(dialog)

    error_label = QLabel(str(attempted_path))
    error_label.setWordWrap(True)
    layout.addWidget(error_label)

    path_edit = None
    if _test_server_path:
        _add_test_build_notice(layout)
    else:
        layout.addWidget(QLabel(_("Server path:")))
        path_edit, test = _build_path_fields(layout, get_saved_server_path(org) or "")
        test_btn = QPushButton(_("Test Connection"))
        test_btn.clicked.connect(lambda _c=False: test())
        layout.addWidget(test_btn, 0, Qt.AlignLeft)

    button_row = QHBoxLayout()
    button_row.addStretch()
    exit_btn = QPushButton(_("Exit"))
    retry_btn = QPushButton(_("Retry"))
    set_button_role(retry_btn, "primary")
    button_row.addWidget(exit_btn)
    button_row.addWidget(retry_btn)
    layout.addLayout(button_row)

    outcome = {"retry": False}

    def _on_retry():
        new_path = path_edit.text().strip() if path_edit else ""
        if new_path:
            save_server_path(org, new_path)
        outcome["retry"] = True
        dialog.accept()

    retry_btn.clicked.connect(_on_retry)
    exit_btn.clicked.connect(dialog.reject)

    dialog.exec()
    return outcome["retry"]


if __name__ == "__main__":
    import tempfile as _tempfile

    with _tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # test_path_reachable
        assert test_path_reachable(str(tmp_path)) is True
        not_a_dir = tmp_path / "a_file.txt"
        not_a_dir.write_text("x")
        assert test_path_reachable(str(not_a_dir)) is False

        # resolve_server_path — isolate QSettings from the real user profile.
        # QSettings(org, app) uses NativeFormat; redirect both formats since
        # setPath only affects settings objects of the format it's given.
        QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, tmp)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tmp)

        org = "SelfCheckOrg"
        env_var = "SELF_CHECK_SERVER_PATH"
        os.environ.pop(env_var, None)

        assert resolve_server_path(org, env_var, "/fallback") == "/fallback"

        save_server_path(org, "/saved/path")
        assert resolve_server_path(org, env_var, "/fallback") == "/saved/path"

        os.environ[env_var] = "/env/path"
        assert resolve_server_path(org, env_var, "/fallback") == "/env/path"
        del os.environ[env_var]

    print("server_connection self-check OK")
