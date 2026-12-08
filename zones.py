"""Polygon-based zone classification, boundary tolerance, transition tracking & overlap validation."""

from __future__ import annotations

import copy
import json
import math
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from core.config import ZONES_FILE
from core.detector import TrackedPerson


QUADRANT_IDS = ("front_left", "front_right", "back_left", "back_right")
QUADRANT_TO_LIGHT = {
    "front_left": "front_1",
    "front_right": "front_2",
    "back_left": "back_1",
    "back_right": "back_2",
}

DEFAULT_ZONES: dict[str, list[list[float]]] = {
    "front_left": [
        [0.0, 0.50],
        [0.50, 0.50],
        [0.50, 1.0],
        [0.0, 1.0],
    ],
    "front_right": [
        [0.50, 0.50],
        [1.0, 0.50],
        [1.0, 1.0],
        [0.50, 1.0],
    ],
    "back_left": [
        [0.0, 0.0],
        [0.50, 0.0],
        [0.50, 0.50],
        [0.0, 0.50],
    ],
    "back_right": [
        [0.50, 0.0],
        [1.0, 0.0],
        [1.0, 0.50],
        [0.50, 0.50],
    ],
    "front": [
        [0.0, 0.50],
        [1.0, 0.50],
        [1.0, 1.0],
        [0.0, 1.0],
    ],
    "back": [
        [0.0, 0.0],
        [1.0, 0.0],
        [1.0, 0.50],
        [0.0, 0.50],
    ],
}


def _clip_polygon_x(poly: list[list[float]], x_split: float, keep_left: bool) -> list[list[float]]:
    """Sutherland-Hodgman clip of polygon against vertical line x = x_split."""
    if len(poly) < 3:
        return []
    out: list[list[float]] = []
    n = len(poly)
    for i in range(n):
        cur = poly[i]
        nxt = poly[(i + 1) % n]
        cur_in = (cur[0] <= x_split + 1e-9) if keep_left else (cur[0] >= x_split - 1e-9)
        nxt_in = (nxt[0] <= x_split + 1e-9) if keep_left else (nxt[0] >= x_split - 1e-9)

        def _intersect(p1: list[float], p2: list[float]) -> list[float]:
            dx = p2[0] - p1[0]
            if abs(dx) <= 1e-12:
                return [clamp_norm(x_split), clamp_norm(p1[1])]
            t = (x_split - p1[0]) / dx
            y = p1[1] + t * (p2[1] - p1[1])
            return [clamp_norm(x_split), clamp_norm(y)]

        if cur_in and nxt_in:
            out.append([clamp_norm(nxt[0]), clamp_norm(nxt[1])])
        elif cur_in and not nxt_in:
            out.append(_intersect(cur, nxt))
        elif not cur_in and nxt_in:
            out.append(_intersect(cur, nxt))
            out.append([clamp_norm(nxt[0]), clamp_norm(nxt[1])])

    # Remove duplicate adjacent vertices
    dedup: list[list[float]] = []
    for pt in out:
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 1e-5:
            dedup.append(pt)
    if len(dedup) > 1 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 1e-5:
        dedup.pop()
    return dedup


def _split_front_back_to_quadrants(
    front_poly: list[list[float]], back_poly: list[list[float]]
) -> dict[str, list[list[float]]]:
    """Derive 4 non-overlapping quadrant polygons from front/back polygons."""
    fx_mid = 0.5 * (min(p[0] for p in front_poly) + max(p[0] for p in front_poly))
    bx_mid = 0.5 * (min(p[0] for p in back_poly) + max(p[0] for p in back_poly))
    fl = _clip_polygon_x(front_poly, fx_mid, True)
    fr = _clip_polygon_x(front_poly, fx_mid, False)
    bl = _clip_polygon_x(back_poly, bx_mid, True)
    br = _clip_polygon_x(back_poly, bx_mid, False)
    return {
        "front_left": fl if len(fl) >= 3 else copy.deepcopy(DEFAULT_ZONES["front_left"]),
        "front_right": fr if len(fr) >= 3 else copy.deepcopy(DEFAULT_ZONES["front_right"]),
        "back_left": bl if len(bl) >= 3 else copy.deepcopy(DEFAULT_ZONES["back_left"]),
        "back_right": br if len(br) >= 3 else copy.deepcopy(DEFAULT_ZONES["back_right"]),
    }


