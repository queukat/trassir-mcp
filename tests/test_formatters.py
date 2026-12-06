"""Tests for TRASSIR formatters, bitmask decoders, and timestamp normalization."""

from __future__ import annotations

from trassir_mcp.formatters import (
    decode_archive_state,
    decode_channel_rights,
    decode_hex_second_bitmap,
    decode_lpr_flags,
    filter_objects,
    format_seconds_of_day,
    format_us_timestamp,
    parse_timestamp_to_export_str,
    parse_timestamp_to_trassir,
    parse_timestamp_to_us,
)


def test_decode_channel_rights_783() -> None:
    rights = decode_channel_rights("783")
    assert rights == [
        "view_live",
        "view_archive",
        "minor_params_and_record",
        "major_params",
        "export_and_screenshot",
        "ptz",
    ]


def test_decode_lpr_flags() -> None:
    decoded = decode_lpr_flags("1073741825")  # 1 + 1073741824 (LPR_UP + LPR_SECOND_LANE)
    assert "LPR_UP" in decoded["labels"]
    assert "LPR_SECOND_LANE" in decoded["labels"]
    assert decoded["lane"] == 2


def test_timestamp_conversions() -> None:
    assert parse_timestamp_to_trassir(None) == "0"
    assert parse_timestamp_to_trassir("now") == "0"
    assert parse_timestamp_to_trassir("2026-12-06T15:30:00") == "2026-12-06T15:30:00"
    assert parse_timestamp_to_trassir("20261206T153000") == "20261206T153000"
    assert parse_timestamp_to_trassir("1700000000") == "1700000000"
    assert parse_timestamp_to_us(1700000000) == 1700000000000000
    assert parse_timestamp_to_export_str("2026-12-06T15:30:00") == "2026-12-06 15:30:00"
    assert format_seconds_of_day("43090") == "11:58:10"
    assert format_us_timestamp("1393398252126919").startswith("2014-02-26")
    assert decode_archive_state("2") == "playing"


def test_decode_hex_second_bitmap() -> None:
    # 0x0F = 0000 1111 -> seconds 4..7 active
    # 0x80 = 1000 0000 -> second 8 active -> contiguous 4..8 (5s)
    res = decode_hex_second_bitmap("0F8")
    assert res["total_active_seconds"] == 5
    assert res["interval_count"] == 1
    assert res["intervals"][0]["start"] == "00:00:04"
    assert res["intervals"][0]["end"] == "00:00:08"
    assert res["intervals"][0]["duration_sec"] == 5


def test_filter_objects() -> None:
    objs = [
        {"name": "Gate Cam", "guid": "Ch1", "class": "Channel", "parent": "Dev1"},
        {"name": "Yard Cam", "guid": "Ch2", "class": "Channel", "parent": "Dev2"},
        {"name": "LocalServer", "guid": "Srv1", "class": "Server", "parent": "Srv1"},
    ]
    out = filter_objects(objs, search="gate", class_filter="Channel")
    assert out["total_objects"] == 3
    assert out["matched_count"] == 1
    assert out["objects"][0]["guid"] == "Ch1"
    assert out["class_counts"] == {"Channel": 2, "Server": 1}
