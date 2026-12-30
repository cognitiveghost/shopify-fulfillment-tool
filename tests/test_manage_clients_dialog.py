"""Manage clients: what each control does to the stored groups and archived rows.
Confirms are patched on the dialog's module; exec() is never called."""

import pytest
from PySide6.QtCore import Qt

import gui.manage_clients_dialog as module
from gui.manage_clients_dialog import ManageClientsDialog
from shopify_tool.groups_manager import GroupsManager


@pytest.fixture
def groups(tmp_path):
    return GroupsManager(base_path=str(tmp_path))


@pytest.fixture
def told(monkeypatch):
    seen = {"toasts": [], "errors": []}
    monkeypatch.setattr(module, "toast", lambda _w, text, **k: seen["toasts"].append(text))
    monkeypatch.setattr(module, "show_error", lambda _w, head, body="": seen["errors"].append(head))
    return seen


ARCHIVED = [{"client_id": "OLD", "client_name": "Old Co", "archived_at": "2026-10-01T10:00:00+03:00"}]


def _dialog(qtbot, groups, profile_manager, archived=(), restore=lambda _cid: None):
    dialog = ManageClientsDialog(
        groups, profile_manager, None if archived is None else list(archived), restore
    )
    qtbot.addWidget(dialog)
    return dialog


def _rows(dialog):
    return [(r.name, r.color.lower(), r.members_label.full_text()) for r in dialog.group_rows]


def test_each_group_is_listed_with_its_colour_and_clients(qtbot, groups, profile_manager):
    gid = groups.create_group("Wholesale", "#FF0000")
    groups.create_group("Retail", "#00FF00")
    profile_manager.create_client_profile("AAA", "Client A")
    profile_manager.update_ui_settings("AAA", {"group_id": gid})
    dialog = _dialog(qtbot, groups, profile_manager)
    assert _rows(dialog) == [("Wholesale", "#ff0000", "Client A"), ("Retail", "#00ff00", "")]
    assert dialog.tabs.button(0).text() == "Groups 2"


def test_add_creates_the_group_with_the_dot_colour(qtbot, groups, profile_manager, told):
    dialog = _dialog(qtbot, groups, profile_manager)
    assert not dialog.add_button.isEnabled()
    dialog.new_name.setText("  Bulk  ")
    dialog.new_dot.set_color("#123456")
    dialog.add_button.click()
    assert [(g["name"], g["color"]) for g in groups.list_groups()] == [("Bulk", "#123456")]
    assert dialog.new_name.text() == ""
    assert told["toasts"] == ["Group Bulk created."]


def test_enter_adds_and_a_blank_name_adds_nothing(qtbot, groups, profile_manager, told):
    dialog = _dialog(qtbot, groups, profile_manager)
    dialog.new_name.setText("   ")
    qtbot.keyClick(dialog.new_name, Qt.Key_Return)
    assert groups.list_groups() == []
    dialog.new_name.setText("Bulk")
    qtbot.keyClick(dialog.new_name, Qt.Key_Return)
    assert [g["name"] for g in groups.list_groups()] == ["Bulk"]


def test_a_duplicate_name_is_reported_and_stays_typed(qtbot, groups, profile_manager, told):
    groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    dialog.new_name.setText("bulk")
    dialog.add_button.click()
    assert told["errors"] == ["The group wasn't created"]
    assert dialog.new_name.text() == "bulk"
    assert len(groups.list_groups()) == 1


def test_rename_in_place_saves_once(qtbot, groups, profile_manager, told):
    groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    row = dialog.group_rows[0]
    row.rename_button.click()
    row.name_edit.setText("Pallets")
    qtbot.keyClick(row.name_edit, Qt.Key_Return)
    row.name_edit.editingFinished.emit()  # the focus loss that follows
    assert [g["name"] for g in groups.list_groups()] == ["Pallets"]
    assert told["toasts"] == ["Group Pallets updated."]


def test_escape_gives_up_a_rename_and_keeps_the_window(qtbot, groups, profile_manager, told):
    groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    dialog.show()
    row = dialog.group_rows[0]
    row.rename_button.click()
    row.name_edit.setText("Pallets")
    qtbot.keyClick(row.name_edit, Qt.Key_Escape)
    assert dialog.isVisible()
    assert [g["name"] for g in groups.list_groups()] == ["Bulk"]
    assert told["toasts"] == []


