"""SafeSKOR V0 deterministic vehicle safety scoring engine and demo CLI.

Implements:
  - Raw vendor alert -> canonical_event normalization & unknown-event quarantine
  - Plate-number or vehicle_id matching & flexible media/timestamp extraction
  - Idempotent event deduplication with validity-update precedence
  - Same-event burst/cooldown clustering (prevents vendor burst spam double-counting)
  - Exposure proxy hierarchy (CAN odometer -> GNSS km -> active hours -> active days)
    preserving valid 0.0 km parked readings without falling back to guessed mileage
  - Deterministic V0 pillar aggregation & explainable SafeSKOR [0, 100]
  - Orthogonal separation of behavioral SafeSKOR, data_confidence, score_maturity,
    DPDP consent gate (consent_active), and insurer_ready eligibility

Usage:
    python safeskor_engine.py [payload_json_path] [--json]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sys
from textwrap import fill
from typing import Any


UTC = timezone.utc
SCORE_VERSION = "safeskor-v0.5.1"
MAPPING_VERSION = "canon-map-v0.4.0"
FEATURE_VERSION = "feat-v0.5.1"

PILLAR_WEIGHTS: dict[str, float] = {
    "SPEEDING_COMPLIANCE": 0.25,
    "HARSH_VEHICLE_DYNAMICS": 0.25,
    "DRIVER_ATTENTION_STATE": 0.25,
    "ADAS_COLLISION_PROXIMITY": 0.25,
}

# Pillar rate saturation factors chosen for sensitivity testing, pending validation.
PILLAR_ALPHA: dict[str, float] = {
    "SPEEDING_COMPLIANCE": 1.25,
    "HARSH_VEHICLE_DYNAMICS": 1.25,
    "DRIVER_ATTENTION_STATE": 1.45,
    "ADAS_COLLISION_PROXIMITY": 1.55,
}

# Canonical event mapping: raw vendor alert_type -> (canonical_type, pillar, base_weight, default_severity)
CANONICAL_ALERT_MAP: dict[str, tuple[str, str, float, str]] = {
    "OVERSPEED": ("SPEED_OVERSPEED", "SPEEDING_COMPLIANCE", 1.0, "MEDIUM"),
    "EXCESSIVE_SPEEDING": ("SPEED_EXCESSIVE", "SPEEDING_COMPLIANCE", 2.2, "HIGH"),
    "SPEEDING_SCHOOL_ZONE": ("SPEED_ZONE_VIOLATION", "SPEEDING_COMPLIANCE", 2.5, "HIGH"),
    "HARSH_BRAKE": ("DYNAMICS_HARSH_BRAKE", "HARSH_VEHICLE_DYNAMICS", 1.5, "MEDIUM"),
    "HARSH_ACCEL": ("DYNAMICS_HARSH_ACCEL", "HARSH_VEHICLE_DYNAMICS", 1.1, "LOW"),
    "HARSH_CORNER": ("DYNAMICS_HARSH_CORNER", "HARSH_VEHICLE_DYNAMICS", 1.4, "MEDIUM"),
    "FATIGUE": ("ATTENTION_FATIGUE", "DRIVER_ATTENTION_STATE", 2.4, "HIGH"),
    "DROWSINESS": ("ATTENTION_FATIGUE", "DRIVER_ATTENTION_STATE", 2.4, "HIGH"),
    "MICROSLEEP": ("ATTENTION_MICROSLEEP", "DRIVER_ATTENTION_STATE", 4.0, "CRITICAL"),
    "DISTRACTION": ("ATTENTION_DISTRACTION", "DRIVER_ATTENTION_STATE", 1.8, "MEDIUM"),
    "PHONE_USE": ("ATTENTION_PHONE_USE", "DRIVER_ATTENTION_STATE", 2.2, "HIGH"),
    "NO_SEATBELT": ("ATTENTION_SEATBELT", "DRIVER_ATTENTION_STATE", 1.6, "MEDIUM"),
    "FCW": ("ADAS_FORWARD_COLLISION_WARN", "ADAS_COLLISION_PROXIMITY", 3.0, "HIGH"),
    "TAILGATING": ("ADAS_HEADWAY_VIOLATION", "ADAS_COLLISION_PROXIMITY", 1.7, "MEDIUM"),
    "LDW": ("ADAS_LANE_DEPARTURE", "ADAS_COLLISION_PROXIMITY", 1.2, "LOW"),
    "COLLISION_IMPACT": ("ADAS_COLLISION_IMPACT", "ADAS_COLLISION_PROXIMITY", 5.0, "CRITICAL"),
}

# Operational health / tamper types: excluded from behavior, fed directly into confidence & eligibility.
OPERATIONAL_TAMPER_OR_FAULT_TYPES = frozenset(
    {"DEVICE_OFFLINE", "CAMERA_OBSTRUCTED", "TAMPER_POSSIBLE"}
)
OPERATIONAL_MINOR_HEALTH_TYPES = frozenset({"LOW_VOLTAGE", "HEARTBEAT_MISSED"})
OPERATIONAL_NON_BEHAVIORAL_TYPES = OPERATIONAL_TAMPER_OR_FAULT_TYPES | OPERATIONAL_MINOR_HEALTH_TYPES

SEVERITY_MULT: dict[str, float] = {
    "LOW": 0.6,
    "MEDIUM": 1.0,
    "HIGH": 1.6,
    "CRITICAL": 2.5,
}

EXPOSURE_PRIOR_100KM = 2.0  # Add 200 km to stabilise rates on short trips.
RECENCY_HALF_LIFE_DAYS = 14.0
BURST_COOLDOWN_S = 60.0


@dataclass
class CanonicalEvent:
    idempotency_key: tuple[str, str]
    vendor_id: str
    vendor_alert_id: str
    vehicle_id: str
    event_time_utc: datetime
    ingested_at_utc: datetime
    processed_at_utc: datetime
    raw_alert_type: str
    canonical_event_type: str
    pillar: str
    scoring_included: bool
    severity_tier: str
    base_weight: float
    severity_mult: float
    context_mult: float
    trust_mult: float
    recency_decay: float
    contribution: float
    has_media: bool


def normalize_plate(plate: Any) -> str:
    """Normalize license plate strings for reliable matching."""
    if not plate:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(plate).upper())


def parse_utc(text: str) -> datetime:
    cleaned = str(text).strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        raise ValueError("Timestamp requires Z or an explicit UTC offset")
    return dt.astimezone(UTC)


def compute_context_multiplier(alert: dict[str, Any]) -> float:
    """Adjust risk contribution when verified contextual intensity is present."""
    mult = 1.0
    excess_kmh = alert.get("speed_excess_kmh")
    if excess_kmh is not None and float(excess_kmh) > 0:
        # +1.5% per km/h excess, capped at +60%
        mult *= 1.0 + min(0.60, float(excess_kmh) * 0.015)

    duration_s = alert.get("duration_s")
    if duration_s is not None and float(duration_s) > 5.0:
        # +2% per second above 5 s, capped at +40%
        mult *= 1.0 + min(0.40, (float(duration_s) - 5.0) * 0.02)

    if alert.get("is_night") is True:
        mult *= 1.15
    return round(mult, 4)


def compute_trust_multiplier(validity: str | None, has_media: bool) -> float:
    """Map alert validity & media evidence into deterministic trust weight."""
    if validity is not None and not isinstance(validity, str):
        raise ValueError("alert_validity must be a string or null")
    v = (validity or "UNREVIEWED").strip().upper()
    if v in {"FALSE_POSITIVE", "INVALID_SENSOR", "REJECTED"}:
        return 0.0
    if v in {"CONFIRMED_TRUE", "VALID", "VERIFIED"}:
        return 1.0
    if v == "DISPUTED":
        return 0.25
    # UNREVIEWED / UNKNOWN
    return 0.70 if has_media else 0.45


def resolve_alert_vehicle_id(
    alert: dict[str, Any],
    plate_to_vehicle: dict[str, str] | None = None,
    vehicles_with_plates: set[str] | None = None,
) -> str | None:
    """Require agreement when the roster knows either side of a supplied pair."""
    plate_key = normalize_plate(alert.get("plate_number"))
    plate_id = (plate_to_vehicle or {}).get(plate_key)
    direct_id = alert.get("vehicle_id")
    if direct_id is not None and str(direct_id).strip():
        vehicle_id = required_id(alert, "vehicle_id")
        known_vehicle = vehicles_with_plates is not None and vehicle_id in vehicles_with_plates
        if plate_key and (plate_id is not None or known_vehicle) and vehicle_id != plate_id:
            raise ValueError(f"Conflicting vehicle_id and plate_number for alert {alert.get('alert_id')}")
        return vehicle_id
    return plate_id


def _extract_media_present(alert: dict[str, Any]) -> bool:
    for key in ("images_url", "video_url", "images/video_url", "media_url", "media_urls"):
        val = alert.get(key)
        if isinstance(val, (list, tuple)):
            if any(bool(item) for item in val):
                return True
        elif val is not None and str(val).strip().lower() not in {"", "none", "null"}:
            return True
    return False


def required_id(row, field):
    value = row.get(field)
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise ValueError(f"Missing or invalid {field}")
    return str(value).strip()


def normalize_alert(
    alert: dict[str, Any],
    window_end: datetime,
    resolved_vehicle_id: str | None = None,
) -> CanonicalEvent:
    """Convert raw vendor alert dict into an Aurik canonical_event."""
    vendor_id = required_id(alert, "vendor_id")
    vendor_alert_id = required_id(alert, "alert_id")
    vehicle_id = resolved_vehicle_id or str(
        alert.get("vehicle_id") or alert.get("plate_number") or "UNKNOWN_VEHICLE"
    ).strip()
    raw_type = str(alert.get("alert_type", "")).strip().upper()

    raw_time = alert.get("time") or alert.get("event_time")
    if raw_time is None:
        raise ValueError("Alert is missing 'time' / 'event_time'")
    event_dt = parse_utc(str(raw_time))
    ingested_dt = parse_utc(str(alert.get("ingested_at") or raw_time))
    processed_dt = parse_utc(str(alert.get("updated_at") or alert.get("processed_at") or ingested_dt.isoformat()))

    has_media = _extract_media_present(alert)

    if raw_type in CANONICAL_ALERT_MAP:
        canon_type, pillar, base_w, default_sev = CANONICAL_ALERT_MAP[raw_type]
        scoring_included = True
    elif raw_type in OPERATIONAL_NON_BEHAVIORAL_TYPES:
        canon_type, pillar, base_w, default_sev = (f"OPS_{raw_type}", "OPERATIONAL_HEALTH", 0.0, "LOW")
        scoring_included = False
    else:
        canon_type, pillar, base_w, default_sev = ("UNKNOWN_UNMAPPED", "UNMAPPED", 0.0, "LOW")
        scoring_included = False

    raw_sev = alert.get("severity")
    if raw_sev is None or (isinstance(raw_sev, str) and not raw_sev.strip()):
        sev = default_sev
    else:
        if isinstance(raw_sev, bool) or not isinstance(raw_sev, str):
            raise ValueError(f"Invalid severity value: {raw_sev!r}")
        sev = raw_sev.strip().upper()
        if sev not in SEVERITY_MULT:
            raise ValueError(f"Unrecognized severity label: {sev!r}")
    sev_m = SEVERITY_MULT[sev]
    ctx_m = compute_context_multiplier(alert) if scoring_included else 0.0
    # Rejection also applies to operational alerts, even though their base weight is zero.
    trust_m = compute_trust_multiplier(alert.get("alert_validity"), has_media)

    age_days = max(0.0, (window_end - event_dt).total_seconds() / 86400.0)
    decay = math.exp(-math.log(2.0) * age_days / RECENCY_HALF_LIFE_DAYS)

    contribution = base_w * sev_m * ctx_m * trust_m * decay if scoring_included else 0.0

    return CanonicalEvent(
        idempotency_key=(vendor_id, vendor_alert_id),
        vendor_id=vendor_id,
        vendor_alert_id=vendor_alert_id,
        vehicle_id=vehicle_id,
        event_time_utc=event_dt,
        ingested_at_utc=ingested_dt,
        processed_at_utc=processed_dt,
        raw_alert_type=raw_type,
        canonical_event_type=canon_type,
        pillar=pillar,
        scoring_included=scoring_included,
        severity_tier=sev,
        base_weight=base_w,
        severity_mult=sev_m,
        context_mult=ctx_m,
        trust_mult=trust_m,
        recency_decay=round(decay, 4),
        contribution=round(contribution, 4),
        has_media=has_media,
    )


def validate_exposure(vehicle: dict[str, Any], start: datetime, end: datetime) -> None:
    """Active days count distinct UTC dates touched by the half-open window."""
    last_date = (end.astimezone(UTC) - timedelta(microseconds=1)).date()
    max_days = (last_date - start.astimezone(UTC).date()).days + 1
    for field in ("can_odometer_km", "gnss_distance_km", "active_driving_hours", "active_days"):
        value = vehicle.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{vehicle['vehicle_id']}: {field} must be a finite non-negative number")
        if field == "active_days" and (value > max_days or value != int(value)):
            raise ValueError(f"{vehicle['vehicle_id']}: active_days must be a whole number from 0 to {max_days}")
        if field == "active_driving_hours" and value > (end - start).total_seconds() / 3600:
            raise ValueError(f"{vehicle['vehicle_id']}: active_driving_hours exceeds the window")


def estimate_exposure(vehicle: dict[str, Any]) -> tuple[float, str, float]:
    """Select best available exposure proxy (km) and return (km, tier_name, tier_quality).

    Preserves legitimate 0.0 km odometer/GNSS readings (parked vehicles) rather than
    falling back to estimated active-days mileage.
    """
    can_km = vehicle.get("can_odometer_km")
    if can_km is not None:
        return float(can_km), "TIER1_CAN_ODOMETER", 1.00

    gnss_km = vehicle.get("gnss_distance_km")
    if gnss_km is not None:
        return float(gnss_km), "TIER2_GNSS_DISTANCE", 0.85

    active_hours = vehicle.get("active_driving_hours")
    if active_hours is not None and float(active_hours) > 0:
        return float(active_hours) * 35.0, "TIER3_ACTIVE_HOURS_PROXY", 0.60

    active_days = vehicle.get("active_days")
    if active_days is not None and float(active_days) > 0:
        return float(active_days) * 120.0, "TIER4_ACTIVE_DAYS_PROXY", 0.35

    return 0.0, "TIER0_NO_EXPOSURE", 0.00


def _deduplicate_bursts(events: list[CanonicalEvent], cooldown_s: float = BURST_COOLDOWN_S) -> tuple[list[CanonicalEvent], int]:
    """Cluster same-type behavioral alerts within cooldown_s; keep max contribution per cluster."""
    by_type: dict[str, list[CanonicalEvent]] = {}
    passthrough: list[CanonicalEvent] = []
    for ev in events:
        if not ev.scoring_included or ev.trust_mult == 0.0:
            passthrough.append(ev)
        else:
            by_type.setdefault(ev.canonical_event_type, []).append(ev)

    kept: list[CanonicalEvent] = list(passthrough)
    suppressed = 0
    for group in by_type.values():
        group.sort(key=lambda e: e.event_time_utc)
        cluster_start = group[0].event_time_utc
        best = group[0]
        for ev in group[1:]:
            if (ev.event_time_utc - cluster_start).total_seconds() <= cooldown_s:
                suppressed += 1
                if ev.contribution > best.contribution:
                    best = ev
            else:
                kept.append(best)
                cluster_start = ev.event_time_utc
                best = ev
        kept.append(best)

    return kept, suppressed


def plate_index(vehicles):
    index = {}
    for v in vehicles:
        plate = normalize_plate(v.get("plate_number"))
        if not plate:
            continue
        if plate in index:
            raise ValueError("Ambiguous plate in vehicle roster")
        index[plate] = str(v["vehicle_id"]).strip()
    return index


def audit_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Programmatic data-audit summary for incoming JSON payloads."""
    vehicles = payload.get("vehicles", [])
    alerts = payload.get("alerts", [])
    plate_map = plate_index(vehicles)
    roster = {required_id(v, "vehicle_id") for v in vehicles}
    vehicles_with_plates = set(plate_map.values())
    matched = sum(
        resolve_alert_vehicle_id(a, plate_map, vehicles_with_plates) in roster for a in alerts
    )
    with_media = sum(1 for a in alerts if _extract_media_present(a))
    with_driver = sum(1 for a in alerts if a.get("driver_id") or a.get("driver_name") or a.get("driver_phone_number"))
    return {
        "vehicle_count": len(vehicles),
        "alert_count": len(alerts),
        "matched_alert_count": matched,
        "media_coverage_pct": round(100.0 * with_media / len(alerts), 1) if alerts else 0.0,
        "driver_field_present_pct": round(100.0 * with_driver / len(alerts), 1) if alerts else 0.0,
    }


