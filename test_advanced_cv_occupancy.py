"""Tests for Advanced Computer Vision, Occlusion Re-ID, Zone Boundary Tolerance, & CV Analytics."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import create_app
from core.detector import TrackTemporalFilter, TrackedPerson, enhance_low_light
from core.simulator import ClassroomScenarioPlayer
from core.zones import ZoneManager, polygons_overlap


def test_occlusion_reassociation_and_never_double_counted() -> None:
    tf = TrackTemporalFilter(
        confirm_frames=2,
        max_missed_frames=5,
        box_smoothing=0.0,
        duplicate_iou_threshold=0.65,
        reid_iou_threshold=0.30,
        reid_center_dist_norm=0.12,
    )

    # Confirm person ID 1 at (200, 100, 280, 320)
    tf.step([{"track_id": 1, "bbox": (200, 100, 280, 320), "confidence": 0.88}], 640, 480)
    out = tf.step([{"track_id": 1, "bbox": (202, 100, 282, 320), "confidence": 0.90}], 640, 480)
    assert len(out) == 1 and out[0].track_id == 1

    # Person disappears behind an object for 2 frames (coasting)
    c1 = tf.step([], 640, 480)
    c2 = tf.step([], 640, 480)
    assert len(c1) == 1 and c1[0].coasting is True
    assert len(c2) == 1 and c2[0].coasting is True

    # Reappears with ByteTrack new raw ID=7 near previous position -> re-associated back to stable ID=1!
    reid_out = tf.step([{"track_id": 7, "bbox": (206, 102, 286, 322), "confidence": 0.86}], 640, 480)
    assert len(reid_out) == 1
    assert reid_out[0].track_id == 1
    assert reid_out[0].coasting is False
    stats = tf.get_stability_stats(reid_out)
    assert stats["reassociated_occlusions"] == 1

    # Duplicate/overlapping detections around the same person never count twice
    dup_out = tf.step(
        [
            {"track_id": 1, "bbox": (206, 102, 286, 322), "confidence": 0.91},
            {"track_id": 99, "bbox": (208, 104, 285, 320), "confidence": 0.72},
        ],
        640,
        480,
    )
    assert len(dup_out) == 1 and dup_out[0].track_id == 1


def test_zone_boundary_tolerance_transitions_and_overlap_validation(tmp_path: Path) -> None:
    zm = ZoneManager(tmp_path / "zones.json", boundary_tolerance=0.04, zone_confirm_frames=2)

    # Non-overlapping polygons save cleanly
    front_poly = [[0.1, 0.55], [0.9, 0.55], [0.9, 0.95], [0.1, 0.95]]
    back_poly = [[0.1, 0.10], [0.9, 0.10], [0.9, 0.50], [0.1, 0.50]]
    zm.save_zones(front_poly, back_poly)

    # Overlapping polygons must be rejected
    overlapping_back = [[0.1, 0.10], [0.9, 0.10], [0.9, 0.70], [0.1, 0.70]]
    assert polygons_overlap(front_poly, overlapping_back) is True
    with pytest.raises(ValueError, match="overlap"):
        zm.save_zones(front_poly, overlapping_back)

    # Degenerate collinear polygon rejected
    with pytest.raises(ValueError, match="degenerate"):
        zm.save_zones([[0.1, 0.1], [0.5, 0.1], [0.9, 0.1]], back_poly)

    # Person starts in Front (ny = 0.70 -> y2 = 336)
    p = TrackedPerson(1, (280, 180, 360, 336), 0.9, (320, 336), True, False, 5, 0)
    c_init = zm.assign_tracks([p], 640, 480)
    assert c_init["front"] == 1 and p.zone == "front"

    # Person moves slightly into gap near Front boundary (ny = 0.53 -> dist 0.02 <= tolerance 0.04) -> stays Front!
    p_edge = TrackedPerson(1, (280, 120, 360, 254), 0.9, (320, 254), True, False, 6, 0)
    zm.assign_tracks([p_edge], 640, 480)
    assert p_edge.zone == "front"

    # Person moves clearly into Back (ny = 0.30 -> y2 = 144) for zone_confirm_frames=2 -> transitions Front->Back
    p_back1 = TrackedPerson(1, (280, 40, 360, 144), 0.9, (320, 144), True, False, 7, 0)
    zm.assign_tracks([p_back1], 640, 480)
    assert p_back1.zone == "front"  # pending confirmation (1/2)
    p_back2 = TrackedPerson(1, (280, 40, 360, 144), 0.9, (320, 144), True, False, 8, 0)
    zm.assign_tracks([p_back2], 640, 480)
    assert p_back2.zone == "back"  # confirmed transition!

    # Move clearly back into Front for 2 frames -> Back->Front transition counted
    p_f1 = TrackedPerson(1, (280, 180, 360, 336), 0.9, (320, 336), True, False, 9, 0)
    p_f2 = TrackedPerson(1, (280, 180, 360, 336), 0.9, (320, 336), True, False, 10, 0)
    zm.assign_tracks([p_f1], 640, 480)
    zm.assign_tracks([p_f2], 640, 480)
    assert p_f2.zone == "front"

    za = zm.get_zone_analytics()
    assert za["transitions"] == {"front_to_back": 1, "back_to_front": 1, "total": 2}
    assert za["front_vs_back"]["front_share_pct"] > 0.0

    # Duplicate TrackedPerson entry with same track_id cannot be counted twice
    dup_counts = zm.assign_tracks([p_f2, p_f2], 640, 480)
    assert dup_counts["total"] == 1


def test_cv_analytics_endpoint_overlay_toggle_and_synthetic_accuracy(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    zones_path = tmp_path / "zones.json"
    app = create_app(
        settings_path=settings_path,
        zones_path=zones_path,
        energy_path=tmp_path / "energy.json",
        patterns_path=tmp_path / "patterns.json",
        alerts_path=tmp_path / "alerts.json",
        start_pipeline=False,
    )
    pipeline = app.config["PIPELINE"]
    client = app.test_client()

    # Configure scenario at stage 4 (synthetic 2-person classroom: 1 front, 1 back)
    assert client.post(
        "/api/settings",
        json={
            "camera": {"source_mode": "scenario"},
            "detection": {"confirm_frames": 2, "show_overlays": False, "zone_boundary_tolerance": 0.03},
        },
    ).status_code == 200

    player = ClassroomScenarioPlayer()
    for _ in range(3):
        frame, _ = player.render_at(17.0)
        tracks, metrics = pipeline.detector.detect_and_track(frame)
        counts = pipeline.zones.assign_tracks(tracks, 640, 480)
        pipeline.automation.step_occupancy(counts)
        annotated = pipeline.zones.draw_overlays(frame, tracks, counts, metrics, show_zones=False, show_tracks=False)
        assert annotated.shape == frame.shape
        with pipeline._state_lock:
            pipeline._latest_counts = counts
            pipeline._latest_metrics = metrics

    r_va = client.get("/api/vision_analytics")
    assert r_va.status_code == 200
    va = r_va.get_json()["vision_analytics"]
    assert va["is_software_measurement"] is True
    assert va["current_occupancy"] == 2
    assert va["front_occupancy"] == 1
    assert va["back_occupancy"] == 1
    assert va["max_observed_occupancy"] == 2
    assert va["average_occupancy"] > 0.0
    assert va["confidence_stats"]["overall_mean"] > 0.3
    assert va["tracking_stability"]["unique_track_ids_seen"] >= 2
    assert va["device"] in ("cpu", "cuda")
    assert va["show_overlays"] is False

    # Re-enable overlays & verify persistence
    assert client.post("/api/settings", json={"detection": {"show_overlays": True}}).status_code == 200
    assert client.get("/api/vision_analytics").get_json()["vision_analytics"]["show_overlays"] is True
    pipeline.stop()


def test_low_light_enhancement_and_gapless_default_zones(tmp_path: Path) -> None:
    import numpy as np

    dark = np.full((120, 160, 3), 25, dtype=np.uint8)
    dark[30:90, 60:100] = 45
    boosted, luma_dark, active_dark = enhance_low_light(dark)
    assert active_dark is True
    assert luma_dark < 60.0
    assert float(boosted.mean()) > float(dark.mean())

    bright = np.full((120, 160, 3), 180, dtype=np.uint8)
    same, luma_bright, active_bright = enhance_low_light(bright)
    assert active_bright is False
    assert luma_bright >= 170.0
    assert same is bright

    zm = ZoneManager(tmp_path / "zones.json")
    assert zm.classify_point(320, 240, 640, 480) in ("front", "back")
    assert zm.classify_point(320, 470, 640, 480) == "front"
    assert zm.classify_point(320, 20, 640, 480) == "back"