def test_a_new_colour_is_saved_and_the_same_one_is_not(qtbot, groups, profile_manager, told):
    groups.create_group("Bulk", "#FF0000")
    dialog = _dialog(qtbot, groups, profile_manager)
    dialog.group_rows[0].dot.picked.emit("#ff0000")
    assert told["toasts"] == []
    dialog.group_rows[0].dot.picked.emit("#0000ff")
    assert groups.list_groups()[0]["color"] == "#0000ff"


def test_a_group_deleted_elsewhere_reloads_the_list(qtbot, groups, profile_manager, told):
    gid = groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    groups.delete_group(gid)  # another PC
    dialog.group_rows[0].dot.picked.emit("#0000ff")
    assert told["errors"] == ["The group wasn't found"]
    assert dialog.group_rows == []


def test_delete_asks_first_and_unassigns_the_clients(qtbot, groups, profile_manager, monkeypatch, told):
    gid = groups.create_group("Bulk")
    profile_manager.create_client_profile("AAA", "Client A")
    profile_manager.update_ui_settings("AAA", {"group_id": gid})
    dialog = _dialog(qtbot, groups, profile_manager)
    asked = []
    monkeypatch.setattr(module.ConfirmDialog, "ask", staticmethod(lambda *a, **k: asked.append(k) or False))
    dialog.group_rows[0].delete_button.click()
    assert len(groups.list_groups()) == 1  # declined
    assert asked[0]["title"] == "Delete the group Bulk?" and asked[0]["destructive"]

    monkeypatch.setattr(module.ConfirmDialog, "ask", staticmethod(lambda *a, **k: True))
    dialog.group_rows[0].delete_button.click()
    assert groups.list_groups() == [] and dialog.group_rows == []
    assert profile_manager.get_ui_settings("AAA")["group_id"] is None
    assert told["toasts"] == ["Group Bulk deleted."]


def test_a_group_list_that_cannot_load_is_reported(qtbot, groups, profile_manager, monkeypatch, told):
    dialog = _dialog(qtbot, groups, profile_manager)
    monkeypatch.setattr(groups, "list_groups", lambda: (_ for _ in ()).throw(OSError("share dropped")))
    dialog._load_groups()
    assert told["errors"] == ["Groups didn't load"]


def test_archived_clients_are_listed_and_restored(qtbot, groups, profile_manager):
    restored = []
    other = {"client_id": "TWO", "client_name": "Two Co", "archived_at": ""}
    dialog = _dialog(qtbot, groups, profile_manager, [*ARCHIVED, other], restored.append)
    assert dialog.tabs.button(1).text() == "Archived 2"
    assert dialog.archived_rows[0].detail_label.full_text() == "OLD · archived 01.10.2026"
    dialog.archived_rows[0].restore_button.click()
    assert restored == ["OLD"]

    dialog.remove_archived("OLD")
    assert [r.client_id for r in dialog.archived_rows] == ["TWO"]
    dialog.archived_rows[0].restore_button.click()
    assert restored == ["OLD", "TWO"]
    dialog.remove_archived("TWO")
    assert dialog.tabs.button(1).text() == "Archived 0"
    assert not dialog.empty_label.isHidden()


def test_an_empty_archive_says_so(qtbot, groups, profile_manager):
    dialog = _dialog(qtbot, groups, profile_manager)
    assert dialog.empty_label.text() == "No archived clients"


def test_the_button_pressed_while_renaming_survives_the_save(qtbot, groups, profile_manager, told):
    groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    row = dialog.group_rows[0]
    row.rename_button.click()
    row.name_edit.setText("Pallets")
    row.name_edit.editingFinished.emit()  # the press that takes the focus
    assert dialog.group_rows[0] is row  # not rebuilt under the pointer
    assert row.name == row.name_label.full_text() == "Pallets"


def test_a_later_success_takes_the_old_error_down(qtbot, groups, profile_manager, monkeypatch):
    groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager)
    monkeypatch.setattr(module, "toast", lambda *a, **k: None)
    dialog.new_name.setText("bulk")
    dialog.add_button.click()
    banner = module.ErrorBanner.for_window(dialog)
    assert not banner.isHidden()
    dialog.new_name.setText("Retail")
    dialog.add_button.click()
    assert banner.isHidden()


def test_a_restored_client_shows_in_its_group(qtbot, groups, profile_manager):
    gid = groups.create_group("Bulk")
    dialog = _dialog(qtbot, groups, profile_manager, ARCHIVED)
    profile_manager.create_client_profile("OLD", "Old Co")
    profile_manager.update_ui_settings("OLD", {"group_id": gid})
    dialog.remove_archived("OLD")
    assert _rows(dialog)[0][2] == "Old Co"
