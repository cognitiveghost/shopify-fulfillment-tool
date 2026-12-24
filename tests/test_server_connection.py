"""Where the app finds its file server, and the dialogs that change it
(shared/server_connection.py; Audit 10, part A). QSettings is redirected to tmp_path."""

import os
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton

import shared.server_connection as sc

ORG = "AuditTestOrg"
ENV = "AUDIT_TEST_SERVER_PATH"


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """QSettings under tmp_path for both formats. setPath is process-global, so
    restore it to the conftest XDG redirect, not the real ~/.config."""
    xdg_default = os.environ["XDG_CONFIG_HOME"]
    for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
        QSettings.setPath(fmt, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.delenv(ENV, raising=False)
    yield
    for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
        QSettings.setPath(fmt, QSettings.UserScope, xdg_default)


def test_a_reachable_directory_passes_and_a_file_does_not(tmp_path):
    assert sc.test_path_reachable(str(tmp_path)) is True
    a_file = tmp_path / "a_file.txt"
    a_file.write_text("x", encoding="utf-8")
    assert sc.test_path_reachable(str(a_file)) is False


@pytest.mark.parametrize("path", ["", "   "])
def test_an_empty_path_is_reported_and_writes_nothing(tmp_path, monkeypatch, path):
    # Path("") is the working directory, which passed the check.
    monkeypatch.chdir(tmp_path)
    before = set(tmp_path.iterdir())
    assert sc.check_server_path(path) == "empty"
    assert sc.test_path_reachable(path) is False
    assert set(tmp_path.iterdir()) == before


def test_a_missing_folder_is_reported_and_not_created(tmp_path):
    mistyped = tmp_path / "Fulfilmnet" / "data"
    assert sc.check_server_path(str(mistyped)) == "missing"
    assert sc.test_path_reachable(str(mistyped)) is False
    assert not mistyped.parent.exists()


def test_a_check_that_hangs_is_reported_unreachable_in_time(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "touch", lambda *a, **k: time.sleep(2))
    started = time.monotonic()
    assert sc.test_path_reachable(str(tmp_path), timeout=0.2) is False
    assert time.monotonic() - started < 1.5


def test_the_effective_path_is_env_then_saved_then_fallback(monkeypatch):
    assert sc.get_saved_server_path(ORG) is None
    assert sc.resolve_server_path(ORG, ENV, "/fallback") == "/fallback"
    sc.save_server_path(ORG, "/saved")
    assert sc.get_saved_server_path(ORG) == "/saved"
    assert sc.resolve_server_path(ORG, ENV, "/fallback") == "/saved"
    monkeypatch.setenv(ENV, "/env")
    assert sc.resolve_server_path(ORG, ENV, "/fallback") == "/env"


def _click(dialog, text):
    (button,) = [b for b in dialog.findChildren(QPushButton) if b.text() == text]
    button.click()


def test_the_settings_dialog_shows_the_effective_path_and_saves_an_edit(qtbot, tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(sc.QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[1])))
    sc.save_server_path(ORG, "/saved")
    dialog = sc.ConnectionSettingsDialog(None, ORG, ENV, "/fallback")
    qtbot.addWidget(dialog)
    assert dialog.path_edit.text() == "/saved"

    dialog.path_edit.setText(f"  {tmp_path}  ")
    dialog._save()
    assert sc.get_saved_server_path(ORG) == str(tmp_path)
    assert told == ["Saved"]
    assert dialog.result() == QDialog.Accepted


def test_the_settings_dialog_says_when_an_environment_variable_overrides(qtbot, monkeypatch):
    monkeypatch.setenv(ENV, "/env")
    dialog = sc.ConnectionSettingsDialog(None, ORG, ENV, "/fallback")
    qtbot.addWidget(dialog)
    assert dialog.path_edit.text() == "/env"
    from PySide6.QtWidgets import QLabel

    assert any(f"Overridden by {ENV}" in label.text() for label in dialog.findChildren(QLabel))


def test_test_connection_reports_the_result(qtbot, tmp_path):
    dialog = sc.ConnectionSettingsDialog(None, ORG, ENV, str(tmp_path))
    qtbot.addWidget(dialog)
    from PySide6.QtWidgets import QLabel

    _click(dialog, "Test Connection")
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert "✅ Connected" in labels
    dialog.path_edit.setText(str(tmp_path / "a_file"))
    (tmp_path / "a_file").write_text("x", encoding="utf-8")
    _click(dialog, "Test Connection")
    assert "❌ Not reachable" in [label.text() for label in dialog.findChildren(QLabel)]
    dialog.path_edit.setText("  ")
    _click(dialog, "Test Connection")
    assert "❌ Enter a folder path first" in [label.text() for label in dialog.findChildren(QLabel)]
    dialog.path_edit.setText(str(tmp_path / "typo"))
    _click(dialog, "Test Connection")
    assert "❌ Folder not found. Check the path and that the server is on." in [
        label.text() for label in dialog.findChildren(QLabel)
    ]
    assert not (tmp_path / "typo").exists()
    dialog.path_edit.setText(f"  {tmp_path}  ")
    _click(dialog, "Test Connection")
    assert "✅ Connected" in [label.text() for label in dialog.findChildren(QLabel)]