def group_events(alerts, window_start, window_end, local_plate_map):
    """Choose the latest revision before assigning events to vehicles or windows."""
    if window_start.utcoffset() is None or window_end.utcoffset() is None:
        raise ValueError("Window boundaries need explicit time zones")
    if window_end <= window_start:
        raise ValueError("Invalid window")
    latest = {}
    conflicts = set()
    for row in alerts:
        event = normalize_alert(row, window_end)
        key = event.idempotency_key
        timestamp = event.processed_at_utc
        if key not in latest or timestamp > latest[key][0]:
            latest[key] = (timestamp, row, event)
            conflicts.discard(key)
        elif timestamp == latest[key][0] and row != latest[key][1]:
            conflicts.add(key)

    # Wait for all rows so a later correction can resolve an earlier tie.
    if conflicts:
        vendor, alert = min(conflicts)
        raise ValueError(
            f"Conflicting latest revisions for vendor_id={vendor}, alert_id={alert}. "
            "Review the tied records before scoring."
        )

    by_vehicle = {}
    vehicles_with_plates = set(local_plate_map.values())
    for key in sorted(latest):
        _, row, event = latest[key]
        if window_start <= event.event_time_utc < window_end:
            target = resolve_alert_vehicle_id(row, local_plate_map, vehicles_with_plates)
            if target is not None:
                event.vehicle_id = target
            # A rejected revision supersedes the original, including a device fault.
            # Retain rejected driving events for per-pillar audit counts.
            if not event.scoring_included and event.trust_mult == 0:
                continue
            by_vehicle.setdefault(target, []).append(event)
    return by_vehicle


