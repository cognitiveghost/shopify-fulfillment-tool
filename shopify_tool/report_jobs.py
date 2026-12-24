"""Generate packing lists and stock exports, off the GUI thread.

The Results screen's Generate Reports runs `generate_reports` on a Worker
(AUDIT-09-O2): the window stays usable while the files are written, and the
toasts arrive when they are done. Nothing here touches Qt; each report's
result comes back as a `ReportOutcome` that the GUI thread turns into a
toast or an error.

Every job works on a snapshot taken on the GUI thread at the click (the
frame, the tag categories, the session id), so an edit made while reports
generate never reaches a file half-way through.
"""

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from shared.atomic_write import atomic_write_json

from . import barcode_processor, core, packing_lists, report_filters, stock_export

logger = logging.getLogger(__name__)


@dataclass
class ReportOutcome:
    """What happened to one report of a batch."""

    name: str
    report_type: str
    output_file: str | None = None
    # Set by a "separate" packaging write-off, which saves a second file.
    packaging_file: str | None = None
    # An empty packing list: its old files were removed (AUDIT-04-3).
    removed_empty: bool = False
    failed: bool = False
    # The file another program holds open, when that is why it failed.
    locked_file: str | None = None
    # What a written packing list says to pack; see packing_fingerprint (AUDIT-10-4).
    fingerprint: str | None = None


def packing_list_json(df: pd.DataFrame, session_id: str) -> dict:
    """The packing list JSON for Packing Tool.

    Its orders come from core.build_packing_orders, so they carry the same
    canonical fields as analysis_data.json.
    """
    orders_data = core.build_packing_orders(df)
    return {
        "session_id": session_id,
        "created_at": datetime.now().astimezone().isoformat(),
        "total_orders": len(orders_data),
        "total_items": int(df["Quantity"].sum()) if "Quantity" in df.columns else len(df),
        "orders": orders_data,
    }


WITHDRAWN_DIR = "withdrawn"


def packing_fingerprint(df: pd.DataFrame) -> str:
    """What the Packer would pack from `df`: each fulfillable order's SKUs and quantities.

    Tags and notes are not in it, so a tag edit never makes a list out of date (AUDIT-10-4).
    """
    orders = core.build_packing_orders(report_filters.fulfillable_only(df))
    canon = sorted(
        [o["order_number"], sorted([i["sku"], i["quantity"]] for i in o["items"])] for o in orders
    )
    return hashlib.sha256(json.dumps(canon).encode("utf-8")).hexdigest()


def recorded_fingerprints(session_info) -> dict[str, str]:
    """The fingerprints session_info records for its packing lists; {} for an older session."""
    stats = (session_info or {}).get("statistics")
    found = stats.get("packing_list_fingerprints") if isinstance(stats, dict) else None
    if not isinstance(found, dict):
        return {}
    return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)}


def stock_key(path) -> str:
    """A stock export's name without its date and time stamp."""
    stem = re.sub(r"(_\d{4}-\d{2}-\d{2}(_\d{4})?)?$", "", Path(path).stem)
    return f"stock_exports/{stem.lower()}"


def recorded_stock_fingerprints(session_info) -> dict[str, str]:
    """stock_key -> the fingerprint that export was written from."""
    stats = (session_info or {}).get("statistics")
    found = stats.get("stock_export_fingerprints") if isinstance(stats, dict) else None
    if not isinstance(found, dict):
        return {}
    return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)}


def record_stock_fingerprints(session_manager, session_path, outcomes) -> None:
    """Remember what each stock export was written from, so a later change shows. Never raises."""
    written = {
        stock_key(o.output_file): o.fingerprint
        for o in outcomes
        if o.report_type == "stock_exports" and o.fingerprint and o.output_file
    }
    if not written:
        return
    try:
        info = session_manager.get_session_info(str(session_path))
        if not info:
            return
        statistics = info.get("statistics", {})
        statistics["stock_export_fingerprints"] = {**recorded_stock_fingerprints(info), **written}
        session_manager.update_session_info(str(session_path), {"statistics": statistics})
    except Exception as e:
        logger.warning(f"Failed to record stock export fingerprints: {e}")


