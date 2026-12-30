"""gui.parallel.in_order: reads that wait side by side, handed on in order."""

import threading

import pytest

from gui.parallel import in_order


def test_it_runs_side_by_side_and_keeps_the_order():
    together = threading.Barrier(3, timeout=10)

    def work(n):
        together.wait()  # breaks unless three run at once
        return n * 10

    assert list(in_order(work, range(6), 3)) == [0, 10, 20, 30, 40, 50]


def test_what_the_work_raises_is_raised_in_its_turn():
    def work(n):
        if n == 1:
            raise OSError("gone")
        return n

    got = []
    with pytest.raises(OSError):
        for result in in_order(work, range(3), 2):
            got.append(result)  # noqa: PERF402 - what arrived before the raise
    assert got == [0]


def test_a_stop_does_not_wait_for_a_stuck_read():
    release, stop = threading.Event(), threading.Event()

    def work(n):
        if n:
            release.wait(10)
        return n

    got = []
    for result in in_order(work, range(4), 2, stop.is_set):
        got.append(result)
        stop.set()
    release.set()
    assert got == [0]


def test_nothing_to_read():
    assert list(in_order(str, [], 4)) == []