@dataclass
class EventSummary:
    contributions: dict[str, float]
    counts: dict[str, int]
    rejected: dict[str, int]
    unknown: int
    faults: int
    warnings: int
    health_alerts: list[str]
    evidence: float

    @property
    def unknown_share(self) -> float:
        """Rejected alerts are audit records and supply no evidence."""
        retained = sum(self.counts.values()) + self.faults + self.warnings + self.unknown
        return self.unknown / retained if retained else 0.0


def summarize_events(canon_events):
    pillar_contrib: dict[str, float] = {p: 0.0 for p in PILLAR_WEIGHTS}
    pillar_counts: dict[str, int] = {p: 0 for p in PILLAR_WEIGHTS}
    pillar_rejected_counts: dict[str, int] = {p: 0 for p in PILLAR_WEIGHTS}
    unmapped_events = 0
    ops_tamper_faults = 0
    ops_minor_faults = 0
    ops_health_alerts: list[str] = []
    confirmed_or_media = 0
    total_behavioral = 0

    for ev in canon_events:
        if ev.canonical_event_type == "UNKNOWN_UNMAPPED":
            unmapped_events += 1
            continue
        if ev.pillar == "OPERATIONAL_HEALTH":
            ops_health_alerts.append(ev.raw_alert_type)
            if ev.raw_alert_type in OPERATIONAL_TAMPER_OR_FAULT_TYPES:
                ops_tamper_faults += 1
            else:
                ops_minor_faults += 1
            continue
        if not ev.scoring_included or ev.pillar not in PILLAR_WEIGHTS:
            continue
        if ev.trust_mult == 0.0:
            pillar_rejected_counts[ev.pillar] += 1
            continue
        total_behavioral += 1
        if ev.trust_mult >= 0.70 or ev.has_media:
            confirmed_or_media += 1
        pillar_contrib[ev.pillar] += ev.contribution
        pillar_counts[ev.pillar] += 1

    return EventSummary(
        pillar_contrib, pillar_counts, pillar_rejected_counts, unmapped_events,
        ops_tamper_faults, ops_minor_faults, sorted(set(ops_health_alerts)),
        confirmed_or_media / total_behavioral if total_behavioral else 1.0,
    )