def withdraw_lists(session_path, names) -> list[str]:
    """Move unstarted packing lists out of the Packer's reach (AUDIT-10-4, ADR 0019).

    The Packer reads only packing_lists/*.json; a list moved to packing_lists/withdrawn/ cannot
    be opened. A list whose packing/<name>/ folder exists has been started and stays. Returns
    the names whose JSON was moved. Never raises for a file held open: it logs and goes on.
    """
    session = Path(session_path)
    lists_dir = session / "packing_lists"
    withdrawn = []
    for name in names:
        if (session / "packing" / name).exists():
            continue
        moved_json = False
        for suffix in (".json", ".xlsx"):
            source = lists_dir / f"{name}{suffix}"
            if not source.exists():
                continue
            try:
                (lists_dir / WITHDRAWN_DIR).mkdir(exist_ok=True)
                os.replace(source, lists_dir / WITHDRAWN_DIR / source.name)
            except PermissionError:
                logger.warning(f"Could not withdraw {source.name}: it is open in another program")
                continue
            moved_json |= suffix == ".json"
        if not moved_json:
            continue
        try:
            barcode_processor.invalidate_label_pdfs(session_path, name)
        except PermissionError:
            logger.warning(f"A label PDF of withdrawn list {name} is open; it stays until regenerated")
        withdrawn.append(name)
    return withdrawn


def _output_file(report_type: str, report_name: str, report_config: dict, output_dir: Path) -> str:
    suffix = ".xlsx" if report_type == "packing_lists" else ".xls"
    base_filename = report_config.get("output_filename", "") or f"{report_name}{suffix}"
    # Case-insensitive (AUDIT-10-1): "MASKS.XLSX" passed through and pandas
    # refused the upper-case extension.
    path = Path(base_filename)
    if path.suffix.lower() in (".xls", ".xlsx"):
        path = path.with_suffix(suffix)
    else:
        path = Path(base_filename + suffix)
    return str(output_dir / path)


def generate_report(
    report_config: dict,
    session_path,
    analysis_df: pd.DataFrame,
    tag_categories: dict,
    session_id: str,
) -> ReportOutcome:
    """Write one report's files; `report_config["report_type"]` picks the kind.

    Never raises: a file another program holds open gives `failed` with
    `locked_file`, any other error is logged and gives `failed`.
    """
    report_type = report_config.get("report_type")
    report_name = report_config.get("name", "Unknown")
    logger.info(f"Generating {report_type}: {report_name}")

    output_file = None
    try:
        if report_type == "packing_lists":
            output_dir = Path(session_path) / "packing_lists"
        elif report_type == "stock_exports":
            output_dir = Path(session_path) / "stock_exports"
        else:
            raise ValueError(f"Unknown report type: {report_type}")
        output_dir.mkdir(parents=True, exist_ok=True)

        filters = report_config.get("filters", [])
        output_file = _output_file(report_type, report_name, report_config, output_dir)
        if report_type == "stock_exports":
            # Stamps the name, moving earlier versions to old/
            output_file = stock_export.prepare_export_path(output_file)

        outcome = ReportOutcome(report_name, report_type, output_file=output_file)

        if report_type == "packing_lists":
            # Label PDFs from before could label orders this list no longer
            # holds (AUDIT-04-12). First, so a PDF held open in a viewer
            # stops the run before the XLSX and JSON can diverge.
            try:
                barcode_processor.invalidate_label_pdfs(session_path, Path(output_file).stem)
            except PermissionError:
                # The old list must not wait for the Packer while the PDF is closed (AUDIT-10-4).
                withdraw_lists(session_path, [Path(output_file).stem])
                raise

            json_path = str(Path(output_file).with_suffix(".json"))
            try:
                # The module applies the filters itself.
                written = packing_lists.create_packing_list(
                    analysis_df=analysis_df,
                    output_file=output_file,
                    report_name=report_name,
                    filters=filters,
                    exclude_skus=report_config.get("exclude_skus"),
                    columns=report_config.get("columns"),
                )

                if not written:
                    # An empty list must not leave the last run's files behind
                    # for the packers to pick up (AUDIT-04-3)
                    Path(output_file).unlink(missing_ok=True)
                    Path(json_path).unlink(missing_ok=True)
                    outcome.removed_empty = True
                else:
                    logger.info(f"Packing list XLSX created: {output_file}")
                    outcome.fingerprint = packing_fingerprint(analysis_df)
                    filtered_df = report_filters.apply_report_filters(
                        report_filters.fulfillable_only(analysis_df), filters
                    )
                    # Same exclusion as the XLSX (AUDIT-04-4)
                    json_df = report_filters.exclude_skus(
                        filtered_df, report_config.get("exclude_skus")
                    )
                    atomic_write_json(json_path, packing_list_json(json_df, session_id))
                    logger.info(f"Packing list JSON created: {json_path}")
            except Exception:
                # The XLSX or JSON may now disagree with the old list, so the Packer must not
                # open the old one (AUDIT-10-4, AUDIT-09-O5). The failure reaches the outcome below.
                withdraw_lists(session_path, [Path(output_file).stem])
                raise

        else:
            outcome.packaging_file = stock_export.create_stock_export(
                analysis_df=analysis_df,
                output_file=output_file,
                report_name=report_name,
                filters=filters,
                writeoff_mode=report_config.get("writeoff_mode", "off"),
                tag_categories=tag_categories,
            )
            logger.info(f"Stock export created: {output_file}")
            outcome.fingerprint = packing_fingerprint(analysis_df)

        logger.info(f"Report generated: {output_file}")
        return outcome

    except PermissionError as e:
        logger.exception(f"Failed to generate report '{report_name}'")
        locked = Path(e.filename).name if e.filename else ""
        if not locked or locked.startswith("."):  # a temp file names nothing
            locked = Path(output_file).name if output_file else report_name
        return ReportOutcome(report_name, report_type, failed=True, locked_file=locked)
    except Exception:
        logger.exception(f"Failed to generate report '{report_name}'")
        return ReportOutcome(report_name, report_type, failed=True)


