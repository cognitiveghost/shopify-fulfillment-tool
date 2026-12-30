"""Run slow file reads side by side.

On the share the time goes on round trips, so reads that wait together finish
together. The threads are daemons, so closing the app never waits for them.
"""

import queue
import threading


def in_order(work, items, workers: int, stop=lambda: False):
    """Yield work(item) for each item, in the items' order, run `workers` at once.

    What work raises is raised here. Ends early, without waiting, once stop() is true.
    """
    items = list(items)
    todo: queue.SimpleQueue = queue.SimpleQueue()
    done: queue.SimpleQueue = queue.SimpleQueue()
    over = threading.Event()

    def worker():
        while not (over.is_set() or stop()):
            try:
                number, item = todo.get_nowait()
            except queue.Empty:
                return
            try:
                done.put((number, work(item), None))
            except Exception as error:
                done.put((number, None, error))

    for numbered in enumerate(items):
        todo.put(numbered)
    for _number in range(min(workers, len(items))):
        threading.Thread(target=worker, daemon=True, name="in-order").start()
    ready: dict = {}
    try:
        for wanted in range(len(items)):
            while wanted not in ready:
                if stop():
                    return
                try:
                    number, result, error = done.get(timeout=0.1)
                except queue.Empty:
                    continue
                ready[number] = (result, error)
            result, error = ready.pop(wanted)
            if error is not None:
                raise error
            if stop():
                return
            yield result
    finally:
        over.set()