def _bounding_quad(poly_a: list[list[float]], poly_b: list[list[float]]) -> list[list[float]]:
    pts = poly_a + poly_b
    min_x = min(p[0] for p in pts)
    max_x = max(p[0] for p in pts)
    min_y = min(p[1] for p in pts)
    max_y = max(p[1] for p in pts)
    return [
        [clamp_norm(min_x), clamp_norm(min_y)],
        [clamp_norm(max_x), clamp_norm(min_y)],
        [clamp_norm(max_x), clamp_norm(max_y)],
        [clamp_norm(min_x), clamp_norm(max_y)],
    ]


def clamp_norm(val: float) -> float:
    return round(min(1.0, max(0.0, float(val))), 5)


def polygon_area(points: list[list[float]]) -> float:
    """Compute unsigned shoelace area in normalized [0,1]^2 space."""
    if len(points) < 3:
        return 0.0
    area = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def normalize_polygon(points: list[Any]) -> list[list[float]]:
    """Validate and normalize a polygon to [[x, y], ...] in [0.0, 1.0]."""
    if not isinstance(points, list) or len(points) < 3:
        raise ValueError("Each zone polygon must contain at least 3 vertices.")
    cleaned: list[list[float]] = []
    for pt in points:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError("Each polygon vertex must be a [x, y] pair.")
        nx, ny = float(pt[0]), float(pt[1])
        if math.isnan(nx) or math.isnan(ny) or math.isinf(nx) or math.isinf(ny):
            raise ValueError("Polygon vertex coordinates must be finite numbers.")
        cleaned.append([clamp_norm(nx), clamp_norm(ny)])
    if polygon_area(cleaned) < 1e-4:
        raise ValueError("Polygon area is too small or degenerate (vertices cannot be collinear).")
    return cleaned


