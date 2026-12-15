"""Automated tests for SafeSKOR V0 scoring engine (Track 2)."""

import json
import pytest
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import safeskor_engine as engine
from safeskor_engine import audit_payload, run_demo, score_vehicle  # noqa: E402


FIXTURE = Path(__file__).resolve().parent / "synthetic_sample_payloads.json"
ALL_PILLARS = [
    "SPEEDING_COMPLIANCE",
    "HARSH_VEHICLE_DYNAMICS",
    "DRIVER_ATTENTION_STATE",
    "ADAS_COLLISION_PROXIMITY",
]


def test_six_vehicle_separation_of_risk_confidence_maturity_eligibility() -> None:
    snapshots = {s["vehicle_id"]: s for s in run_demo(FIXTURE)}
    assert len(snapshots) == 6

    # VEH-01: Mature, high-confidence, consented, all 4 pillars, false positive excluded -> still blocked pending validation
    v1 = snapshots["VEH-01"]
    assert v1["insurer_ready"] is False
    assert v1["consent_active"] is True
    assert v1["score_maturity"] == "MATURE"
    assert v1["confidence_band"] == "HIGH"
    assert v1["safeskor"] > 95.0
    assert v1["pillars"]["SPEEDING_COMPLIANCE"]["event_count"] == 0
    assert v1["pillars"]["SPEEDING_COMPLIANCE"]["rejected_false_positive_count"] == 1

    # VEH-02: Severe confirmed nighttime events -> meaningful score drop (<85), null driver -> vehicle-only
    v2 = snapshots["VEH-02"]
    assert v2["safeskor"] < 85.0
    assert v2["driver_score_eligible"] is False
    assert v2["insurer_ready"] is False
    assert v2["reason_codes"][0]["point_impact"] > 0

    # VEH-03: Matched purely by plate_number (no vehicle_id in alert), 65 km + zero media -> NOT HIGH, NOT mature
    v3 = snapshots["VEH-03"]
    assert v3["score_maturity"] == "NASCENT"
    assert v3["confidence_band"] != "HIGH"
    assert v3["insurer_ready"] is False
    assert "MATURITY_NASCENT" in v3["ineligibility_reasons"]

    # VEH-04: High apparent SafeSKOR yet LOW confidence (32% uptime, 2/4 pillars, stale)
    v4 = snapshots["VEH-04"]
    assert v4["safeskor"] > 90.0
    assert v4["confidence_band"] == "LOW"
    assert v4["insurer_ready"] is False

    # VEH-05: 50% DLQ throttling -> strictly LOW confidence (<0.55), NOT insurer_ready, NOT driver_eligible
    v5 = snapshots["VEH-05"]
    assert v5["confidence_band"] == "LOW"
    assert v5["data_confidence"] < 0.55
    assert v5["insurer_ready"] is False
    assert v5["driver_score_eligible"] is False
    assert "DLQ_INCOMPLETE_WINDOW" in v5["ineligibility_reasons"]

    # VEH-06: 100% unknown alert_type quarantined -> LOW confidence & blocked from insurer
    v6 = snapshots["VEH-06"]
    assert v6["unmapped_alert_count"] == 1
    assert v6["confidence_band"] == "LOW"
    assert "UNMAPPED_VENDOR_ALERTS_PRESENT" in v6["ineligibility_reasons"]
    assert v6["insurer_ready"] is False