def score_pillars(summary, supported_set, e_eff):
    pillar_contrib = summary.contributions
    pillar_counts = summary.counts
    pillar_rejected_counts = summary.rejected
    # Re-normalize weights across hardware-supported pillars only
    active_weight_sum = sum(PILLAR_WEIGHTS[p] for p in PILLAR_WEIGHTS if p in supported_set)
    pillar_details: dict[str, dict[str, Any]] = {}
    weighted_risk = 0.0
    pillar_norm_weights: dict[str, float] = {}

    for p, base_w in PILLAR_WEIGHTS.items():
        if p not in supported_set or active_weight_sum == 0:
            pillar_details[p] = {
                "supported": False,
                "event_count": 0,
                "rejected_false_positive_count": pillar_rejected_counts[p],
                "weighted_contribution": 0.0,
                "pillar_risk": None,
            }
            continue
        rate = pillar_contrib[p] / e_eff if e_eff > 0 else 0.0
        p_risk = 100.0 * (1.0 - math.exp(-PILLAR_ALPHA[p] * rate))
        norm_w = base_w / active_weight_sum
        pillar_norm_weights[p] = norm_w
        weighted_risk += norm_w * p_risk
        pillar_details[p] = {
            "supported": True,
            "event_count": pillar_counts[p],
            "rejected_false_positive_count": pillar_rejected_counts[p],
            "weighted_contribution": round(pillar_contrib[p], 3),
            "pillar_risk": round(p_risk, 2),
        }

    safeskor = round(max(0.0, min(100.0, 100.0 - weighted_risk)), 1)

    return safeskor, pillar_details, pillar_norm_weights