def point_in_polygon(nx: float, ny: float, polygon: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon check with boundary inclusion in normalized coords."""
    if len(polygon) < 3:
        return False

    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]

        cross = (nx - x1) * (y2 - y1) - (ny - y1) * (x2 - x1)
        if abs(cross) <= 1e-9:
            if min(x1, x2) - 1e-9 <= nx <= max(x1, x2) + 1e-9 and min(y1, y2) - 1e-9 <= ny <= max(y1, y2) + 1e-9:
                return True

        intersects = ((y1 > ny) != (y2 > ny)) and (
            nx < (x2 - x1) * (ny - y1) / ((y2 - y1) if abs(y2 - y1) > 1e-12 else 1e-12) + x1
        )
        if intersects:
            inside = not inside
    return inside


def _point_in_polygon_strict(nx: float, ny: float, polygon: list[list[float]]) -> bool:
    """Strict interior check excluding polygon boundary edges."""
    if len(polygon) < 3:
        return False
    for i in range(len(polygon)):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % len(polygon)]
        if _point_segment_distance(nx, ny, x1, y1, x2, y2) <= 1e-7:
            return False
    return point_in_polygon(nx, ny, polygon)


def _point_segment_distance(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def distance_to_polygon(nx: float, ny: float, polygon: list[list[float]]) -> float:
    """Return 0.0 if inside polygon, else minimum Euclidean distance to polygon edges."""
    if point_in_polygon(nx, ny, polygon):
        return 0.0
    n = len(polygon)
    best = float("inf")
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        best = min(best, _point_segment_distance(nx, ny, x1, y1, x2, y2))
    return best


def _segments_strictly_intersect(
    a1: list[float], a2: list[float], b1: list[float], b2: list[float]
) -> bool:
    def orient(p: list[float], q: list[float], r: list[float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1 = orient(a1, a2, b1)
    o2 = orient(a1, a2, b2)
    o3 = orient(b1, b2, a1)
    o4 = orient(b1, b2, a2)
    eps = 1e-9
    return ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    )


def polygons_overlap(poly_a: list[list[float]], poly_b: list[list[float]]) -> bool:
    """Return True if two polygons share positive interior overlap area."""
    na, nb = len(poly_a), len(poly_b)
    for i in range(na):
        a1, a2 = poly_a[i], poly_a[(i + 1) % na]
        mid_a = [(a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5]
        if _point_in_polygon_strict(a1[0], a1[1], poly_b) or _point_in_polygon_strict(mid_a[0], mid_a[1], poly_b):
            return True
        for j in range(nb):
            b1, b2 = poly_b[j], poly_b[(j + 1) % nb]
            if _segments_strictly_intersect(a1, a2, b1, b2):
                return True
    for j in range(nb):
        b1, b2 = poly_b[j], poly_b[(j + 1) % nb]
        mid_b = [(b1[0] + b2[0]) * 0.5, (b1[1] + b2[1]) * 0.5]
        if _point_in_polygon_strict(b1[0], b1[1], poly_a) or _point_in_polygon_strict(mid_b[0], mid_b[1], poly_a):
            return True
    return False


class ZoneManager:
    """Thread-safe polygon zone classifier with boundary tolerance, transition tracking & JSON persistence."""

    def __init__(
        self,
        path: Path = ZONES_FILE,
        boundary_tolerance: float = 0.025,
        zone_confirm_frames: int = 2,
    ) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.boundary_tolerance = max(0.0, min(0.2, float(boundary_tolerance)))
        self.zone_confirm_frames = max(1, int(zone_confirm_frames))
        self._zones = self._load_or_create()

        # Per-track zone memory & transition statistics
        self._track_zone: dict[int, str] = {}
        self._pending_zone: dict[int, tuple[str, int]] = {}
        self._transitions_front_to_back: int = 0
        self._transitions_back_to_front: int = 0
        self._front_cum_count: int = 0
        self._back_cum_count: int = 0

    def update_params(self, boundary_tolerance: float, zone_confirm_frames: int) -> None:
        with self._lock:
            self.boundary_tolerance = max(0.0, min(0.2, float(boundary_tolerance)))
            self.zone_confirm_frames = max(1, int(zone_confirm_frames))

    def _load_or_create(self) -> dict[str, list[list[float]]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if all(k in raw for k in QUADRANT_IDS):
                    quads = {k: normalize_polygon(raw[k]) for k in QUADRANT_IDS}
                    has_ov = any(
                        polygons_overlap(quads[QUADRANT_IDS[i]], quads[QUADRANT_IDS[j]])
                        for i in range(4)
                        for j in range(i + 1, 4)
                    )
                    if not has_ov:
                        return {
                            **quads,
                            "front": normalize_polygon(raw["front"])
                            if "front" in raw
                            else _bounding_quad(quads["front_left"], quads["front_right"]),
                            "back": normalize_polygon(raw["back"])
                            if "back" in raw
                            else _bounding_quad(quads["back_left"], quads["back_right"]),
                        }
                elif "front" in raw and "back" in raw:
                    front = normalize_polygon(raw["front"])
                    back = normalize_polygon(raw["back"])
                    if not polygons_overlap(front, back):
                        quads = _split_front_back_to_quadrants(front, back)
                        return {**quads, "front": front, "back": back}
            except Exception:
                pass
        defaults = copy.deepcopy(DEFAULT_ZONES)
        self._write_file(defaults)
        return defaults

    def _write_file(self, data: dict[str, list[list[float]]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_zones(self) -> dict[str, list[list[float]]]:
        with self._lock:
            return copy.deepcopy(self._zones)

    def save_quadrant_zones(self, zones_map: dict[str, list[Any]]) -> dict[str, list[list[float]]]:
        """Validate and persist 4 independent polygons (front_left, front_right, back_left, back_right)."""
        cleaned = {k: normalize_polygon(zones_map[k]) for k in QUADRANT_IDS}
        for i in range(4):
            for j in range(i + 1, 4):
                ka, kb = QUADRANT_IDS[i], QUADRANT_IDS[j]
                if polygons_overlap(cleaned[ka], cleaned[kb]):
                    raise ValueError(f"Zone polygons '{ka}' and '{kb}' must not overlap.")
        validated = {
            **cleaned,
            "front": _bounding_quad(cleaned["front_left"], cleaned["front_right"]),
            "back": _bounding_quad(cleaned["back_left"], cleaned["back_right"]),
        }
        with self._lock:
            self._zones = validated
            self._track_zone.clear()
            self._pending_zone.clear()
            self._write_file(self._zones)
            return copy.deepcopy(self._zones)

    def save_zones(self, front: list[Any], back: list[Any]) -> dict[str, list[list[float]]]:
        norm_front = normalize_polygon(front)
        norm_back = normalize_polygon(back)
        if polygons_overlap(norm_front, norm_back):
            raise ValueError("Front and Back zone polygons must not overlap.")
        quads = _split_front_back_to_quadrants(norm_front, norm_back)
        validated = {**quads, "front": norm_front, "back": norm_back}
        with self._lock:
            self._zones = validated
            self._track_zone.clear()
            self._pending_zone.clear()
            self._write_file(self._zones)
            return copy.deepcopy(self._zones)

    def reset_zones(self) -> dict[str, list[list[float]]]:
        with self._lock:
            self._zones = copy.deepcopy(DEFAULT_ZONES)
            self._track_zone.clear()
            self._pending_zone.clear()
            self._write_file(self._zones)
            return copy.deepcopy(self._zones)

    @staticmethod
    def _quadrant_to_zone(quadrant: str) -> str:
        if quadrant in ("front_left", "front_right"):
            return "front"
        if quadrant in ("back_left", "back_right"):
            return "back"
        return "unassigned"

    def classify_quadrant(self, cx: float, y2: float, frame_width: int, frame_height: int) -> str:
        """Classify a pixel bottom-center point into one of 4 quadrants or 'unassigned'."""
        if frame_width <= 0 or frame_height <= 0:
            return "unassigned"
        nx = min(1.0, max(0.0, float(cx) / float(frame_width)))
        ny = min(1.0, max(0.0, float(y2) / float(frame_height)))
        with self._lock:
            for qk in QUADRANT_IDS:
                if point_in_polygon(nx, ny, self._zones[qk]):
                    return qk
        return "unassigned"

    def classify_point(self, cx: float, y2: float, frame_width: int, frame_height: int) -> str:
        """Classify a pixel bottom-center point into 'front', 'back', or 'unassigned'."""
        return self._quadrant_to_zone(self.classify_quadrant(cx, y2, frame_width, frame_height))

    def assign_tracks(
        self, tracks: list[TrackedPerson], frame_width: int, frame_height: int
    ) -> dict[str, int]:
        """Assign 4 quadrant polygons + front/back zones with boundary tolerance, ensuring each track is counted once."""
        counts = {"front": 0, "back": 0, "unassigned": 0, "total": 0}
        seen_ids: set[int] = set()

        with self._lock:
            for person in tracks:
                tid = int(person.track_id)
                if tid in seen_ids:
                    continue
                seen_ids.add(tid)

                nx = min(1.0, max(0.0, float(person.bottom_center[0]) / max(1, frame_width)))
                ny = min(1.0, max(0.0, float(person.bottom_center[1]) / max(1, frame_height)))
                raw_quad = self.classify_quadrant(person.bottom_center[0], person.bottom_center[1], frame_width, frame_height)

                prev_quad = self._track_zone.get(tid)
                if prev_quad is None:
                    assigned_quad = raw_quad
                    self._track_zone[tid] = assigned_quad
                    self._pending_zone.pop(tid, None)
                elif raw_quad == prev_quad:
                    assigned_quad = prev_quad
                    self._pending_zone.pop(tid, None)
                else:
                    if prev_quad in QUADRANT_IDS and (
                        distance_to_polygon(nx, ny, self._zones[prev_quad]) <= self.boundary_tolerance
                    ):
                        assigned_quad = prev_quad
                        self._pending_zone.pop(tid, None)
                    else:
                        cand, streak = self._pending_zone.get(tid, ("", 0))
                        streak = streak + 1 if cand == raw_quad else 1
                        if streak >= self.zone_confirm_frames:
                            prev_z = self._quadrant_to_zone(prev_quad)
                            new_z = self._quadrant_to_zone(raw_quad)
                            if prev_z == "front" and new_z == "back":
                                self._transitions_front_to_back += 1
                            elif prev_z == "back" and new_z == "front":
                                self._transitions_back_to_front += 1
                            assigned_quad = raw_quad
                            self._track_zone[tid] = assigned_quad
                            self._pending_zone.pop(tid, None)
                        else:
                            self._pending_zone[tid] = (raw_quad, streak)
                            assigned_quad = prev_quad

                assigned_zone = self._quadrant_to_zone(assigned_quad)
                person.quadrant = assigned_quad
                person.zone = assigned_zone
                counts[assigned_zone] += 1
                counts["total"] += 1

            self._front_cum_count += counts["front"]
            self._back_cum_count += counts["back"]

            if len(self._track_zone) > 500:
                stale = [k for k in self._track_zone if k not in seen_ids]
                for k in stale[:250]:
                    self._track_zone.pop(k, None)
                    self._pending_zone.pop(k, None)

        return counts

    def compute_quadrant_counts(
        self, tracks: list[TrackedPerson], frame_width: int, frame_height: int
    ) -> dict[str, int]:
        """Return light-mapped quadrant counts from calibrated 4-polygon assignments."""
        q_counts = {"front_1": 0, "front_2": 0, "back_1": 0, "back_2": 0}
        seen_ids: set[int] = set()
        for person in tracks:
            tid = int(person.track_id)
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
            lid = QUADRANT_TO_LIGHT.get(getattr(person, "quadrant", "unassigned"))
            if lid is not None:
                q_counts[lid] += 1
        return q_counts

    def get_zone_analytics(self) -> dict[str, Any]:
        with self._lock:
            total_zone_occ = self._front_cum_count + self._back_cum_count
            front_pct = round((self._front_cum_count / total_zone_occ) * 100.0, 1) if total_zone_occ > 0 else 0.0
            back_pct = round((self._back_cum_count / total_zone_occ) * 100.0, 1) if total_zone_occ > 0 else 0.0
            return {
                "boundary_tolerance": self.boundary_tolerance,
                "zone_confirm_frames": self.zone_confirm_frames,
                "transitions": {
                    "front_to_back": self._transitions_front_to_back,
                    "back_to_front": self._transitions_back_to_front,
                    "total": self._transitions_front_to_back + self._transitions_back_to_front,
                },
                "front_vs_back": {
                    "front_samples": self._front_cum_count,
                    "back_samples": self._back_cum_count,
                    "front_share_pct": front_pct,
                    "back_share_pct": back_pct,
                },
            }

    def draw_overlays(
        self,
        frame: np.ndarray,
        tracks: list[TrackedPerson],
        counts: dict[str, int],
        metrics: dict[str, Any],
        show_zones: bool = True,
        show_tracks: bool = True,
    ) -> np.ndarray:
        """Render polygon zones, bounding boxes, tracking IDs, confidences, and anchors."""
        if not show_zones and not show_tracks:
            return frame
        canvas = frame.copy()
        h, w = canvas.shape[:2]

        if show_zones:
            zones = self.get_zones()
            overlay = canvas.copy()
            zone_styles = {
                "front_left": ((56, 189, 248), "FRONT LEFT (F1)"),
                "front_right": ((14, 165, 233), "FRONT RIGHT (F2)"),
                "back_left": ((168, 85, 247), "BACK LEFT (B1)"),
                "back_right": ((217, 70, 239), "BACK RIGHT (B2)"),
            }
            for zone_name, (color_rgb, title) in zone_styles.items():
                if zone_name not in zones:
                    continue
                bgr = (color_rgb[2], color_rgb[1], color_rgb[0])
                pts = np.array(
                    [[int(p[0] * w), int(p[1] * h)] for p in zones[zone_name]], dtype=np.int32
                )
                cv2.fillPoly(overlay, [pts], bgr)
                cv2.polylines(canvas, [pts], isClosed=True, color=bgr, thickness=2)
                if len(pts) > 0:
                    lx, ly = int(pts[0][0]) + 8, max(44, int(pts[0][1]) + 20)
                    cv2.putText(
                        canvas, title, (lx, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.44, bgr, 1, cv2.LINE_AA
                    )
            cv2.addWeighted(overlay, 0.16, canvas, 0.84, 0, canvas)

        if show_tracks:
            quad_colors = {
                "front_left": (248, 189, 56),
                "front_right": (233, 165, 14),
                "back_left": (247, 85, 168),
                "back_right": (239, 70, 217),
                "front": (248, 189, 56),
                "back": (247, 85, 168),
                "unassigned": (148, 163, 184),
            }

            q_tally = {"front_left": 0, "front_right": 0, "back_left": 0, "back_right": 0}
            for person in tracks:
                x1, y1, x2, y2 = person.bbox
                bc_x, bc_y = person.bottom_center
                q_tag = getattr(person, "quadrant", person.zone)
                if q_tag in q_tally:
                    q_tally[q_tag] += 1
                color = quad_colors.get(q_tag, (0, 255, 0))
                cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
                cv2.circle(canvas, (bc_x, bc_y), 5, (0, 255, 180), -1)
                cv2.circle(canvas, (bc_x, bc_y), 7, (15, 23, 42), 1)

                state_tag = "~" if person.coasting else ""
                label = f"ID {person.track_id}{state_tag} | {q_tag.upper()} | {person.confidence:.2f}"
                (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
                label_y = max(th + 8, y1 - 4)
                cv2.rectangle(canvas, (x1, label_y - th - 6), (x1 + tw + 8, label_y + 2), color, -1)
                cv2.putText(
                    canvas,
                    label,
                    (x1 + 4, label_y - 2),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.46,
                    (15, 23, 42),
                    1,
                    cv2.LINE_AA,
                )

            low_light_tag = " | LOW-LIGHT" if metrics.get("low_light_active") else ""
            hud = (
                f"FL:{q_tally['front_left']} FR:{q_tally['front_right']} "
                f"BL:{q_tally['back_left']} BR:{q_tally['back_right']} Total:{counts['total']} | "
                f"{metrics.get('fps', 0.0):.1f} FPS ({metrics.get('inference_ms', 0.0):.1f} ms){low_light_tag}"
            )
            cv2.rectangle(canvas, (0, 0), (w, 30), (15, 23, 42), -1)
            cv2.putText(
                canvas, hud, (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (226, 232, 240), 1, cv2.LINE_AA
            )
        return canvas
