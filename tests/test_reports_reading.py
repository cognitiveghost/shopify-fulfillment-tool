"""Reports reads several sessions at once, and hands them on as they come."""

import threading

import pytest

from gui import reports_page
from shopify_tool.session_reports import Details


class _Signal:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _Reads:
    def __init__(self):
        self.read = _Signal()
        self.read_done = _Signal()

    def got(self) -> dict:
        return {path: found for _run, batch in self.read.calls for path, found in batch.items()}


@pytest.fixture
def server(tmp_path):
    (tmp_path / "Clients").mkdir()
    return tmp_path


def _run(server, wanted, known=None, stop=None):
    reads = _Reads()
    reports_page.read_sessions(server, wanted, known or {}, reads, 1, stop or threading.Event())
    return reads


def test_sessions_are_read_side_by_side(server, monkeypatch):
    together = threading.Barrier(reports_page.WORKERS, timeout=10)

    def read_details(path):
        together.wait()  # breaks the run unless WORKERS reads are open at once
        return Details()

    monkeypatch.setattr(reports_page.session_reports, "read_details", read_details)
    wanted = [str(server / str(n)) for n in range(reports_page.WORKERS * 3)]
    reads = _run(server, wanted)
    assert sorted(reads.got()) == sorted(wanted)
    assert reads.read_done.calls == [(1, False)]


def test_an_unchanged_session_is_not_read_again_but_a_failed_one_is(server, monkeypatch):
    wanted = [str(server / "a"), str(server / "b")]
    known = {wanted[0]: ((), Details()), wanted[1]: ((), Details(failed=True))}
    opened = []
    monkeypatch.setattr(reports_page.session_reports, "read_details", lambda p: opened.append(p) or Details())
    reads = _run(server, wanted, known)
    assert opened == [wanted[1]]
    assert reads.got() == {wanted[0]: ((), Details()), wanted[1]: ((), Details())}


def test_a_stopped_read_says_nothing(server):
    stop = threading.Event()
    stop.set()
    reads = _run(server, [str(server / "a")], stop=stop)
    assert reads.read.calls == [] and reads.read_done.calls == []


def test_a_server_that_drops_keeps_nothing(tmp_path):
    reads = _run(tmp_path, [str(tmp_path / "a")])  # no Clients folder: not reachable
    assert reads.read.calls == [] and reads.read_done.calls == [(1, True)]


def test_a_read_that_breaks_ends_the_run_as_lost(server, monkeypatch):
    def stamp(path):
        raise RuntimeError("boom")

    monkeypatch.setattr(reports_page.session_reports, "stamp", stamp)
    reads = _run(server, [str(server / "a"), str(server / "b")])
    assert reads.read_done.calls == [(1, True)]


def test_picking_something_that_needs_the_same_files_keeps_the_running_read(qapp, monkeypatch):
    started = []
    monkeypatch.setattr(reports_page.ReportsPage, "_run", lambda self, name, *a: started.append(name))
    monkeypatch.setattr(reports_page, "mount_reports_page", lambda view: _Bridge())
    page = reports_page.ReportsPage.__new__(reports_page.ReportsPage)
    page._reset("server")
    page.profile_manager = type("P", (), {"base_path": "server"})()
    page._reads = None
    page.query = reports_page.Query()
    page._connected = True
    page._push = lambda: None
    wanted = [type("S", (), {"path": "a"})()]
    monkeypatch.setattr(reports_page, "needed", lambda *a: wanted)

    page._read()
    page.pick("status", "packed")
    assert started == ["reports-read"]

    wanted.append(type("S", (), {"path": "b"})())
    page.pick("tab", "clients")
    assert started == ["reports-read", "reports-read"]


class _Bridge:
    pass


def test_a_stuck_share_does_not_pile_up_readers(server, monkeypatch):
    monkeypatch.setattr(reports_page, "MAX_WORKERS", 0)  # as if that many are stuck already
    names = []
    monkeypatch.setattr(
        reports_page.session_reports, "read_details",
        lambda p: names.append(threading.current_thread().ident) or Details(),
    )
    reads = _run(server, [str(server / str(n)) for n in range(5)])
    assert len(reads.got()) == 5 and len(set(names)) == 1
