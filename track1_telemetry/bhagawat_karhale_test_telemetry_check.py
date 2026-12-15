"""Runnable edge-case checks for bhagawat_karhale_telemetry_check.py (Part 3.4)."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bhagawat_karhale_telemetry_check import analyze_telemetry, main  # noqa: E402


HERE = Path(__file__).resolve().parent


def test_synthetic_csv_multi_edge_cases() -> None:
    """Check 1: Custom CSV covering boundary exclusion, out-of-order earliest copy,
    negative clock drift latency, fix=0 exclusion, J1939 0xFE00 (254.00) error
    exclusion, and stationary (<5.0 km/h) exclusion.
    """
    csv_path = HERE / "bhagawat_karhale_synthetic_edge_cases.csv"
    res = analyze_telemetry(
        csv_path,
        window_start_iso="2026-02-17T09:00:00Z",
        window_end_iso="2026-02-17T09:01:00Z",
    )

    summary = res["summary"].set_index("device_id")

    # AX-0417 in [09:00:00, 09:01:00): 4 expected slots (:00, :15, :30, :45).
    # T001 (08:59:45) and T009 (09:01:00) must be excluded; T003 is duplicate of T004.
    assert summary.loc["AX-0417", "expected_slots"] == 4
    assert summary.loc["AX-0417", "rows_in_window"] == 5
    assert summary.loc["AX-0417", "unique_delivered"] == 4
    assert summary.loc["AX-0417", "duplicate_rows"] == 1
    assert summary.loc["AX-0417", "late_slots"] == 0
    assert summary.loc["AX-0417", "on_time_pct"] == 100.0

    # Slot 09:00:00 arrived out-of-order in CSV (T003 @ 09:00:35 before T004 @ 09:00:02);
    # earliest-received copy T004 must win -> ON_TIME with latency 2s, T003 marked duplicate.
    ax_slot0 = res["slot_evidence"][
        (res["slot_evidence"]["device_id"] == "AX-0417")
        & (res["slot_evidence"]["slot_utc"] == "2026-02-17T09:00:00Z")
    ].iloc[0]
    assert ax_slot0["primary_msg_id"] == "T004"
    assert ax_slot0["duplicate_msg_ids"] == "T003"
    assert ax_slot0["status"] == "ON_TIME"
    assert ax_slot0["latency_s"] == 2

    # BL-0022: 2 expected slots (09:00:00, 09:00:30); T002 has -2s clock drift (ON_TIME),
    # 09:00:30 is MISSING, T008 (09:01:00) is excluded by exclusive end boundary.
    assert summary.loc["BL-0022", "expected_slots"] == 2
    assert summary.loc["BL-0022", "unique_delivered"] == 1
    assert summary.loc["BL-0022", "missing_slots"] == 1
    assert summary.loc["BL-0022", "completeness_pct"] == 50.0
    bl_slot0 = res["slot_evidence"][
        (res["slot_evidence"]["device_id"] == "BL-0022")
        & (res["slot_evidence"]["slot_utc"] == "2026-02-17T09:00:00Z")
    ].iloc[0]
    assert bl_slot0["latency_s"] == -2
    assert bl_slot0["status"] == "ON_TIME"

    # Speed ratio: only T004 (42.00 / 40.0 = 1.05) is valid and moving.
    # T003 is duplicate, T005 has fix=0, T006 has J1939 0xFE00 (254.00), T007 is <5.0 km/h.
    sr = res["speed_ratio_summary"]
    assert sr["n_used"] == 1
    assert sr["median"] == 1.05
    assert sr["minimum"] == 1.05
    assert sr["maximum"] == 1.05

    ev = res["speed_ratio_evidence"].set_index("msg_id")
    assert ev.loc["T003", "exclusion_reason"] == "duplicate_of_T004"
    assert ev.loc["T005", "exclusion_reason"] == "invalid_gnss_fix_or_quality"
    assert ev.loc["T006", "exclusion_reason"] == "invalid_can_speed_j1939_out_of_range"
    assert ev.loc["T007", "exclusion_reason"] == "stationary_gnss_below_5_kmh"


def test_latency_boundary_utc_rollover_and_empty_valid_ratios(tmp_path: Path) -> None:
    """Check 2: Exact 30s vs 31s on-time boundary, BL-0022 UTC+02:00 midnight rollover
    across calendar dates, and graceful handling when 0 valid moving speed pairs exist.
    """
    csv_file = tmp_path / "boundary_rollover.csv"
    csv_file.write_text(
        "\n".join(
            [
                "msg_id,received_utc,device_id,msg_type,event_time,seq,buffered,fix,sats,hdop,gnss_speed,can_speed_kmh,rssi_dbm,uptime_s",
                # BL-0022 local 2026-02-17 01:59:30 (UTC+02:00) -> 2026-02-16 23:59:30 UTC (before window)
                "B001,2026-02-16T23:59:31Z,BL-0022,POS,2026-02-17 01:59:30,,,A,9,1.0,10.0,,-90,10",
                # BL-0022 local 2026-02-17 02:00:00 (UTC+02:00) -> 2026-02-17 00:00:00 UTC (exactly 30s latency -> ON_TIME)
                "B002,2026-02-17T00:00:30Z,BL-0022,POS,2026-02-17 02:00:00,,,A,9,1.0,10.0,,-90,40",
                # BL-0022 local 2026-02-17 02:00:30 (UTC+02:00) -> 2026-02-17 00:00:30 UTC (31s latency -> LATE)
                "B003,2026-02-17T00:01:01Z,BL-0022,POS,2026-02-17 02:00:30,,,A,9,1.0,10.0,,-90,70",
                # AX-0417 epoch ms for 2026-02-17 00:00:00 UTC = 1771286400000, CAN = 256.00 (all invalid)
                "A001,2026-02-17T00:00:30Z,AX-0417,POS,1771286400000,1,0,1,11,0.9,50.0,256.00,,",
                # AX-0417 off-schedule timestamp 00:00:07 UTC (1771286407000) -> must be excluded from 3.3
                "A003,2026-02-17T00:00:08Z,AX-0417,POS,1771286407000,9,0,1,11,0.9,60.0,63.00,,",
                # AX-0417 epoch ms for 2026-02-17 00:00:15 UTC = 1771286415000, latency 31s -> LATE, missing sats/hdop
                "A002,2026-02-17T00:00:46Z,AX-0417,POS,1771286415000,2,0,1,,,50.0,52.50,,",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    res = analyze_telemetry(
        csv_file,
        window_start_iso="2026-02-17T00:00:00Z",
        window_end_iso="2026-02-17T00:01:00Z",
    )

    slots = res["slot_evidence"].set_index(["device_id", "slot_utc"])
    assert slots.loc[("BL-0022", "2026-02-17T00:00:00Z"), "status"] == "ON_TIME"
    assert slots.loc[("BL-0022", "2026-02-17T00:00:30Z"), "status"] == "LATE"
    assert slots.loc[("AX-0417", "2026-02-17T00:00:00Z"), "status"] == "ON_TIME"
    assert slots.loc[("AX-0417", "2026-02-17T00:00:15Z"), "status"] == "LATE"

    # B001 rolled back cleanly to 2026-02-16T23:59:30Z and was excluded as BEFORE_START.
    unused = res["unused_pos"].set_index("msg_id")
    assert unused.loc["B001", "event_utc"] == "2026-02-16T23:59:30Z"
    assert unused.loc["B001", "reason"] == "OUT_OF_WINDOW_BEFORE_START"
    assert unused.loc["A003", "reason"] == "OFF_SCHEDULE"

    # Off-schedule row (A003) and missing sats/hdop row (A002) must be excluded -> n_used=0 cleanly.
    sr_ev = res["speed_ratio_evidence"].set_index("msg_id")
    assert sr_ev.loc["A003", "exclusion_reason"] == "off_schedule_not_on_slot"
    assert sr_ev.loc["A002", "exclusion_reason"] == "invalid_gnss_fix_or_quality"
    assert res["speed_ratio_summary"] == {
        "n_used": 0,
        "median": None,
        "minimum": None,
        "maximum": None,
    }


def test_rounded_can_boundary(tmp_path):
    import csv
    path = tmp_path / "boundary.csv"
    with (HERE / "bhagawat_karhale_synthetic_edge_cases.csv").open() as f:
        rows = list(csv.DictReader(f))
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        for i, speed in enumerate(("250.99", "251.00", "251.01")):
            writer.writerow(dict(rows[3], msg_id=str(i), event_time=1771318800000 + 15000*i,
                                 gnss_speed="5.0", can_speed_kmh=speed))
    result = analyze_telemetry(path)
    assert result["speed_ratio_summary"]["n_used"] == 1
    assert result["speed_ratio_evidence"].iloc[1]["exclusion_reason"] == "ambiguous_can_speed_after_rounding"


def test_off_schedule_milliseconds(tmp_path):
    from datetime import datetime

    path = tmp_path / "fractional.csv"
    header, row, *_ = (HERE / "bhagawat_karhale_synthetic_edge_cases.csv").read_text().splitlines()
    fields = row.split(",")
    fields[4] = "1771318800001"
    path.write_text(header + "\n" + ",".join(fields) + "\n")
    result = analyze_telemetry(path)
    unused = result["unused_pos"].iloc[0]
    assert unused["reason"] == "OFF_SCHEDULE"
    assert datetime.fromisoformat(unused["event_utc"]).microsecond == 1000
    assert result["summary"]["unique_delivered"].sum() == 0


def test_partial_window_keeps_clock_alignment():
    result = analyze_telemetry(HERE / "bhagawat_karhale_synthetic_edge_cases.csv",
                               "2026-02-17T09:00:01Z", "2026-02-17T09:01:00Z")
    summary = result["summary"].set_index("device_id")
    assert summary.loc["AX-0417", "unique_delivered"] == 3
    assert summary.loc["BL-0022", "expected_slots"] == 1


def test_duplicate_record_id(tmp_path):
    header, row, *_ = (HERE / "bhagawat_karhale_synthetic_edge_cases.csv").read_text().splitlines()
    path = tmp_path / "bad.csv"
    path.write_text(chr(10).join([header, row, row]))
    with pytest.raises(ValueError, match="unique msg_id"):
        analyze_telemetry(path)


@pytest.mark.parametrize("with_header", [True, False])
def test_empty_input_keeps_ratio_headers(tmp_path, capsys, with_header):
    header = (HERE / "bhagawat_karhale_synthetic_edge_cases.csv").read_text().splitlines()[0]
    path = tmp_path / "empty.csv"
    path.write_text(header + "\n" if with_header else "")
    result = analyze_telemetry(path)
    assert result["summary"]["missing_slots"].tolist() == [20, 10]
    assert result["speed_ratio_evidence"].empty
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "n_used=0" in output
    assert output.splitlines()[-1].split() == [
        "msg_id", "slot_utc", "gnss_speed", "can_speed_kmh", "ratio", "included", "exclusion_reason"
    ]
