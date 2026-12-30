"""The test session (PR F): an analysis on stock numbers set by hand.

Everything stays in memory. There is no session folder and `mw.session_path` is
None, so whatever needs a session is off by itself; the rest asks `mw.in_test`.
Ends with every other way of leaving a session (`_reset_session_state`).
"""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QObject

from gui import trial_state
from gui.components import ConfirmDialog, toast
from gui.components.commandbar import BarState
from gui.setup_state import setup_test_state
from gui.worker import Worker
from shared.i18n import _
from shopify_tool import stock_ledger, trial_run

logger = logging.getLogger(__name__)


class TrialSession(QObject):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self.active = False
        self._generation = 0  # a load or a run that outlives its test is dropped
        self._clear()

    def _clear(self):
        self.inputs = None
        self.rows: list = []
        self.typed: dict = {}
        self.busy = ""  # "" | "loading" | "running"
        self.error = ""
        self.changes: dict = {}
        self.ran = False
        self._files_key = None

    # --- in and out --------------------------------------------------------

    def start(self) -> None:
        mw = self.mw
        client = mw.current_client_id
        if not client or client != mw._loaded_client_id:
            return
        if mw._analysis_running:
            toast(mw, _("Wait for the analysis to finish, or cancel it on Setup."), role="info")
            return
        if not mw.confirm_leaving_unsaved():
            return
        mw._reset_session_state()
        mw.session_path = None
        self.active = True
        self._read_only(True)
        self._columns = mw.results_bridge.columns
        mw.update_session_info_label()
        mw.command_bar.set_state(BarState.NO_SESSION)
        mw.ui_manager.update_session_chips()
        mw.ui_manager.show_test(True)
        mw.main_tabs.setCurrentIndex(0)
        mw.update_ui_state()

    def confirm_close(self) -> bool:
        """True when the test may end: no number typed, or the loss is accepted."""
        if not self.typed:
            return True
        return ConfirmDialog.ask(self.mw, title=_("Close this test?"), body=_("Its numbers are not kept."), verb=_("Close test"))

    def close(self) -> None:
        """The banner's Close test."""
        if not self.active or not self.confirm_close():
            return
        self.mw._reset_session_state()
        self.mw.main_tabs.setCurrentIndex(0)
        self.mw.update_ui_state()

    def end(self) -> None:
        """Forget the test. The caller resets the window's own state."""
        self.active = False
        self._generation += 1
        self._clear()
        self._read_only(False)
        # A layout made in a test is not this client's.
        self.mw.results_bridge.set_column_settings(self._columns)
        self.mw.ui_manager.show_test(False)
        self.mw.results_bridge.set_trial({})

    def _read_only(self, on: bool) -> None:
        self.mw.session_manager.read_only = on
        self.mw.profile_manager.read_only = on

    # --- the files ---------------------------------------------------------

    def files_changed(self) -> None:
        """Called whenever Setup is redrawn: reload when a file slot changed."""
        orders, stock = self.mw.orders_slot, self.mw.stock_slot
        ready = (
            orders.is_valid
            and orders.warnings_cleared
            and (stock.path is None or stock.is_valid)
        )
        # The versions, too: a merged folder is written under the same name each time.
        include = self.mw.include_shipped
        key = (
            (self.mw.orders_file_path, self.mw.stock_file_path, orders.version, stock.version, include)
            if ready
            else None
        )
        if key == self._files_key:
            return
        # Only the shipped switch moved: the same files, so typed numbers stay.
        old = self._files_key
        typed = dict(self.typed) if key and old and key[:4] == old[:4] else {}
        self._files_key = key
        self._generation += 1
        self.inputs, self.rows, self.typed, self.changes = None, [], {}, {}
        self.typed = typed
        self.error, self.busy, self.ran = "", "", False
        if self.mw.analysis_results_df is not None:
            self.mw.analysis_results_df = None
            self.mw._update_all_views()
        self.mw.ui_manager.show_test(True)
        self.mw.results_bridge.set_trial({})
        if key is None:
            return
        self.busy = "loading"
        client, pm, sm = self.mw.current_client_id, self.mw.profile_manager, self.mw.session_manager
        self._start(lambda: trial_run.load(key[0], key[1], client, pm, sm, include), self._loaded)

    def _start(self, fn, done) -> None:
        generation = self._generation
        worker = Worker(fn)
        worker.signals.result.connect(
            lambda result: done(result) if generation == self._generation else None
        )
        worker.signals.error.connect(
            lambda error: self._failed(error) if generation == self._generation else None
        )
        self.mw._start_tracked(worker)

    def _loaded(self, inputs) -> None:
        self.inputs = inputs
        self.rows = trial_run.stock_rows(inputs)
        self.busy = ""
        self.mw.ui_manager.refresh_setup()

    def _failed(self, error) -> None:
        logger.error("Test session: %s", error[2])
        self.busy = ""
        self.error = str(error[1])
        self.mw.ui_manager.refresh_setup()
        self._push_results()

    # --- the numbers -------------------------------------------------------

    def set_stock(self, sku: str, text: str) -> None:
        if not self.active or not any(row["sku"] == sku for row in self.rows):
            return
        self.typed[sku] = text
        self._redraw()

    def enough(self) -> None:
        if self.active and self.rows:
            self.typed = trial_state.enough_for_all(self.rows, self.typed)
            self._redraw()

    def back(self) -> None:
        if self.active:
            self.typed = {}
            self._redraw()

    def _redraw(self) -> None:
        self.mw.ui_manager.refresh_setup()
        self._push_results()

    # --- the run -----------------------------------------------------------

    def can_run(self) -> bool:
        return bool(
            self.inputs is not None
            and self.rows
            and not self.busy
            and not trial_state.run_reason(self.rows, self.typed, self.inputs.source)
        )

    def run(self) -> None:
        if not self.active or not self.can_run():
            return
        inputs = self.inputs
        numbers, _bad = trial_run.read_numbers(self.rows, self.typed, inputs.source)
        self.busy, self.error = "running", ""
        self._redraw()
        self._start(
            lambda: (trial_run.run(inputs, numbers), trial_run.lots(inputs, numbers)), self._ran
        )

    def _ran(self, payload) -> None:
        result, lots = payload
        self.busy, self.ran = "", True
        # A rule can add a SKU only these numbers bring out.
        self.rows = trial_run.stock_rows(self.inputs, result.final_df)
        self.changes = (
            {}
            if self.inputs.source == trial_run.NONE
            else trial_run.changed_orders(self.inputs.baseline.final_df, result.final_df)
        )
        mw = self.mw
        mw.analysis_results_df = result.final_df
        mw.analysis_stats = result.stats
        mw.lot_table = lots
        self._push_results()  # before the orders: the page draws once, on them
        mw._update_all_views()
        mw.ui_manager.show_test(True)
        mw.update_ui_state()
        mw.show_results_when_painted()

    # --- what is drawn -----------------------------------------------------

    def setup_payload(self) -> dict:
        mw = self.mw
        source = self.inputs.source if self.inputs else trial_run.FILE
        return setup_test_state(
            client=mw.current_client_id,
            orders=mw.orders_slot,
            stock=mw.stock_slot,
            rows=self.rows,
            typed=self.typed,
            source=source,
            busy=self.busy,
            error=self.error,
            can_run=self.can_run(),
            now=datetime.now().astimezone(),
            include_shipped=mw.include_shipped,
        )

    def banner(self) -> tuple[str, str]:
        if not self.ran or self.inputs.source == trial_run.NONE:
            return "", ""
        ready = len(stock_ledger.fulfillable_orders(self.mw.analysis_results_df))
        before = len(stock_ledger.fulfillable_orders(self.inputs.baseline.final_df))
        return trial_state.banner_counts(ready, before, self.changes)

    def _push_results(self) -> None:
        if not self.ran:
            return
        source = self.inputs.source
        self.mw.results_bridge.set_trial(
            {
                "compare": source != trial_run.NONE,
                "was": {number: "blocked" if now else "ready" for number, now in self.changes.items()},
                "rows": trial_state.rows_payload(self.rows, self.typed, source),
                "canRun": self.can_run(),
                "running": self.busy == "running",
                "reason": self.error or trial_state.run_reason(self.rows, self.typed, source),
            }
        )
