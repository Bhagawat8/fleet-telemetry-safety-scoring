"""Telemetry commissioning verification CLI for bench_messages-format CSVs.

Reads a raw telemetry CSV unedited and computes:
  3.1 Delivery summary per device
  3.2 Slot evidence table + unused POS records log
  3.3 AX-0417 moving speed ratio summary + per-record evidence table

Usage:
    python bhagawat_karhale_telemetry_check.py <path_to_csv>
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import sys
from typing import Any

import pandas as pd


UTC = timezone.utc
UTC_PLUS_2 = timezone(timedelta(hours=2))

DEFAULT_WINDOW_START = "2026-02-17T09:00:00Z"
DEFAULT_WINDOW_END = "2026-02-17T09:05:00Z"

ON_TIME_LATENCY_MAX_S = 30.0
MIN_MOVING_GNSS_KMH = 5.0
# SAE J1939-71 2-byte valid physical maximum: 0xFAFF = 64255 -> 64255 / 256 km/h.
# Values above this (0xFB00..0xFFFF) encode reserved, error (0xFExx), or N/A (0xFFxx).
J1939_SPN84_MAX_VALID_KMH = 64255 / 256.0
MIN_VALID_GNSS_SATS = 4
MAX_VALID_GNSS_HDOP = 10.0


@dataclass(frozen=True)
class DeviceSpec:
    """Device protocol specification derived from manufacturer integration manuals."""

    device_id: str
    pos_cadence_s: int
    event_time_kind: str  # "epoch_ms_utc" or "local_utc_plus_2"
    gnss_speed_unit: str  # "kmh" or "ms"
    valid_fix_values: frozenset[str]
    has_can: bool


DEVICE_SPECS: dict[str, DeviceSpec] = {
    "AX-0417": DeviceSpec(
        device_id="AX-0417",
        pos_cadence_s=15,
        event_time_kind="epoch_ms_utc",
        gnss_speed_unit="kmh",
        valid_fix_values=frozenset({"1"}),
        has_can=True,
    ),
    "BL-0022": DeviceSpec(
        device_id="BL-0022",
        pos_cadence_s=30,
        event_time_kind="local_utc_plus_2",
        gnss_speed_unit="ms",
        valid_fix_values=frozenset({"A"}),
        has_can=False,
    ),
}


def parse_utc_iso(value: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp string into a timezone-aware UTC datetime."""
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_event_time_utc(raw_value: Any, spec: DeviceSpec) -> datetime:
    """Convert a device-native event_time value to a UTC datetime."""
    text = str(raw_value).strip()
    if spec.event_time_kind == "epoch_ms_utc":
        try:
            epoch_ms = int(text)
        except ValueError:
            epoch_ms = int(float(text))
        return datetime.fromtimestamp(epoch_ms / 1000.0, tz=UTC)
    if spec.event_time_kind == "local_utc_plus_2":
        naive = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        return naive.replace(tzinfo=UTC_PLUS_2).astimezone(UTC)
    raise ValueError(f"Unsupported event_time_kind: {spec.event_time_kind}")


def format_utc(dt: datetime) -> str:
    """Format a UTC datetime consistently as ISO-8601 with Z suffix."""
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def generate_expected_slots(
    window_start: datetime,
    window_end: datetime,
    cadence_s: int,
) -> list[datetime]:
    """Generate expected slot timestamps in [window_start, window_end) at fixed cadence."""
    slots: list[datetime] = []
    # Slots stay aligned to the device clock for partial custom windows.
    current = window_start.replace(second=0, microsecond=0)
    step = timedelta(seconds=cadence_s)
    while current < window_start:
        current += step
    while current < window_end:
        slots.append(current)
        current += step
    return slots


