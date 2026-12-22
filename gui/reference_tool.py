"""Reference labels, as the Tools page runs it (phase 5 spec section 6.2).

Not a widget. It holds the two picked files and the output folder, checks a
file when it is picked, runs the stamping on a worker with counted progress
and Cancel, and prints the result. The page draws what facts() returns, worded
by gui/tools_state.py.
"""

import logging
import threading
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QWidget

from gui import pdf_printing
from gui.components import show_error
from gui.tools_state import (
    PRINT_SCOPE,
    PickedFile,
    ReferenceFacts,
    ToolRun,
    short_path,
    speedy_run_warning,
)
from gui.worker import Worker
from shared.i18n import N_, _, _n
from shopify_tool import pdf_processor, speedy_labels
from shopify_tool.pdf_processor import (
    InvalidCSVError,
    InvalidPDFError,
    MappingError,
    ProcessingCancelled,
    reference_run_warning,
)
from shopify_tool.shipments import order_key, order_weights, upsert_shipments

logger = logging.getLogger(__name__)

KINDS = ("pdf", "csv")
REF_MODES = ("postone", "speedy")
PDF_PROBLEM = (
    N_("This PDF can't be read"),
    N_("Check that it isn't damaged, then choose it again."),
)
CSV_PROBLEM = (
    N_("This CSV has no usable rows"),
    N_(
        "Each row needs the PostOne export's columns: PostOne ID (1st), Tracking (2nd), "
        "Reference (3rd) and Name (7th)."
    ),
)
_DIALOG = {
    "pdf": (N_("Select the labels PDF"), N_("PDF Files (*.pdf)")),
    "csv": (N_("Select the mapping CSV"), N_("CSV Files (*.csv);;All Files (*.*)")),
}
_SPEEDY_DIALOG_TITLE = N_("Select the courier label PDFs")
# Seconds between two progress pushes: a 2,000-page PDF must not redraw the
# page 4,000 times.
_REPORT_EVERY = 0.1


def _process(pdf_path, csv_path, folder, report, session=None):
    """The run, on a worker thread. Making the folder is part of it: the
    share can be slow, or gone. The shipments are written to the session's
    shipments.csv; a failure there keeps the labels and is reported in the result."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    result = pdf_processor.process_reference_labels(
        pdf_path=pdf_path,
        csv_path=csv_path,
        output_dir=str(folder),
        progress_callback=report,
    )
    if session and result.get("shipments"):
        try:
            weights = order_weights(session)
            rows = [
                {
                    "order_number": ref,
                    "courier": "PostOne",
                    "tracking": tracking,
                    "parcel_count": 1,
                    "weight_kg": weights.get(order_key(ref), ""),
                }
                for ref, tracking in result["shipments"]
            ]
            upsert_shipments(session, rows)
        except Exception as e:
            logger.exception("Labels saved, but shipments.csv was not updated")
            result["shipments_error"] = str(e)
    return result


def _process_speedy(pdf_paths, folder, report, session=None):
    """The Speedy run, on a worker thread. One shipments row per (order,
    waybill), parcel_count from "N от M"; a failure there keeps the labels."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    result = speedy_labels.process_speedy_labels(pdf_paths, str(folder), report)
    if session and result["shipments"]:
        try:
            weights = order_weights(session)
            rows = [
                {
                    "order_number": ref,
                    "courier": "Speedy",
                    "tracking": waybill,
                    "parcel_count": parcel_total,
                    "weight_kg": weights.get(order_key(ref), ""),
                }
                for ref, waybill, parcel_total in result["shipments"]
            ]
            upsert_shipments(session, rows)
        except Exception as e:
            logger.exception("Labels saved, but shipments.csv was not updated")
            result["shipments_error"] = str(e)
    return result