def explain_score(canon_events, pillar_contrib, pillar_details, pillar_norm_weights):
    # Allocate each pillar deduction proportionally across its event types.
    by_type_contrib: dict[str, float] = {}
    counts_by_type: dict[str, int] = {}
    type_pillar: dict[str, str] = {}
    for ev in canon_events:
        if ev.scoring_included and ev.contribution > 0 and ev.pillar in pillar_norm_weights:
            by_type_contrib[ev.canonical_event_type] = by_type_contrib.get(ev.canonical_event_type, 0.0) + ev.contribution
            counts_by_type[ev.canonical_event_type] = counts_by_type.get(ev.canonical_event_type, 0) + 1
            type_pillar[ev.canonical_event_type] = ev.pillar

    reason_codes = []
    for k, contrib_val in sorted(by_type_contrib.items(), key=lambda item: item[1], reverse=True):
        p = type_pillar[k]
        p_total_contrib = pillar_contrib[p]
        p_risk_val = pillar_details[p]["pillar_risk"] or 0.0
        point_impact = (
            pillar_norm_weights[p] * p_risk_val * (contrib_val / p_total_contrib)
            if p_total_contrib > 0
            else 0.0
        )
        reason_codes.append(
            {
                "event_type": k,
                "count": counts_by_type[k],
                "contribution": round(contrib_val, 2),
                "point_impact": round(point_impact, 2),
            }
        )

    return sorted(reason_codes, key=lambda r: -r["point_impact"])[:3]


