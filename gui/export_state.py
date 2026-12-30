"""The Results page's export panel: what it shows, and the job it starts.

No Qt. `panel_payload` words the panel from the client's report configs and the
current frame; what the files hold is still report_jobs', packing_lists' and
stock_export's business. Counts and coverage run the same two filter functions
the writers do, so the panel can't promise what a file won't hold.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from gui.tools_state import barcode_run_warning
from shared.i18n import N_, _, _n
from shopify_tool import report_jobs, stock_export
from shopify_tool.barcode_processor import (
    barcode_pdf_path,
    barcodes_dir,
    generate_list_labels,
    packing_list_orders,
)
from shopify_tool.csv_utils import order_text
from shopify_tool.report_filters import (
    apply_report_filters,
    exclude_skus,
    fulfillable_only,
    normalize_operator,
)

logger = logging.getLogger(__name__)

LISTS = "packing_lists"
STOCK = "stock_exports"
WRITEOFF_MODES = ("off", "merged", "separate")

_FIELDS = {
    "Shipping_Provider": N_("Courier"),
    "Internal_Tags": N_("Tags"),
    "Destination_Country": N_("Country"),
    "Shipping_Method": N_("Shipping method"),
    "Order_Type": N_("Order type"),
    "Order_Number": N_("Order"),
    "Quantity": N_("Quantity"),
    "SKU": N_("SKU"),
}

_OPERATORS = {
    "equals": N_("{field} is {value}"),
    "does not equal": N_("{field} is not {value}"),
    "contains": N_("{field} contains {value}"),
    "does not contain": N_("{field} doesn't contain {value}"),
    "in list": N_("{field} is one of {value}"),
    "not in list": N_("{field} is none of {value}"),
    "is greater than": N_("{field} is more than {value}"),
    "is less than": N_("{field} is less than {value}"),
    "is greater than or equal": N_("{field} is at least {value}"),
    "is less than or equal": N_("{field} is at most {value}"),
    "starts with": N_("{field} starts with {value}"),
    "ends with": N_("{field} ends with {value}"),
    "is empty": N_("{field} is empty"),
    "is not empty": N_("{field} is not empty"),
    "between": N_("{field} is between {value}"),
    "not between": N_("{field} is not between {value}"),
    "date before": N_("{field} is before {value}"),
    "date after": N_("{field} is after {value}"),
    "date equals": N_("{field} is on {value}"),
    "matches regex": N_("{field} matches {value}"),
    "does not match regex": N_("{field} doesn't match {value}"),
}


@dataclass
class ExportPanel:
    """One opening of the panel. Gone when it is closed."""

    client_id: str
    session_path: str
    lists: list
    stock: list
    writeoff: str = "off"
    labels: bool = False
    ticked: set = field(default_factory=set)  # (kind, index)
    results: list = field(default_factory=list)  # [{"name", "ok", "text"}]
    # What the session already holds, from files_made(), and the fingerprints
    # its lists and stock exports were written from.
    made: dict = field(default_factory=dict)  # (kind, index) -> key into recorded
    withdrawn: set = field(default_factory=set)  # (kind, index)
    recorded: dict = field(default_factory=dict)  # list stem or stock_key -> fingerprint

    def __post_init__(self):
        if self.writeoff not in WRITEOFF_MODES:
            self.writeoff = "off"
        # A file that is there starts unticked: one careless click must not
        # rewrite a list the Packer may have open.
        self.ticked = (
            {(LISTS, i) for i in range(len(self.lists))}
            | {(STOCK, i) for i in range(len(self.stock))}
        ) - set(self.made)

    def batch(self) -> list:
        """The ticked reports as report_jobs takes them, lists first."""
        out = []
        for kind, configs in ((LISTS, self.lists), (STOCK, self.stock)):
            for index, config in enumerate(configs):
                if (kind, index) not in self.ticked:
                    continue
                entry = {**config, "report_type": kind}
                if kind == STOCK:
                    entry["writeoff_mode"] = self.writeoff
                out.append(entry)
        return out


def files_made(session_path, lists: list, stock: list) -> tuple[dict, set]:
    """(made, withdrawn): which configured reports already have a file in the
    session, and which lists were taken back from the Packer as out of date."""
    made, withdrawn = {}, set()
    for kind, configs in ((LISTS, lists), (STOCK, stock)):
        folder = Path(session_path) / kind
        for index, config in enumerate(configs):
            try:
                path = Path(report_jobs._output_file(kind, config.get("name", "Unknown"), config, folder))
                if kind == STOCK:
                    if stock_export.earlier_versions(path):
                        made[(kind, index)] = report_jobs.stock_key(path)
                elif path.exists() or path.with_suffix(".json").exists():
                    made[(kind, index)] = path.stem
                elif (folder / report_jobs.WITHDRAWN_DIR / f"{path.stem}.json").exists():
                    withdrawn.add((kind, index))
            except Exception:
                logger.exception("Could not look for the files of %s", config.get("name"))
    return made, withdrawn


def _mark(panel: ExportPanel, key, fingerprint: str) -> dict:
    """What a row says about the file already there."""
    if key in panel.made:
        recorded = panel.recorded.get(panel.made[key])
        stale = bool(recorded) and recorded != fingerprint
        return {"mark": _("Out of date") if stale else _("Already made"), "stale": stale}
    if key in panel.withdrawn:
        return {"mark": _("Out of date, withdrawn"), "stale": True}
    return {"mark": "", "stale": False}


def filter_words(filters) -> str:
    """A report's filters as a sentence: "Courier is DHL". The status every
    report already has is not said."""
    parts = []
    for item in filters or []:
        name, value = str(item.get("field") or "?"), item.get("value", "")
        operator = normalize_operator(item.get("operator"))
        if name == "Order_Fulfillment_Status" and operator == "equals" and value == "Fulfillable":
            continue
        shown = ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)
        label = _(_FIELDS[name]) if name in _FIELDS else name.replace("_", " ")
        template = _OPERATORS.get(operator)
        parts.append(
            _(template, field=label, value=shown) if template else f"{label} {operator} {shown}"
        )
    return " · ".join(parts) or _("All Ready orders")


def _keys(frame) -> set:
    if frame is None or frame.empty or "Order_Number" not in frame.columns:
        return set()
    return set(frame["Order_Number"].dropna().astype(str))


def _coverage(ready_frame, filtered: list) -> dict | None:
    """Ready orders against the ticked lists. `filtered` holds, per ticked list,
    (rows its filters take, rows it writes); excluded SKUs are not missing."""
    ready = _keys(ready_frame)
    if not ready or not filtered:
        return None
    listed: dict = {}
    taken: set = set()
    for taken_rows, written in filtered:
        taken.update(taken_rows.index)
        for key in _keys(written):
            listed[key] = listed.get(key, 0) + 1
    off = sorted(ready - set(listed))
    left_over = ready_frame[~ready_frame.index.isin(taken)]
    partly = len(_keys(left_over) & set(listed))
    twice = sum(1 for count in listed.values() if count > 1)
    notes = []
    if partly:
        notes.append(_n("{count} order is only partly on a list", "{count} orders are only partly on a list",
                        partly, count=partly))
    if twice:
        notes.append(_n("{count} order is on two or more lists", "{count} orders are on two or more lists",
                        twice, count=twice))
    if off:
        head = _n("{count} Ready order is on no ticked list", "{count} Ready orders are on no ticked list",
                  len(off), count=len(off))
    else:
        head = _n("The {count} Ready order is on a list", "All {count} Ready orders are on a list",
                  len(ready), count=len(ready))
    return {"text": head, "complete": not off, "show": off, "notes": notes}


def _fulfilled_warning(ready) -> str:
    """Ready orders with items Shopify already calls fulfilled: said, never held back."""
    if ready is None or "Already_Shipped" not in ready.columns:
        return ""
    count = len(_keys(ready[ready["Already_Shipped"].eq(True)]))
    if not count:
        return ""
    return _("Ready orders with items already fulfilled in Shopify: {count}. "
             "Check they were not sent.", count=count)


def panel_payload(panel: ExportPanel, df, busy: bool) -> dict:
    """Everything the page draws."""
    ready = fulfillable_only(df)
    fingerprint = report_jobs.packing_fingerprint(df) if panel.recorded else ""
    sections, filtered = {}, []
    for kind, configs in ((LISTS, panel.lists), (STOCK, panel.stock)):
        rows = []
        for index, config in enumerate(configs):
            ticked = (kind, index) in panel.ticked
            # One config the filters choke on must not cost the panel the others.
            try:
                taken = apply_report_filters(ready, config.get("filters", []))
                written = exclude_skus(taken, config.get("exclude_skus")) if kind == LISTS else taken
                count = len(_keys(written))
                orders = _n("{count} order", "{count} orders", count, count=count)
                words = filter_words(config.get("filters"))
            except Exception:
                logger.exception("Could not count the report %s", config.get("name"))
                orders, words = "", _("Count unavailable")
            else:
                if ticked and kind == LISTS:
                    filtered.append((taken, written))
            rows.append(
                {
                    "index": index,
                    "name": str(config.get("name") or _("Unnamed Report")),
                    "words": words,
                    "orders": orders,
                    "ticked": ticked,
                    **_mark(panel, (kind, index), fingerprint),
                }
            )
        sections[kind] = rows
    files = len(panel.batch())
    return {
        "lists": sections[LISTS],
        "stock": sections[STOCK],
        "coverage": _coverage(ready, filtered),
        "warning": _fulfilled_warning(ready),
        "writeoff": panel.writeoff,
        "labels": panel.labels,
        "button": _("Exporting…") if busy
        else _n("Export {count} file", "Export {count} files", files, count=files),
        "enabled": bool(files) and not busy,
        "results": panel.results,
    }


def export_with_labels(batch, session_path, analysis_df, tag_categories, session_id, session_manager):
    """Worker job: the reports, then the barcode labels of each list written.

    A list that failed gets no labels, and labels that fail leave their list as
    written. Returns (outcomes, {list name: label outcome or {"error": file}}).
    """
    outcomes = report_jobs.generate_reports(
        batch, session_path, analysis_df, tag_categories, session_id, session_manager
    )
    labels = {}  # by the list's file: two reports may share a name
    base = fulfillable_only(analysis_df)
    for outcome in outcomes:
        if outcome.report_type != LISTS or outcome.failed or outcome.removed_empty:
            continue
        stem = Path(outcome.output_file).stem
        try:
            listed = packing_list_orders(Path(outcome.output_file))
            rows = base[base["Order_Number"].map(order_text).isin(listed)].copy()
            labels[outcome.output_file] = generate_list_labels(rows, barcodes_dir(session_path, stem), stem)
        except Exception as error:
            logger.exception("Barcode labels for %s failed", outcome.name)
            # The renderer wraps what went wrong; a held file is its cause.
            cause = error if isinstance(error, PermissionError) else error.__cause__
            held = ""
            if isinstance(cause, PermissionError):
                # A failed rename names its temp source first; the target is filename2.
                held = Path(
                    cause.filename2 or cause.filename or barcode_pdf_path(barcodes_dir(session_path, stem), stem)
                ).name
            labels[outcome.output_file] = {"error": held}
    return outcomes, labels


def result_rows(outcomes, labels: dict) -> list:
    """What became of each file, for the panel."""
    rows = []
    for outcome in outcomes:
        if outcome.failed:
            text = (
                _("Couldn't write {file}. Close it if it is open, check you can reach the folder, "
                  "then export again.",
                  file=outcome.locked_file)
                if outcome.locked_file
                else _("Not written. Details are in Logs.")
            )
        elif outcome.removed_empty:
            text = _("No orders matched; its old files were removed.")
        else:
            text = Path(outcome.output_file).name if outcome.output_file else ""
            if outcome.packaging_file:
                text += f" + {Path(outcome.packaging_file).name}"
        rows.append({"name": outcome.name, "ok": not outcome.failed, "text": text})

        made = labels.get(outcome.output_file) if outcome.report_type == LISTS else None
        if made is None:
            continue
        if "error" in made:
            text = (
                _("Couldn't write {file}. Close it if it is open, check you can reach the folder, "
                  "then export again.",
                  file=made["error"])
                if made["error"]
                else _("Not written. Details are in Logs.")
            )
            ok = False
        else:
            warning = barcode_run_warning(made)
            count = made.get("labels", 0)
            text = warning or _n("{count} label", "{count} labels", count, count=count)
            ok = warning is None
        rows.append({"name": _("{name}: barcode labels", name=outcome.name), "ok": ok, "text": text})
    return rows