def _is_finite_number(val: Any) -> bool:
    """Return True if val is a non-null finite float/int."""
    if val is None or pd.isna(val):
        return False
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def load_and_normalize(csv_path: Path) -> pd.DataFrame:
    """Load CSV unedited and enrich with parsed UTC timestamps and arrival order."""
    text_fields = {"msg_id": str, "device_id": str, "msg_type": str, "event_time": str, "fix": str}
    try:
        df = pd.read_csv(csv_path, dtype=text_fields)
    except pd.errors.EmptyDataError:
        # A completely silent run still has an expected schedule for each device.
        df = pd.DataFrame(columns=list(text_fields) + ["received_utc"]).astype(text_fields)
    if df["msg_id"].isna().any() or df["msg_id"].duplicated().any():
        raise ValueError("Every record needs a unique msg_id")
    df["arrival_order"] = range(len(df))

    event_utcs: list[datetime] = []
    received_utcs: list[datetime] = []
    gnss_kmhs: list[float | None] = []

    for _, row in df.iterrows():
        dev_id = str(row["device_id"]).strip()
        if dev_id not in DEVICE_SPECS:
            raise ValueError(f"Unknown device_id encountered: {dev_id}")
        spec = DEVICE_SPECS[dev_id]

        evt_utc = parse_event_time_utc(row["event_time"], spec)
        rec_utc = parse_utc_iso(row["received_utc"])
        event_utcs.append(evt_utc)
        received_utcs.append(rec_utc)

        raw_speed = row.get("gnss_speed")
        if _is_finite_number(raw_speed):
            spd = float(raw_speed)
            gnss_kmhs.append(spd * 3.6 if spec.gnss_speed_unit == "ms" else spd)
        else:
            gnss_kmhs.append(None)

    df["event_utc"] = event_utcs
    df["received_dt"] = received_utcs
    df["gnss_speed_kmh"] = gnss_kmhs
    return df


def analyze_telemetry(
    csv_path: Path,
    window_start_iso: str = DEFAULT_WINDOW_START,
    window_end_iso: str = DEFAULT_WINDOW_END,
) -> dict[str, Any]:
    """Run Sections 3.1, 3.2, and 3.3 analysis on the given CSV file."""
    window_start = parse_utc_iso(window_start_iso)
    window_end = parse_utc_iso(window_end_iso)
    if window_end <= window_start:
        raise ValueError("window_end must be strictly after window_start")

    df = load_and_normalize(csv_path)
    pos_df = df[df["msg_type"].str.strip() == "POS"].copy()
    pos_df["in_window"] = pos_df["event_utc"].apply(lambda t: window_start <= t < window_end).astype(bool)

    summary_rows, slot_rows, unused_pos_rows, primary = delivery_tables(pos_df, window_start, window_end)
    speed_ratio_summary, ratio_evidence_rows = speed_ratios(pos_df, primary)
    unused_pos_rows.sort(key=lambda r: (r["received_utc"], r["msg_id"]))

    return {
        "summary": pd.DataFrame(summary_rows),
        "slot_evidence": pd.DataFrame(
            slot_rows,
            columns=["device_id", "slot_utc", "status", "primary_msg_id", "duplicate_msg_ids", "latency_s"],
        ),
        "unused_pos": pd.DataFrame(
            unused_pos_rows,
            columns=["msg_id", "device_id", "event_utc", "received_utc", "reason"],
        ),
        "speed_ratio_summary": speed_ratio_summary,
        "speed_ratio_evidence": pd.DataFrame(
            ratio_evidence_rows,
            columns=["msg_id", "slot_utc", "gnss_speed", "can_speed_kmh", "ratio", "included", "exclusion_reason"],
        ),
    }


def group_slots(dev_id, dev_out_win, dev_in_win, window_start, expected_set, unused_pos_rows):
    """Separate unusable records and sort the copies of each scheduled event."""
    for _, row in dev_out_win.iterrows():
        reason = (
            "OUT_OF_WINDOW_BEFORE_START"
            if row["event_utc"] < window_start
            else "OUT_OF_WINDOW_AT_OR_AFTER_END"
        )
        unused_pos_rows.append(
            {
                "msg_id": row["msg_id"],
                "device_id": dev_id,
                "event_utc": format_utc(row["event_utc"]),
                "received_utc": format_utc(row["received_dt"]),
                "reason": reason,
            }
        )

    grouped: dict[datetime, pd.DataFrame] = {}
    for evt_utc, grp in dev_in_win.groupby("event_utc", sort=True):
        if evt_utc not in expected_set:
            for _, row in grp.sort_values(["received_dt", "arrival_order"]).iterrows():
                unused_pos_rows.append(
                    {
                        "msg_id": row["msg_id"],
                        "device_id": dev_id,
                        "event_utc": format_utc(row["event_utc"]),
                        "received_utc": format_utc(row["received_dt"]),
                        "reason": "OFF_SCHEDULE",
                    }
                )
        else:
            grouped[evt_utc] = grp.sort_values(["received_dt", "arrival_order"])

    return grouped