def read_health(vehicle, *, sensor_mismatch=False):
    """Unknown health prevents release without changing the driving score."""
    issues = []

    def fraction(field):
        value = vehicle.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            issues.append("UNKNOWN_" + field.upper())
            return None
        return value / 100

    uptime = fraction("device_uptime_pct")
    dlq = fraction("dlq_drop_pct")
    if not isinstance(vehicle.get("is_stale_offline"), bool):
        issues.append("UNKNOWN_STALE_STATUS")
    if sensor_mismatch:
        issues.append("ALERT_SENSOR_MISMATCH")
    return uptime, dlq, issues


def confidence(vehicle, summary, exposure, coverage, health):
    uptime, dlq, issues = health
    exposure_km, exposure_tier, exposure_quality = exposure
    uptime_ratio = uptime or 0.0
    completeness_ratio = 1.0 - dlq if dlq is not None else 0.0
    feature_coverage = coverage
    unknown_ratio = summary.unknown_share
    unknown_health = max(0.0, 1.0 - unknown_ratio * 2.0)
    evidence_health = summary.evidence
    ops_tamper_faults, ops_minor_faults = summary.faults, summary.warnings
    conf_raw = (
        0.30 * completeness_ratio
        + 0.25 * uptime_ratio
        + 0.20 * exposure_quality
        + 0.15 * feature_coverage
        + 0.10 * min(unknown_health, evidence_health)
    )
    if ops_tamper_faults > 0:
        conf_raw -= min(0.35, 0.25 * ops_tamper_faults)
    if ops_minor_faults > 0:
        conf_raw -= min(0.10, 0.05 * ops_minor_faults)

    # Strict confidence ceilings aligned with Part A / Part B governance rules:
    # LOW < 0.55, MEDIUM < 0.80, HIGH >= 0.80
    if (
        issues or exposure_km <= 0 or not coverage or vehicle.get("is_stale_offline") is True
        or (dlq is not None and dlq >= 0.20)
        or uptime_ratio < 0.60
        or exposure_tier in {"TIER4_ACTIVE_DAYS_PROXY", "TIER0_NO_EXPOSURE"}
        or ops_tamper_faults > 0
        or unknown_ratio >= 0.50
    ):
        conf_raw = min(conf_raw, 0.50)
    elif (
        feature_coverage < 1.0
        or summary.unknown > 0
        or evidence_health < 0.50
        or exposure_tier == "TIER3_ACTIVE_HOURS_PROXY"
    ):
        conf_raw = min(conf_raw, 0.74)

    data_confidence = round(max(0.0, min(1.0, conf_raw)), 2)

    if data_confidence >= 0.80:
        confidence_band = "HIGH"
    elif data_confidence >= 0.55:
        confidence_band = "MEDIUM"
    else:
        confidence_band = "LOW"

    return data_confidence, confidence_band