def test_idempotent_dedup_validity_updates_and_burst_clustering() -> None:
    """Verify exact duplicate dedup, validity-update precedence, burst clustering, and exclusive end."""
    vehicle = {
        "vehicle_id": "VEH-DEDUP",
        "plate_number": "MH01ZZ9999",
        "can_odometer_km": 2000.0,
        "active_days": 12,
        "device_uptime_pct": 99.0,
        "dlq_drop_pct": 0.0,
        "consent_active": True,
        "supported_pillars": ALL_PILLARS,
    }
    w_start = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    w_end = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)

    base_alert = {
        "alert_id": "DUP-1",
        "vendor_id": "vendor_cam_x",
        "plate_number": "MH-01-ZZ-9999",
        "time": "2026-12-10T10:00:00Z",
        "alert_type": "FCW",
        "alert_validity": "UNREVIEWED",
        "images/video_url": "https://example.invalid/dup.mp4",
    }
    # Later review marks DUP-1 as FALSE_POSITIVE -> must supersede UNREVIEWED
    validity_update = {
        **base_alert,
        "alert_validity": "FALSE_POSITIVE",
        "updated_at": "2026-12-11T09:00:00Z",
    }
    # Burst of 3 OVERSPEED alerts within 20 seconds -> must collapse to 1 incident
    burst_alerts = [
        {
            "alert_id": f"B-{i}",
            "vendor_id": "vendor_cam_x",
            "plate_number": "MH01ZZ9999",
            "time": f"2026-12-12T10:00:{i*10:02d}Z",
            "alert_type": "OVERSPEED",
            "alert_validity": "CONFIRMED_TRUE",
            "images_url": "https://example.invalid/spd.jpg",
        }
        for i in range(3)
    ]
    out_of_window_end = {
        "alert_id": "OOW-END",
        "vendor_id": "vendor_cam_x",
        "plate_number": "MH01ZZ9999",
        "time": "2026-12-15T00:00:00Z",
        "alert_type": "COLLISION_IMPACT",
        "alert_validity": "CONFIRMED_TRUE",
    }

    res = score_vehicle(
        vehicle,
        [base_alert, validity_update, *burst_alerts, out_of_window_end],
        w_start,
        w_end,
    )
    assert res["pillars"]["ADAS_COLLISION_PROXIMITY"]["event_count"] == 0
    assert res["pillars"]["ADAS_COLLISION_PROXIMITY"]["rejected_false_positive_count"] == 1
    assert res["pillars"]["SPEEDING_COMPLIANCE"]["event_count"] == 1
    assert res["burst_suppressed_count"] == 2


def test_governance_gates_parked_tier4_tamper_and_dpdp_consent() -> None:
    """Verify parked 0.0 km preservation, Tier-4 maturity block, camera tamper gate, and consent gate."""
    w_start = datetime(2026, 11, 15, 0, 0, tzinfo=timezone.utc)
    w_end = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)

    # 1) Parked vehicle with explicit 0.0 km CAN odometer must stay 0.0 km (not fall through to 3000 km)
    parked = {
        "vehicle_id": "VEH-PARKED",
        "can_odometer_km": 0.0,
        "active_days": 25,
        "device_uptime_pct": 99.0,
        "dlq_drop_pct": 0.0,
        "consent_active": True,
        "supported_pillars": ALL_PILLARS,
    }
    r_parked = score_vehicle(parked, [], w_start, w_end)
    assert r_parked["exposure_km"] == 0.0
    assert r_parked["exposure_tier"] == "TIER1_CAN_ODOMETER"
    assert r_parked["score_maturity"] == "NASCENT"
    assert r_parked["insurer_ready"] is False

    # 2) Pure Tier-4 guessed mileage cannot reach MATURE, HIGH confidence, or insurer_ready
    tier4_only = {
        "vehicle_id": "VEH-TIER4",
        "can_odometer_km": None,
        "gnss_distance_km": None,
        "active_days": 25,
        "device_uptime_pct": 99.0,
        "dlq_drop_pct": 0.0,
        "consent_active": True,
        "supported_pillars": ALL_PILLARS,
    }
    r_t4 = score_vehicle(tier4_only, [], w_start, w_end)
    assert r_t4["exposure_tier"] == "TIER4_ACTIVE_DAYS_PROXY"
    assert r_t4["score_maturity"] != "MATURE"
    assert r_t4["confidence_band"] == "LOW"
    assert r_t4["insurer_ready"] is False

    # 3) CAMERA_OBSTRUCTED drops confidence to LOW and blocks insurer_ready
    tampered = {
        "vehicle_id": "VEH-CAM",
        "is_stale_offline": False,
        "can_odometer_km": 3000.0,
        "active_days": 25,
        "device_uptime_pct": 99.0,
        "dlq_drop_pct": 0.0,
        "consent_active": True,
        "verified_driver_assignment": True,
        "supported_pillars": ALL_PILLARS,
    }
    cam_alert = {
        "alert_id": "CAM-1",
        "vendor_id": "vendor_cam_x",
        "vehicle_id": "VEH-CAM",
        "time": "2026-12-10T12:00:00Z",
        "alert_type": "CAMERA_OBSTRUCTED",
    }
    r_cam = score_vehicle(tampered, [cam_alert], w_start, w_end)
    assert r_cam["confidence_band"] == "LOW"
    assert r_cam["insurer_ready"] is False
    assert r_cam["driver_score_eligible"] is False
    assert "CAMERA_OBSTRUCTED_OR_DEVICE_FAULT" in r_cam["ineligibility_reasons"]

    # 4) DPDP Consent withdrawn immediately halts insurer_ready even for clean MATURE vehicle
    no_consent = {**tampered, "consent_active": False}
    r_nc = score_vehicle(no_consent, [], w_start, w_end)
    assert r_nc["insurer_ready"] is False
    assert "DPDP_CONSENT_MISSING_OR_WITHDRAWN" in r_nc["ineligibility_reasons"]
    assert r_nc["confidence_band"] == "HIGH"

    # 5) Programmatic payload audit sanity
    audit = audit_payload({"vehicles": [parked], "alerts": []})
    assert audit["vehicle_count"] == 1