class ReferenceTool(QObject):
    """The Reference labels tool: picks, one run at a time, and Print."""

    changed = Signal()
    shipments_written = Signal()  # Browse may now show Shipped
    toast = Signal(str, str)  # text, the folder to offer ("" for none)
    _progress = Signal(int, int, str)  # from the worker thread

    def __init__(self, host: QWidget, pool: QThreadPool | None = None):
        """host: the parent for dialogs and error banners. pool: where a
        run's Worker starts; the global pool when None."""
        super().__init__(host)
        self._host = host
        self._pool = pool
        self._paths: dict[str, str | None] = {"pdf": None, "csv": None}
        self._picks: dict[str, PickedFile | None] = {"pdf": None, "csv": None}
        # "postone" or "speedy". In memory only: each start begins in PostOne.
        self._mode = "postone"
        self._speedy_paths: list[str] = []
        self._folder: Path | None = None
        self._session: str | None = None
        self._open_pdf = True
        self._run: ToolRun | None = None
        self._result: dict | None = None
        self._output: Path | None = None
        # Counts session changes, so a run that outlives its session does not
        # leave its result on the next one.
        self._generation = 0
        self._started_in = 0
        # Held until the run finishes: a Worker kept only by a local is
        # collected before its queued result arrives (see the client-load
        # worker in gui/main_window_pyside.py).
        self._worker: Worker | None = None
        self._cancel = threading.Event()
        self._last_report = 0.0
        self._progress.connect(self._on_progress)

    # --- facts ---------------------------------------------------------------

    def facts(self) -> ReferenceFacts:
        return ReferenceFacts(
            pdf=self._picks["pdf"],
            csv=self._picks["csv"],
            folder=str(self._folder) if self._folder is not None else "",
            open_pdf=self._open_pdf,
            run=self._run,
            result=self._result,
            has_output=self._output is not None,
            mode=self._mode,
        )

    def set_session(self, session_path: str | None) -> None:
        """Another session, or none. The picks belonged to the last one's
        batch, so they go. Touches no file. The mode stays."""
        self._generation += 1
        self._paths = {"pdf": None, "csv": None}
        self._picks = {"pdf": None, "csv": None}
        self._speedy_paths = []
        self._result = None
        self._output = None
        self._session = session_path or None
        self._folder = Path(session_path) / "reference_labels" if session_path else None
        self.changed.emit()

    def set_mode(self, mode: str) -> None:
        """PostOne or Speedy. The inputs belong to a mode, so a switch clears them."""
        if mode not in REF_MODES or mode == self._mode or not self._editable():
            return
        self._mode = mode
        self._paths = {"pdf": None, "csv": None}
        self._picks = {"pdf": None, "csv": None}
        self._speedy_paths = []
        self._drop_result()
        self.changed.emit()

    # --- inputs --------------------------------------------------------------

    def _editable(self) -> bool:
        return self._folder is not None and self._run is None

    def choose(self, kind: str) -> None:
        if kind not in KINDS or not self._editable():
            return
        if self._mode == "speedy":
            if kind != "pdf":
                return
            paths, _chosen_filter = QFileDialog.getOpenFileNames(
                self._host, _(_SPEEDY_DIALOG_TITLE), "", _(_DIALOG["pdf"][1])
            )
            if paths:
                self.load_many(paths)
            return
        title, pattern = _DIALOG[kind]
        path, _chosen_filter = QFileDialog.getOpenFileName(
            self._host, _(title), "", _(pattern)
        )
        if path:
            self.load(kind, path)

    def load_many(self, paths: list[str]) -> None:
        """Speedy mode: take one or more label PDFs, in pick order. If any one
        can't be read, the whole pick is flagged."""
        if not paths or self._mode != "speedy" or not self._editable():
            return
        names = ", ".join(Path(p).name for p in paths)
        try:
            pick = PickedFile(names, sum(pdf_processor.pdf_page_count(p) for p in paths))
        except InvalidPDFError:
            logger.warning(f"Picked Speedy label file can't be used: {paths}", exc_info=True)
            pick = PickedFile(names, None, PDF_PROBLEM)
        self._speedy_paths = [str(p) for p in paths]
        self._picks["pdf"] = pick
        self._drop_result()
        self.changed.emit()

    def load(self, kind: str, path: str) -> None:
        """Take a picked file and check it now, so a bad one is flagged under
        its own field instead of after Process."""
        if kind not in KINDS or self._mode == "speedy" or not self._editable():
            return
        # ponytail: both checks read the file on the GUI thread. It was just
        # picked in a dialog, so it is normally local. Move them to a worker
        # if a pick from the share ever stalls the window.
        name = Path(path).name
        try:
            if kind == "pdf":
                count = pdf_processor.pdf_page_count(path)
            else:
                count = pdf_processor.load_csv_mapping(path)["rows"]
            pick = PickedFile(name, count)
        except (InvalidPDFError, InvalidCSVError):
            logger.warning(f"Picked {kind} file can't be used: {path}", exc_info=True)
            pick = PickedFile(name, None, PDF_PROBLEM if kind == "pdf" else CSV_PROBLEM)
        self._paths[kind] = str(path)
        self._picks[kind] = pick
        self._drop_result()
        self.changed.emit()

    def clear(self, kind: str) -> None:
        if kind not in KINDS or not self._editable():
            return
        self._paths[kind] = None
        self._picks[kind] = None
        self._speedy_paths = []
        self._drop_result()
        self.changed.emit()

    def _drop_result(self) -> None:
        # They described the inputs before.
        self._result = None
        self._output = None

    def change_folder(self) -> None:
        if not self._editable():
            return
        chosen = QFileDialog.getExistingDirectory(
            self._host, _("Select the output folder"), str(self._folder)
        )
        if chosen:
            self._folder = Path(chosen)
            logger.info(f"Reference labels output folder changed: {chosen}")
            self.changed.emit()

    def set_open_pdf(self, on: bool) -> None:
        self._open_pdf = bool(on)
        self.changed.emit()

    # --- the run -------------------------------------------------------------

    def start(self) -> None:
        if not self._editable():
            return
        picks = self._picks
        if self._mode == "speedy":
            if picks["pdf"] is None or picks["pdf"].problem is not None:
                return
            fn = _process_speedy
            args = (list(self._speedy_paths), self._folder, self._report, self._session)
        else:
            if any(picks[kind] is None or picks[kind].problem is not None for kind in KINDS):
                return
            fn = _process
            args = (
                self._paths["pdf"],
                self._paths["csv"],
                self._folder,
                self._report,
                self._session,
            )
        self._cancel.clear()
        self._last_report = 0.0
        self._started_in = self._generation
        self._run = ToolRun(pdf_processor.READING, 0, picks["pdf"].count or 0)
        worker = Worker(fn, *args)
        worker.signals.result.connect(self._on_result)
        worker.signals.error.connect(self._on_error)
        worker.signals.finished.connect(self._on_finished)
        self._worker = worker
        logger.info(f"Starting reference label processing: {self._paths['pdf']}")
        self.changed.emit()
        (self._pool or QThreadPool.globalInstance()).start(worker)

    def _report(self, done: int, total: int, label: str) -> None:
        """The processor's progress callback. Runs on the worker thread, so
        it only raises or emits."""
        if self._cancel.is_set():
            raise ProcessingCancelled
        now = time.monotonic()
        if done < total and now - self._last_report < _REPORT_EVERY:
            return
        self._last_report = now
        self._progress.emit(done, total, label)

    def _on_progress(self, done: int, total: int, label: str) -> None:
        if self._run is None:
            return  # a report that arrived after the run finished
        self._run = ToolRun(label, done, total, self._run.cancelling)
        self.changed.emit()

    def cancel(self) -> None:
        """Stop at the next page. Nothing has been written, so nothing is left."""
        run = self._run
        if run is None or run.cancelling or run.label == pdf_processor.SAVING:
            return
        self._cancel.set()
        self._run = replace(run, cancelling=True)
        self.changed.emit()

    def _on_result(self, result: dict) -> None:
        output = Path(result["output_file"])
        if self._started_in == self._generation:
            self._result = result
            self._output = output
        if result.get("shipments"):
            self.shipments_written.emit()
        speedy = result.get("mode") == "speedy"
        if speedy:
            logger.info(f"Speedy label processing complete: {result['stamped']} stamped")
            warning = speedy_run_warning(result)
        else:
            logger.info(
                f"PDF processing complete: {result['matched']} matched, "
                f"{result['unmatched']} unmatched"
            )
            warning = reference_run_warning(result)
        if self._open_pdf:
            self._open(output)
        folder = str(output.parent)
        # Duplicate or missing REFs stay on screen, in the footer, not in a toast.
        if result.get("shipments_error"):
            self.toast.emit(
                _("Labels saved, but shipments.csv was not updated. Details are in Logs."),
                folder,
            )
        elif warning is None:
            pages = result["pages_processed"]
            self.toast.emit(
                _n(
                    "{labels} label saved to {folder}",
                    "{labels} labels saved to {folder}",
                    pages,
                    labels=f"{pages:,}",
                    folder=short_path(folder),
                ),
                folder,
            )

    def _on_error(self, error_info) -> None:
        _exctype, value, _traceback_str = error_info
        if isinstance(value, ProcessingCancelled):
            logger.info("Reference label processing cancelled")
            self.toast.emit(_("Processing cancelled"), "")
            return
        logger.error("PDF processing failed", exc_info=value)
        if isinstance(value, InvalidPDFError):
            what_to_do = _(
                "The PDF couldn't be read. Check that it isn't damaged, "
                "then process it again."
            )
        elif isinstance(value, InvalidCSVError):
            what_to_do = _(
                "The CSV isn't in the expected format. Expected columns: "
                "PostOne ID (1st), Tracking (2nd), Reference (3rd), Name (7th)."
            )
        elif isinstance(value, MappingError):
            what_to_do = _(
                "Some pages didn't match a row in the CSV. Check the CSV "
                "mapping file, then process it again."
            )
        elif isinstance(value, OSError):
            what_to_do = _("Can't reach this session's folder. Check the server connection.")
        else:
            what_to_do = _("Details are in Logs.")
        show_error(self._host, _("The PDF wasn't processed"), what_to_do)

    def _on_finished(self) -> None:
        self._run = None
        self._worker = None
        self.changed.emit()

    # --- output --------------------------------------------------------------

    def _open(self, path: Path) -> None:
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            logger.info(f"Opened PDF: {path}")
        else:
            logger.warning(f"Failed to open PDF: {path}")
            show_error(
                self._host,
                _("The PDF didn't open"),
                _("Open it manually: {path}", path=path),
            )

    def print_output(self) -> None:
        if self._output is None or self._run is not None:
            return
        pdf_printing.print_pdf(
            self._host,
            self._output,
            pdf_printing.load_print_settings(PRINT_SCOPE["reference"]),
        )