def release_checks(vehicle, exposure, health, summary, feature_coverage, confidence_band):
    exposure_km, exposure_tier, _ = exposure
    _, dlq_drop_ratio, issues = health
    # Orthogonal Dimension 2: Score Maturity (real measured distance required for MATURE)
    active_days = float(vehicle.get("active_days") or 0)
    measured_distance_tier = exposure_tier in {"TIER1_CAN_ODOMETER", "TIER2_GNSS_DISTANCE"}
    if measured_distance_tier and exposure_km >= 1500.0 and active_days >= 20.0:
        score_maturity = "MATURE"
    elif exposure_km >= 300.0 and active_days >= 5.0 and exposure_tier != "TIER0_NO_EXPOSURE":
        score_maturity = "PROVISIONAL"
    else:
        score_maturity = "NASCENT"

    # Orthogonal Dimension 3: DPDP Consent + Insurer Eligibility Gate
    consent_active = vehicle.get("consent_active") is True
    ineligibility_reasons = issues.copy()
    if not consent_active:
        ineligibility_reasons.append("DPDP_CONSENT_MISSING_OR_WITHDRAWN")
    if score_maturity != "MATURE":
        ineligibility_reasons.append(f"MATURITY_{score_maturity}")
    if confidence_band != "HIGH":
        ineligibility_reasons.append(f"CONFIDENCE_{confidence_band}")
    if dlq_drop_ratio is not None and dlq_drop_ratio > 0.05:
        ineligibility_reasons.append("DLQ_INCOMPLETE_WINDOW")
    if feature_coverage < 1.0:
        ineligibility_reasons.append("INCOMPLETE_SAFETY_PILLAR_COVERAGE")
    if summary.unknown > 0:
        ineligibility_reasons.append("UNMAPPED_VENDOR_ALERTS_PRESENT")
    if summary.faults > 0:
        ineligibility_reasons.append("CAMERA_OBSTRUCTED_OR_DEVICE_FAULT")
    if vehicle.get("is_stale_offline") is True:
        ineligibility_reasons.append("DEVICE_STALE_OR_OFFLINE")
    if not measured_distance_tier:
        ineligibility_reasons.append("NO_MEASURED_DISTANCE_EXPOSURE")

    # No V0 version has passed external validation and release review.
    ineligibility_reasons.append("SCORE_VERSION_NOT_VALIDATED")
    insurer_ready = not ineligibility_reasons

    return score_maturity, consent_active, insurer_ready, ineligibility_reasons


def score_window(vehicle, raw_in_window, window_start, window_end):
    veh_id = required_id(vehicle, "vehicle_id")
    validate_exposure(vehicle, window_start, window_end)
    exposure = estimate_exposure(vehicle)
    canon_events, burst_suppressed_count = _deduplicate_bursts(raw_in_window)

    exposure_km, exposure_tier, _ = exposure
    e_100km = exposure_km / 100.0
    e_eff = e_100km + EXPOSURE_PRIOR_100KM

    declared = vehicle.get("supported_pillars")
    if declared is not None and (not isinstance(declared, list) or
                                 any(not isinstance(p, str) or p not in PILLAR_WEIGHTS for p in declared)):
        raise ValueError(f"{veh_id}: invalid supported_pillars")
    supported_pillars = sorted(set(declared or []))
    supported_set = set(supported_pillars)

    summary = summarize_events(canon_events)
    safeskor, pillar_details, weights = score_pillars(summary, supported_set, e_eff)
    reason_codes = explain_score(canon_events, summary.contributions, pillar_details, weights)
    coverage = len(supported_set.intersection(PILLAR_WEIGHTS)) / len(PILLAR_WEIGHTS)
    # A sensor/roster mismatch can hide a serious event. Suppress the numeric score.
    unsupported = sorted(p for p, count in summary.counts.items() if count and p not in supported_set)
    health = read_health(vehicle, sensor_mismatch=bool(unsupported))
    if unsupported:
        safeskor = None
    data_confidence, confidence_band = confidence(
        vehicle, summary, exposure, coverage, health
    )
    score_maturity, consent_active, insurer_ready, ineligibility_reasons = release_checks(
        vehicle, exposure, health, summary, coverage, confidence_band
    )
    return {
        "publication_status": "HOLD" if confidence_band == "LOW" else "OPS_ONLY",
        "vehicle_id": veh_id,
        "safeskor": safeskor,
        "exposure_km": round(exposure_km, 1),
        "exposure_tier": exposure_tier,
        "data_confidence": data_confidence,
        "confidence_band": confidence_band,
        "score_maturity": score_maturity,
        "consent_active": consent_active,
        "insurer_ready": insurer_ready,
        "ineligibility_reasons": ineligibility_reasons,
        "driver_score_eligible": False,  # V0 supports vehicle decisions only.
        "supported_pillars": supported_pillars,
        "unsupported_alert_pillars": unsupported,
        "pillars": pillar_details,
        "reason_codes": reason_codes,
        "unmapped_alert_count": summary.unknown,
        "burst_suppressed_count": burst_suppressed_count,
        "ops_health_alerts": summary.health_alerts,
        "score_version": SCORE_VERSION,
        "mapping_version": MAPPING_VERSION,
        "feature_version": FEATURE_VERSION,
    }