def test_replay_and_validation():
    from safeskor_engine import parse_utc
    data = json.loads(FIXTURE.read_text())
    assert audit_payload(data)["matched_alert_count"] == len(data["alerts"])
    start, end = map(parse_utc, (data["window_start"], data["window_end"]))
    for vehicle, expected in zip(data["vehicles"], run_demo(FIXTURE)):
        assert "SCORE_VERSION_NOT_VALIDATED" in expected["ineligibility_reasons"]
        assert score_vehicle(vehicle, data["alerts"][::-1] * 2, start, end) == expected
        if expected["confidence_band"] == "LOW":
            assert expected["publication_status"] == "HOLD"
    row = dict(data["alerts"][0], vehicle_id=vehicle["vehicle_id"],
               plate_number=vehicle["plate_number"], time=data["window_start"])
    correction = dict(row, time=data["window_end"], updated_at="2027-01-01T00:00:00Z")
    assert score_vehicle(vehicle, [correction, row], start, end) == score_vehicle(vehicle, [], start, end)


def test_sensitivity_and_publication_boundary(monkeypatch):
    original = engine.PILLAR_ALPHA.copy()
    for factor, expected in [(0.8, [81.7, 62.5]), (1, [77.8, 59.4]), (1.2, [74.2, 57.2])]:
        monkeypatch.setattr(engine, "PILLAR_ALPHA", {k: v * factor for k, v in original.items()})
        assert [s["safeskor"] for s in run_demo(FIXTURE)[1:3]] == expected
    data = json.loads(FIXTURE.read_text())
    start, end = map(engine.parse_utc, (data["window_start"], data["window_end"]))
    for pct, status in [(19.99, "OPS_ONLY"), (20, "HOLD")]:
        vehicle = dict(data["vehicles"][0], dlq_drop_pct=pct)
        result = score_vehicle(vehicle, [], start, end)
        assert result["publication_status"] == status
        assert not result["insurer_ready"]


def test_absent_sensor_information_and_ambiguous_plate():
    data = json.loads(FIXTURE.read_text())
    v = data["vehicles"][0]
    v.pop("supported_pillars")
    start, end = map(engine.parse_utc, (data["window_start"], data["window_end"]))
    assert score_vehicle(v, [], start, end)["publication_status"] == "HOLD"
    with pytest.raises(ValueError, match="Ambiguous plate"):
        engine.plate_index([v, dict(v, vehicle_id="other")])


def test_v0_never_enables_driver_scoring():
    snapshots = run_demo(FIXTURE)
    assert all(s["driver_score_eligible"] is False for s in snapshots)


@pytest.mark.parametrize("field,value", [
    ("dlq_drop_pct", None), ("device_uptime_pct", None), ("is_stale_offline", None),
    ("dlq_drop_pct", -1), ("device_uptime_pct", 101), ("is_stale_offline", "false"),
])
def test_missing_or_invalid_health_is_held(field, value):
    data = json.loads(FIXTURE.read_text())
    vehicle = data["vehicles"][0]
    baseline = engine.score_fleet(data)[0]
    if value is None:
        vehicle.pop(field)
    else:
        vehicle[field] = value
    result = engine.score_fleet(data)[0]
    assert result["safeskor"] == baseline["safeskor"]
    assert result["publication_status"] == "HOLD"
    assert result["confidence_band"] == "LOW"
    assert any(r.startswith("UNKNOWN_") for r in result["ineligibility_reasons"])


