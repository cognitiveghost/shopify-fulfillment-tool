"""A label carries its own order's number, never a neighbour's (overnight R5-1, R5-2)."""

import pandas as pd

from shopify_tool.barcode_processor import generate_barcodes_batch
from shopify_tool.pdf_processor import load_csv_mapping, match_reference


def _records(*order_numbers):
    df = pd.DataFrame({
        "Order_Number": list(order_numbers),
        "Shipping_Provider": "DHL",
        "Destination_Country": "",
        "Internal_Tags": "",
        "item_count": 1,
    })
    return generate_barcodes_batch(df)


def test_barcode_keeps_the_order_number_as_written():
    for number in ("#1002.1", "#10/21", "BG 1002"):
        record = _records(number)[0]
        assert record["success"]
        assert record["safe_order_number"] == number


def test_numbers_packing_tool_cannot_tell_apart_are_still_refused():
    records = _records("#1002.1", "#10021")

    assert [r["success"] for r in records] == [False, False]


def _mapping(tmp_path, *rows):
    path = tmp_path / "shipments.csv"
    header = "PostOne ID,Tracking,Reference,a,b,c,Client"
    lines = [f"{pid},{tracking},{ref},,,,{name}" for pid, tracking, ref, name in rows]
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    return load_csv_mapping(str(path))


def test_an_unknown_postone_id_is_not_matched_by_name(tmp_path):
    mapping = _mapping(tmp_path, ("R1111111111", "TRK000001", "#1001", "Maria Petrova"))

    assert match_reference("R2222222222\nMaria Petrova", mapping) is None


def test_name_still_matches_a_row_with_no_postone_id(tmp_path):
    mapping = _mapping(tmp_path, ("", "TRK000001", "#1001", "Maria Petrova"))

    assert match_reference("R2222222222\nMaria Petrova", mapping)["ref"] == "#1001"


def test_name_still_matches_a_page_with_no_postone_id(tmp_path):
    mapping = _mapping(tmp_path, ("R1111111111", "TRK000001", "#1001", "Maria Petrova"))

    assert match_reference("Maria Petrova", mapping)["ref"] == "#1001"


def test_an_id_like_run_inside_a_longer_code_does_not_block_the_name(tmp_path):
    mapping = _mapping(tmp_path, ("R1111111111", "TRK000001", "#1001", "Maria Petrova"))

    assert match_reference("XP12345678901234\nMaria Petrova", mapping)["ref"] == "#1001"


def test_phone_numbers_and_postal_codes_are_not_postone_ids(tmp_path):
    mapping = _mapping(tmp_path, ("R1111111111", "TRK000001", "#1001", "Maria Petrova"))

    for text in ("GSM P 0888123456", "R1234567890BG"):
        assert match_reference(f"{text}\nMaria Petrova", mapping)["ref"] == "#1001"


def test_a_listed_id_after_an_unknown_one_keeps_the_name_match(tmp_path):
    mapping = _mapping(tmp_path, ("P8732810087", "TRK000001", "#1001", "Maria Petrova"))

    assert match_reference("P1234567890 P8732810087\nMaria Petrova", mapping)["ref"] == "#1001"