def test_browse_puts_the_chosen_folder_in_the_field(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(sc.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: "/picked"))
    dialog = sc.ConnectionSettingsDialog(None, ORG, ENV, str(tmp_path))
    qtbot.addWidget(dialog)
    _click(dialog, "Browse…")
    assert dialog.path_edit.text() == "/picked"
    monkeypatch.setattr(sc.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
    _click(dialog, "Browse…")
    assert dialog.path_edit.text() == "/picked"  # cancelling keeps it


def _press(text, new_path=None):
    """A stand-in for QDialog.exec that types a path and presses `text`."""

    def fake_exec(self):
        if new_path is not None:
            from PySide6.QtWidgets import QLineEdit

            self.findChildren(QLineEdit)[0].setText(new_path)
        _click(self, text)
        return 0

    return fake_exec


def test_recovery_retry_saves_the_new_path_and_says_retry(qapp, monkeypatch):
    monkeypatch.setattr(QDialog, "exec", _press("Retry", " /new/server "))
    assert sc.prompt_for_recovery_path(None, "/dead/share", ORG) is True
    assert sc.get_saved_server_path(ORG) == "/new/server"


def test_recovery_retry_with_an_empty_field_keeps_the_saved_path(qapp, monkeypatch):
    sc.save_server_path(ORG, "/kept")
    monkeypatch.setattr(QDialog, "exec", _press("Retry", ""))
    assert sc.prompt_for_recovery_path(None, "/dead/share", ORG) is True
    assert sc.get_saved_server_path(ORG) == "/kept"


def test_recovery_exit_says_no_and_saves_nothing(qapp, monkeypatch):
    monkeypatch.setattr(QDialog, "exec", _press("Exit", "/typed/but/abandoned"))
    assert sc.prompt_for_recovery_path(None, "/dead/share", ORG) is False
    assert sc.get_saved_server_path(ORG) is None


# A test build: packaged, and no release version stamped in.


@pytest.fixture
def test_build(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sc, "_test_server_path", None)
    monkeypatch.delenv(sc.TEST_SERVER_ENV_VAR, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return str(tmp_path / "home" / sc.TEST_SERVER_DIR_NAME)


def test_a_test_build_ignores_the_saved_path_the_env_var_and_the_fallback(test_build, monkeypatch):
    sc.save_server_path(ORG, "/live")
    monkeypatch.setenv(ENV, "/also-live")
    assert sc.is_test_build() is False
    assert sc.enable_test_build_mode("dev") == test_build
    assert sc.is_test_build() is True
    assert sc.resolve_server_path(ORG, ENV, "/live-fallback") == test_build


def test_a_test_build_leaves_the_saved_path_alone(test_build):
    sc.save_server_path(ORG, "/live")
    sc.enable_test_build_mode("dev")
    sc.save_server_path(ORG, "/typed")
    assert sc.get_saved_server_path(ORG) == "/live"


def test_a_test_build_can_be_seeded_from_its_own_variable(test_build, monkeypatch, tmp_path):
    monkeypatch.setenv(sc.TEST_SERVER_ENV_VAR, str(tmp_path / "seeded"))
    assert sc.enable_test_build_mode("dev") == str(tmp_path / "seeded")
    assert not (tmp_path / "seeded").exists()  # a mistyped one shows Cannot Connect


def test_a_test_build_makes_its_own_folder(test_build):
    sc.enable_test_build_mode("dev")
    assert Path(test_build).is_dir()


@pytest.mark.parametrize(("frozen", "version"), [(True, "2.3.0"), (False, "dev")])
def test_a_release_and_a_source_run_are_not_test_builds(test_build, monkeypatch, frozen, version):
    monkeypatch.setattr(sys, "frozen", frozen)
    sc.save_server_path(ORG, "/saved")
    assert sc.enable_test_build_mode(version) is None
    assert sc.resolve_server_path(ORG, ENV, "/fallback") == "/saved"


def test_the_settings_dialog_of_a_test_build_offers_no_path_to_edit(qtbot, test_build):
    sc.enable_test_build_mode("dev")
    dialog = sc.ConnectionSettingsDialog(None, ORG, ENV, "/fallback")
    qtbot.addWidget(dialog)
    assert dialog.findChildren(QLineEdit) == []
    assert [b.text() for b in dialog.findChildren(QPushButton)] == ["Close"]
    assert test_build in [label.text() for label in dialog.findChildren(QLabel)]


def test_recovery_in_a_test_build_offers_retry_without_a_path_field(test_build, monkeypatch):
    sc.enable_test_build_mode("dev")
    sc_fields = []
    monkeypatch.setattr(sc, "_build_path_fields", lambda *a: sc_fields.append(a))
    monkeypatch.setattr(QDialog, "exec", _press("Retry"))
    assert sc.prompt_for_recovery_path(None, "boom", ORG) is True
    assert sc_fields == []