@pytest.mark.parametrize("field,value", [
    ("alert_id", " "), ("vendor_id", None), ("time", "bad timestamp"),
    ("time", "2026-12-01T12:00:00"), ("vehicle_id", "UNKNOWN"),
    ("severity", "URGENT"), ("severity", 99),
])
def test_invalid_alerts_stop_the_batch(field, value):
    data = json.loads(FIXTURE.read_text())
    data["alerts"][0][field] = value
    with pytest.raises(ValueError):
        engine.score_fleet(data)


def test_messy_multi_vendor_stress_payload():
    messy_path = Path(__file__).resolve().parent / "messy_vendor_edge_payload.json"
    snaps = {s["vehicle_id"]: s for s in run_demo(messy_path)}
    assert len(snaps) == 3

    # MV-01: mixed +05:30/UTC, messy plate matched, M101 superseded as FALSE_POSITIVE,
    # M102+M103 within 25s clustered into 1 HARSH_BRAKE incident
    m1 = snaps["MV-01"]
    assert m1["pillars"]["SPEEDING_COMPLIANCE"]["rejected_false_positive_count"] == 1
    assert m1["pillars"]["SPEEDING_COMPLIANCE"]["event_count"] == 0
    assert m1["pillars"]["HARSH_VEHICLE_DYNAMICS"]["event_count"] == 1
    assert m1["burst_suppressed_count"] == 1
    assert m1["publication_status"] == "OPS_ONLY"
    assert m1["score_maturity"] == "PROVISIONAL"

    # MV-02: parked 0.0 km vehicle preserved and held at LOW confidence / NASCENT maturity
    m2 = snaps["MV-02"]
    assert m2["exposure_km"] == 0.0
    assert m2["score_maturity"] == "NASCENT"
    assert m2["publication_status"] == "HOLD"

    # MV-03: CAMERA_OBSTRUCTED + unknown alert force HOLD & block insurer use
    m3 = snaps["MV-03"]
    assert m3["publication_status"] == "HOLD"
    assert m3["score_maturity"] == "PROVISIONAL"
    assert m3["unmapped_alert_count"] == 1
    assert "CAMERA_OBSTRUCTED" in m3["ops_health_alerts"]
    assert "CAMERA_OBSTRUCTED_OR_DEVICE_FAULT" in m3["ineligibility_reasons"]


def test_normalize_once_per_alert(monkeypatch):
    data = json.loads(FIXTURE.read_text())
    template = data["vehicles"][0]
    data["vehicles"] = [dict(template, vehicle_id=str(i), plate_number=f"P{i}") for i in range(100)]
    data["alerts"] = [dict(data["alerts"][0], vehicle_id=str(i % 100), alert_id=str(i),
                           plate_number=f"P{i % 100}") for i in range(2000)]
    from unittest.mock import Mock
    spy = Mock(wraps=engine.normalize_alert)
    monkeypatch.setattr(engine, "normalize_alert", spy)
    results = engine.score_fleet(data)
    assert len(results) == 100
    assert spy.call_count == 2000
    assert all(r["burst_suppressed_count"] == 19 for r in results)


def test_false_positive_replaces_camera_hold_without_clearing_other_faults():
    data = json.loads(FIXTURE.read_text())
    obstruction = dict(data["alerts"][0], alert_type="CAMERA_OBSTRUCTED")
    correction = dict(obstruction, alert_validity="FALSE_POSITIVE", updated_at="2026-12-12T12:00:00Z")
    offline = dict(obstruction, alert_id="offline", alert_type="DEVICE_OFFLINE")

    def snapshot(*alerts):
        return engine.score_fleet(dict(data, alerts=list(alerts)))[0]

    assert snapshot(obstruction)["publication_status"] == "HOLD"
    assert snapshot(correction, obstruction) == snapshot()
    assert snapshot(offline, obstruction, correction) == snapshot(offline)
    assert snapshot(offline)["publication_status"] == "HOLD"