def score_vehicle(
    vehicle: dict[str, Any],
    alerts: list[dict[str, Any]],
    window_start: datetime,
    window_end: datetime,
    plate_to_vehicle: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compute SafeSKOR V0 snapshot with separate confidence, maturity, consent, and eligibility."""
    veh_id = required_id(vehicle, "vehicle_id")
    local_plate_map = dict(plate_to_vehicle or {})
    if plate_to_vehicle is None and vehicle.get("plate_number"):
        local_plate_map[normalize_plate(vehicle["plate_number"])] = veh_id

    grouped = group_events(alerts, window_start, window_end, local_plate_map)
    return score_window(vehicle, grouped.get(veh_id, []), window_start, window_end)


def score_fleet(payload):
    """Score one tenant, processing each input alert once for the whole fleet."""
    vehicles = payload["vehicles"]
    ids = [required_id(v, "vehicle_id") for v in vehicles]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate vehicle_id in fleet")
    start = parse_utc(payload["window_start"])
    end = parse_utc(payload["window_end"])
    grouped = group_events(payload["alerts"], start, end, plate_index(vehicles))
    if None in grouped:
        raise ValueError("Unresolved alert vehicle")
    if grouped.keys() - set(ids):
        raise ValueError("Alert refers to a vehicle outside the roster")
    return [score_window(v, grouped.get(key, []), start, end) for key, v in zip(ids, vehicles)]


def run_demo(payload_path: Path) -> list[dict[str, Any]]:
    return score_fleet(json.loads(payload_path.read_text(encoding="utf-8")))


def print_summary(snapshots: list[dict[str, Any]]) -> None:
    """Keep the demo readable in an 80-column terminal."""
    print("SafeSKOR V0 | Vehicle review only | Driver and insurer use disabled")
    print()
    row = "{:<12} {:>6} {:>10}  {:<13} {:<12} {}"
    print(row.format("Vehicle", "Score", "Km", "Confidence", "Maturity", "Decision"))
    for item in snapshots:
        score = item["safeskor"]
        print(row.format(
            item["vehicle_id"], "N/A" if score is None else f"{score:.1f}",
            f"{item['exposure_km']:,.1f}", f"{item['data_confidence']:.2f} {item['confidence_band']}",
            item["score_maturity"], item["publication_status"],
        ))

    print()
    print("Largest deduction and review flags (use --json for full details)")
    for item in snapshots:
        reasons = item["reason_codes"]
        notes = []
        if reasons and item["safeskor"] is not None:
            top = reasons[0]
            notes.append(f"{top['event_type']} (-{top['point_impact']:.2f} pts)")
        # The header already states the V0 restriction shared by every vehicle.
        notes.extend(r for r in item["ineligibility_reasons"] if r != "SCORE_VERSION_NOT_VALIDATED")
        message = ", ".join(notes) or "No deductions or additional flags"
        print(fill(message, width=80, initial_indent=f"{item['vehicle_id']:<12} ",
                   subsequent_indent=" " * 13))


def main(argv: list[str] | None = None) -> int:
    default_fixture = Path(__file__).resolve().parent / "synthetic_sample_payloads.json"
    parser = argparse.ArgumentParser(description="SafeSKOR V0 deterministic vehicle scorer.")
    parser.add_argument(
        "payload_path",
        nargs="?",
        type=Path,
        default=default_fixture,
        help="Path to JSON payload containing window_start, window_end, vehicles, alerts.",
    )
    parser.add_argument("--json", action="store_true", help="Print complete score snapshots as JSON.")
    args = parser.parse_args(argv)

    if not args.payload_path.is_file():
        print(f"Error: Payload file not found: {args.payload_path}", file=sys.stderr)
        return 1

    try:
        snapshots = run_demo(args.payload_path)
    except (KeyError, ValueError, TypeError) as exc:
        parser.error(f"Invalid input: {exc}")
    if args.json:
        print(json.dumps(snapshots, indent=2, allow_nan=False))
    else:
        print_summary(snapshots)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