def delivery_tables(pos_df, window_start, window_end):
    """Build slot and exclusion evidence alongside counts for both devices."""
    summary_rows: list[dict[str, Any]] = []
    slot_rows: list[dict[str, Any]] = []
    unused_pos_rows: list[dict[str, Any]] = []
    primary_by_device_slot: dict[tuple[str, datetime], str] = {}

    for dev_id, spec in DEVICE_SPECS.items():
        expected_slots = generate_expected_slots(window_start, window_end, spec.pos_cadence_s)
        expected_set = set(expected_slots)

        dev_pos = pos_df[pos_df["device_id"].str.strip() == dev_id]
        dev_in_win = dev_pos[dev_pos["in_window"]]
        dev_out_win = dev_pos[~dev_pos["in_window"]]

        grouped = group_slots(dev_id, dev_out_win, dev_in_win, window_start, expected_set, unused_pos_rows)

        unique_delivered = 0
        duplicate_rows = 0
        missing_slots = 0
        late_slots = 0

        for slot_dt in expected_slots:
            if slot_dt not in grouped:
                missing_slots += 1
                slot_rows.append(
                    {
                        "device_id": dev_id,
                        "slot_utc": format_utc(slot_dt),
                        "status": "MISSING",
                        "primary_msg_id": "",
                        "duplicate_msg_ids": "",
                        "latency_s": "",
                    }
                )
                continue

            grp = grouped[slot_dt]
            primary = grp.iloc[0]
            dups = grp.iloc[1:]
            primary_id = str(primary["msg_id"])
            primary_by_device_slot[(dev_id, slot_dt)] = primary_id

            latency_s = (primary["received_dt"] - slot_dt).total_seconds()
            is_late = latency_s > ON_TIME_LATENCY_MAX_S
            status = "LATE" if is_late else "ON_TIME"

            unique_delivered += 1
            if is_late:
                late_slots += 1
            duplicate_rows += len(dups)

            dup_ids = [str(d["msg_id"]) for _, d in dups.iterrows()]
            for _, d in dups.iterrows():
                unused_pos_rows.append(
                    {
                        "msg_id": str(d["msg_id"]),
                        "device_id": dev_id,
                        "event_utc": format_utc(d["event_utc"]),
                        "received_utc": format_utc(d["received_dt"]),
                        "reason": f"DUPLICATE_OF_{primary_id}",
                    }
                )

            slot_rows.append(
                {
                    "device_id": dev_id,
                    "slot_utc": format_utc(slot_dt),
                    "status": status,
                    "primary_msg_id": primary_id,
                    "duplicate_msg_ids": ",".join(dup_ids),
                    "latency_s": int(latency_s) if latency_s.is_integer() else round(latency_s, 3),
                }
            )

        n_expected = len(expected_slots)
        on_time_slots = unique_delivered - late_slots
        summary_rows.append(
            {
                "device_id": dev_id,
                "expected_slots": n_expected,
                "rows_in_window": len(dev_in_win),
                "unique_delivered": unique_delivered,
                "duplicate_rows": duplicate_rows,
                "missing_slots": missing_slots,
                "late_slots": late_slots,
                "completeness_pct": round(100.0 * unique_delivered / n_expected, 2) if n_expected else 0.0,
                "on_time_pct": round(100.0 * on_time_slots / n_expected, 2) if n_expected else 0.0,
            }
        )

    return summary_rows, slot_rows, unused_pos_rows, primary_by_device_slot