@pytest.mark.parametrize("field,value", [
    ("can_odometer_km", float("inf")), ("can_odometer_km", "Infinity"),
    ("gnss_distance_km", float("nan")), ("can_odometer_km", -1),
    ("active_days", 31), ("active_days", 2.5), ("active_driving_hours", 721),
])
def test_invalid_window_exposure(field, value):
    data = json.loads(FIXTURE.read_text())
    data["vehicles"][0][field] = value
    with pytest.raises(ValueError, match=field):
        engine.score_fleet(data)


def test_conflicting_plate_and_vehicle_id():
    data = json.loads(FIXTURE.read_text())
    data["alerts"][0]["plate_number"] = data["vehicles"][1]["plate_number"]
    with pytest.raises(ValueError, match="Conflicting vehicle_id"):
        engine.score_fleet(data)
    # The same mismatch must be caught even with only the first vehicle in scope.
    with pytest.raises(ValueError, match="Conflicting vehicle_id"):
        engine.score_vehicle(
            data["vehicles"][0], data["alerts"][:1],
            engine.parse_utc(data["window_start"]), engine.parse_utc(data["window_end"]),
        )


def test_unexpected_camera_event_blocks_publication():
    data = json.loads(FIXTURE.read_text())
    data["vehicles"][0]["supported_pillars"] = ["SPEEDING_COMPLIANCE"]
    data["alerts"] = [dict(data["alerts"][0], alert_type="MICROSLEEP")]
    result = engine.score_fleet(data)[0]
    assert result["unsupported_alert_pillars"] == ["DRIVER_ATTENTION_STATE"]
    assert result["safeskor"] is None
    assert result["publication_status"] == "HOLD"
    assert "ALERT_SENSOR_MISMATCH" in result["ineligibility_reasons"]


def test_cli_summary_and_json(capsys):
    assert engine.main([]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert all(len(line) <= 80 for line in lines)
    assert any("VEH-02" in line and "77.8" in line and "OPS_ONLY" in line for line in lines)
    assert any("VEH-06" in line and "HOLD" in line for line in lines)
    assert engine.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out) == engine.run_demo(FIXTURE)


@pytest.mark.parametrize("validity", ["FALSE_POSITIVE", "INVALID_SENSOR", "REJECTED"])
def test_rejected_alerts_cannot_dilute_unknown_share(validity):
    data = json.loads(FIXTURE.read_text())
    base = data["alerts"][0]
    unknown = dict(base, alert_type="NEW_EVENT")
    rejected = [dict(base, alert_id=str(i), alert_validity=validity) for i in range(2)]
    before = engine.score_fleet(dict(data, alerts=[unknown]))[0]
    after = engine.score_fleet(dict(data, alerts=[unknown, *rejected]))[0]
    assert after["data_confidence"] == before["data_confidence"] == 0.50
    assert after["publication_status"] == before["publication_status"] == "HOLD"
    assert after["pillars"]["HARSH_VEHICLE_DYNAMICS"]["rejected_false_positive_count"] == 2


def test_conflicting_latest_revisions_require_review_in_either_order():
    data = json.loads(FIXTURE.read_text())
    fault = dict(data["alerts"][0], alert_type="CAMERA_OBSTRUCTED")
    rejected = dict(fault, alert_validity="FALSE_POSITIVE")
    for rows in ([fault, rejected, fault], [rejected, fault, rejected]):
        with pytest.raises(ValueError, match="Conflicting latest revisions.*A101"):
            engine.score_fleet(dict(data, alerts=rows))


def test_newer_revision_resolves_older_tie_in_any_order():
    data = json.loads(FIXTURE.read_text())
    fault = dict(data["alerts"][0], alert_type="CAMERA_OBSTRUCTED")
    rejected = dict(fault, alert_validity="FALSE_POSITIVE")
    final = dict(fault, updated_at="2026-12-12T12:00:00Z")
    expected = engine.score_fleet(dict(data, alerts=[final]))
    assert expected[0]["publication_status"] == "HOLD"
    for rows in ([fault, rejected, final], [final, rejected, fault], [fault, final, rejected]):
        assert engine.score_fleet(dict(data, alerts=rows)) == expected