def generate_reports(
    batch: list[dict],
    session_path,
    analysis_df: pd.DataFrame,
    tag_categories: dict,
    session_id: str,
    session_manager=None,
) -> list[ReportOutcome]:
    """One outcome per config, in batch order; one failure never stops the others.

    When a packing list was generated and `session_manager` is given, the
    session's packing list statistics are updated once at the end.
    """
    outcomes = []
    for report_config in batch:
        try:
            outcome = generate_report(
                report_config, session_path, analysis_df, tag_categories, session_id
            )
        except Exception:
            logger.exception(f"Failed to generate {report_config.get('name')}")
            outcome = ReportOutcome(
                report_config.get("name", "Unknown"), report_config.get("report_type"), failed=True
            )
        outcomes.append(outcome)

    # Failed ones count too: every failed packing-list write withdraws the old list
    # (AUDIT-10-4, AUDIT-09-O5), and the statistics must follow.
    if session_manager is not None and any(o.report_type == "packing_lists" for o in outcomes):
        update_packing_list_statistics(session_manager, session_path, outcomes)
    if session_manager is not None:
        record_stock_fingerprints(session_manager, session_path, outcomes)
    return outcomes


def update_packing_list_statistics(session_manager, session_path, outcomes=()) -> None:
    """Record the session's packing lists in session_info's statistics.

    Rebuilt from the JSON files in packing_lists/, so a withdrawn or removed list drops out:
    names, each list's order count (AUDIT-10-3) and the fingerprint it was written from
    (AUDIT-10-4). Never raises.
    """
    try:
        packing_lists_dir = Path(session_path) / "packing_lists"
        if not packing_lists_dir.exists():
            return
        names = sorted(f.stem for f in packing_lists_dir.glob("*.json"))
        session_info = session_manager.get_session_info(str(session_path))
        if not session_info:
            return
        statistics = session_info.get("statistics", {})
        orders = {}
        for name in names:
            try:
                total = json.loads((packing_lists_dir / f"{name}.json").read_text(encoding="utf-8")).get(
                    "total_orders"
                )
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(total, int) and not isinstance(total, bool):
                orders[name] = total
        fingerprints = dict(statistics.get("packing_list_fingerprints") or {})
        for outcome in outcomes:
            if outcome.report_type == "packing_lists" and outcome.fingerprint and outcome.output_file:
                fingerprints[Path(outcome.output_file).stem] = outcome.fingerprint
        statistics["packing_lists_count"] = len(names)
        statistics["packing_lists"] = names
        statistics["packing_list_orders"] = orders
        statistics["packing_list_fingerprints"] = {n: fingerprints[n] for n in names if n in fingerprints}
        session_manager.update_session_info(str(session_path), {"statistics": statistics})
        logger.info(f"Updated session statistics: {len(names)} packing lists")
    except Exception as e:
        # Don't fail the report if statistics update fails
        logger.warning(f"Failed to update session statistics: {e}")
