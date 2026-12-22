"""Saved Results views, stored per client by ProfileManager.update_results_view."""

from shopify_tool.profile_manager import ProfileManager


def _view(name):
    return {"name": name, "status": "blocked", "courier": ["DPD"], "tag": [], "flag": []}


def _names(views):
    return [v["name"] for v in views]


def test_a_view_saved_by_another_pc_is_kept(profile_manager):
    profile_manager.create_client_profile("ACME", "Acme")
    other_pc = ProfileManager(base_path=str(profile_manager.base_path))

    profile_manager.update_results_view("ACME", "Mine", _view("Mine"))
    other_pc.update_results_view("ACME", "Theirs", _view("Theirs"))
    stored = profile_manager.update_results_view("ACME", "Third", _view("Third"))

    assert _names(stored) == ["Mine", "Theirs", "Third"]
    assert _names(other_pc.load_client_config("ACME")["ui_settings"]["results_views"]) == [
        "Mine",
        "Theirs",
        "Third",
    ]


def test_deleting_a_view_removes_only_that_name(profile_manager):
    profile_manager.create_client_profile("ACME", "Acme")
    other_pc = ProfileManager(base_path=str(profile_manager.base_path))
    profile_manager.update_results_view("ACME", "Mine", _view("Mine"))
    other_pc.update_results_view("ACME", "Theirs", _view("Theirs"))

    stored = profile_manager.update_results_view("ACME", "Mine", None)

    assert _names(stored) == ["Theirs"]