def speed_ratios(pos_df, primary_by_device_slot):
    """Keep one reason per excluded speed pair and retain full precision for statistics."""
    # Section 3.3: AX-0417 moving speed ratio
    ax_spec = DEVICE_SPECS["AX-0417"]
    ax_in_win = pos_df[
        (pos_df["device_id"].str.strip() == "AX-0417") & pos_df["in_window"]
    ].sort_values(["event_utc", "received_dt", "arrival_order"])

    ratio_evidence_rows: list[dict[str, Any]] = []
    included_ratios: list[float] = []

    for _, row in ax_in_win.iterrows():
        msg_id = str(row["msg_id"])
        slot_dt = row["event_utc"]
        slot_str = format_utc(slot_dt)
        raw_gnss = row.get("gnss_speed")
        raw_can = row.get("can_speed_kmh")

        primary_id = primary_by_device_slot.get(("AX-0417", slot_dt))
        fix_str = "" if pd.isna(row.get("fix")) else str(row.get("fix")).strip()
        sats_val = row.get("sats")
        hdop_val = row.get("hdop")

        gnss_valid = (
            fix_str in ax_spec.valid_fix_values
            and _is_finite_number(raw_gnss)
            and float(raw_gnss) >= 0.0
            and _is_finite_number(sats_val)
            and float(sats_val) >= MIN_VALID_GNSS_SATS
            and _is_finite_number(hdop_val)
            and 0.0 < float(hdop_val) <= MAX_VALID_GNSS_HDOP
        )
        can_valid = (
            _is_finite_number(raw_can)
            and 0.0 <= float(raw_can) <= J1939_SPN84_MAX_VALID_KMH
        )

        if primary_id is None:
            included = "no"
            reason = "off_schedule_not_on_slot"
            ratio_str = ""
        elif msg_id != primary_id:
            included = "no"
            reason = f"duplicate_of_{primary_id}"
            ratio_str = ""
        elif not gnss_valid:
            included = "no"
            reason = "invalid_gnss_fix_or_quality"
            ratio_str = ""
        elif _is_finite_number(raw_can) and float(raw_can) == 251.0:
            included = "no"
            reason = "ambiguous_can_speed_after_rounding"
            ratio_str = ""
        elif not can_valid:
            included = "no"
            reason = "invalid_can_speed_j1939_out_of_range"
            ratio_str = ""
        elif float(raw_gnss) < MIN_MOVING_GNSS_KMH:
            included = "no"
            reason = "stationary_gnss_below_5_kmh"
            ratio_str = ""
        else:
            ratio_val = float(raw_can) / float(raw_gnss)
            included_ratios.append(ratio_val)
            included = "yes"
            reason = ""
            ratio_str = f"{ratio_val:.6f}"

        ratio_evidence_rows.append(
            {
                "msg_id": msg_id,
                "slot_utc": slot_str,
                "gnss_speed": f"{float(raw_gnss):.1f}" if _is_finite_number(raw_gnss) else "",
                "can_speed_kmh": f"{float(raw_can):.2f}" if _is_finite_number(raw_can) else "",
                "ratio": ratio_str,
                "included": included,
                "exclusion_reason": reason,
            }
        )

    ratio_series = pd.Series(included_ratios, dtype="float64")
    speed_ratio_summary = {
        "n_used": len(included_ratios),
        "median": round(float(ratio_series.median()), 6) if len(included_ratios) else None,
        "minimum": round(float(ratio_series.min()), 6) if len(included_ratios) else None,
        "maximum": round(float(ratio_series.max()), 6) if len(included_ratios) else None,
    }

    return speed_ratio_summary, ratio_evidence_rows


def print_report(results: dict[str, Any]) -> None:
    """Print unedited plain-text tables for Sections 3.1, 3.2, and 3.3."""
    print("=== 3.1 DELIVERY SUMMARY ===")
    print(results["summary"].to_string(index=False))
    print()

    print("=== 3.2 SLOT EVIDENCE TABLE ===")
    print(results["slot_evidence"].to_string(index=False))
    print()

    print("=== 3.2 POS RECORDS NOT USED ===")
    if results["unused_pos"].empty:
        print("(none)")
    else:
        print(results["unused_pos"].to_string(index=False))
    print()

    print("=== 3.3 AX-0417 SPEED RATIO SUMMARY ===")
    s = results["speed_ratio_summary"]
    print(
        f"n_used={s['n_used']} | "
        f"median={s['median'] if s['median'] is not None else 'N/A'} | "
        f"minimum={s['minimum'] if s['minimum'] is not None else 'N/A'} | "
        f"maximum={s['maximum'] if s['maximum'] is not None else 'N/A'}"
    )
    print()

    print("=== 3.3 AX-0417 SPEED RATIO EVIDENCE TABLE ===")
    evidence = results["speed_ratio_evidence"]
    print(" ".join(evidence.columns) if evidence.empty else evidence.to_string(index=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Telemetry commissioning check (Parts 3.1-3.3).")
    parser.add_argument("csv_path", type=Path, help="Path to telemetry CSV file (read unedited).")
    parser.add_argument("--window-start", default=DEFAULT_WINDOW_START, help="Inclusive UTC start (ISO-8601).")
    parser.add_argument("--window-end", default=DEFAULT_WINDOW_END, help="Exclusive UTC end (ISO-8601).")
    args = parser.parse_args(argv)

    if not args.csv_path.is_file():
        print(f"Error: CSV file not found: {args.csv_path}", file=sys.stderr)
        return 1

    results = analyze_telemetry(
        csv_path=args.csv_path,
        window_start_iso=args.window_start,
        window_end_iso=args.window_end,
    )
    print_report(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
