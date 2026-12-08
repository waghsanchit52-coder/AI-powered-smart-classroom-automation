"""Repeatable hardware-free classroom walkthrough & Presentation Mode generator."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np


STAGE_DEFINITIONS: list[dict[str, Any]] = [
    {
        "stage": 1,
        "start_sec": 0.0,
        "end_sec": 3.0,
        "title": "Stage 1/5: Empty Classroom",
        "explanation": (
            "All zones are unoccupied (0 detected). In AUTO mode, all four virtual lights remain OFF "
            "to eliminate standby waste."
        ),
        "expected_lights": {"front_1": False, "front_2": False, "back_1": False, "back_2": False},
    },
    {
        "stage": 2,
        "start_sec": 3.0,
        "end_sec": 8.5,
        "title": "Stage 2/5: Person A in Front Zone",
        "explanation": (
            "Person A enters the Front Zone. YOLOv8 + ByteTrack assigns a persistent Track ID; after "
            "temporal confirmation and ON delay, Front Light 1 & 2 switch ON while Back lights stay OFF."
        ),
        "expected_lights": {"front_1": True, "front_2": True, "back_1": False, "back_2": False},
    },
    {
        "stage": 3,
        "start_sec": 8.5,
        "end_sec": 14.5,
        "title": "Stage 3/5: Person A Moving Front -> Back",
        "explanation": (
            "Person A walks from Front to Back Zone. Boundary tolerance prevents jitter; Back Light 1 & 2 "
            "turn ON while Front lights hold through OFF hysteresis before shutting off."
        ),
        "expected_lights": {"front_1": False, "front_2": False, "back_1": True, "back_2": True},
    },
    {
        "stage": 4,
        "start_sec": 14.5,
        "end_sec": 21.0,
        "title": "Stage 4/5: Both Front & Back Zones Occupied",
        "explanation": (
            "Person B enters the Front Zone while Person A remains in Back. Both zones are occupied, "
            "all four virtual lights are ON, and energy/pattern analytics record dual-zone usage."
        ),
        "expected_lights": {"front_1": True, "front_2": True, "back_1": True, "back_2": True},
    },
    {
        "stage": 5,
        "start_sec": 21.0,
        "end_sec": 28.0,
        "title": "Stage 5/5: Classroom Vacated (Hysteresis Hold -> OFF)",
        "explanation": (
            "All occupants exit. Grace TTL and OFF-delay hysteresis prevent premature flicker before "
            "safely turning all four virtual lights OFF."
        ),
        "expected_lights": {"front_1": False, "front_2": False, "back_1": False, "back_2": False},
    },
]

CASE_DEFINITIONS: dict[str, dict[str, Any]] = {
    "walkthrough": {
        "label": "Walkthrough (5-Stage)",
        "specs": None,
        "expected_lights": None,
    },
    "quadrant_loop": {
        "label": "4-Quadrant Auto Loop (FL -> FR -> BL -> BR -> All)",
        "specs": None,
        "expected_lights": None,
    },
    "empty": {
        "label": "Case: Empty Classroom (All OFF)",
        "specs": [],
        "expected_lights": {"front_1": False, "front_2": False, "back_1": False, "back_2": False},
    },
    "front_left": {
        "label": "Case: Front Left Occupied (Front 1 ON)",
        "specs": [{"id": 1, "nx": 0.26, "ny": 0.84, "h_ratio": 0.48}],
        "expected_lights": {"front_1": True, "front_2": False, "back_1": False, "back_2": False},
    },
    "front_right": {
        "label": "Case: Front Right Occupied (Front 2 ON)",
        "specs": [{"id": 1, "nx": 0.74, "ny": 0.84, "h_ratio": 0.48}],
        "expected_lights": {"front_1": False, "front_2": True, "back_1": False, "back_2": False},
    },
    "back_left": {
        "label": "Case: Back Left Occupied (Back 1 ON)",
        "specs": [{"id": 1, "nx": 0.28, "ny": 0.38, "h_ratio": 0.30}],
        "expected_lights": {"front_1": False, "front_2": False, "back_1": True, "back_2": False},
    },
    "back_right": {
        "label": "Case: Back Right Occupied (Back 2 ON)",
        "specs": [{"id": 1, "nx": 0.72, "ny": 0.38, "h_ratio": 0.30}],
        "expected_lights": {"front_1": False, "front_2": False, "back_1": False, "back_2": True},
    },
    "all": {
        "label": "Case: All 4 Quadrants Occupied (All ON)",
        "specs": [
            {"id": 1, "nx": 0.26, "ny": 0.84, "h_ratio": 0.48},
            {"id": 2, "nx": 0.74, "ny": 0.84, "h_ratio": 0.48},
            {"id": 3, "nx": 0.28, "ny": 0.38, "h_ratio": 0.30},
            {"id": 4, "nx": 0.72, "ny": 0.38, "h_ratio": 0.30},
        ],
        "expected_lights": {"front_1": True, "front_2": True, "back_1": True, "back_2": True},
    },
}


def _load_person_patch() -> Optional[np.ndarray]:
    """Extract a clean real-person bounding-box crop from ultralytics bundled assets if available."""
    try:
        import ultralytics

        assets = Path(ultralytics.__file__).resolve().parent / "assets"
        zidane = assets / "zidane.jpg"
        if zidane.exists():
            img = cv2.imread(str(zidane))
            if img is not None:
                h, w = img.shape[:2]
                x1, y1 = int(w * 0.14), int(h * 0.06)
                x2, y2 = int(w * 0.56), int(h * 0.96)
                crop = img[y1:y2, x1:x2]
                if crop.size > 0:
                    return crop
    except Exception:
        pass
    return None


def _draw_person_sprite(
    canvas: np.ndarray,
    patch: Optional[np.ndarray],
    cx: int,
    bottom_y: int,
    target_height: int,
    tint_shift: int = 0,
) -> None:
    """Paste a scaled person sprite (or fallback silhouette) anchored at bottom-center (cx, bottom_y)."""
    h, w = canvas.shape[:2]
    target_height = max(60, target_height)

    if patch is not None:
        ph, pw = patch.shape[:2]
        scale = target_height / float(ph)
        target_w = max(32, int(round(pw * scale)))
        resized = cv2.resize(patch, (target_w, target_height))
        if tint_shift != 0:
            resized = np.clip(resized.astype(np.int16) + tint_shift, 0, 255).astype(np.uint8)
        x1 = cx - target_w // 2
        y1 = bottom_y - target_height
        x2 = x1 + target_w
        y2 = bottom_y

        sx1 = max(0, -x1)
        sy1 = max(0, -y1)
        dx1 = max(0, x1)
        dy1 = max(0, y1)
        dx2 = min(w, x2)
        dy2 = min(h, y2)
        if dx2 > dx1 and dy2 > dy1:
            canvas[dy1:dy2, dx1:dx2] = resized[sy1 : sy1 + (dy2 - dy1), sx1 : sx1 + (dx2 - dx1)]
        return

    body_w = max(30, int(target_height * 0.36))
    head_r = max(10, int(target_height * 0.11))
    top_y = bottom_y - target_height
    cv2.circle(canvas, (cx, top_y + head_r), head_r, (210, 195, 185), -1)
    cv2.rectangle(
        canvas,
        (cx - body_w // 2, top_y + head_r * 2 + 2),
        (cx + body_w // 2, bottom_y - int(target_height * 0.35)),
        (160, 110, 80),
        -1,
    )
    cv2.rectangle(
        canvas,
        (cx - body_w // 3, bottom_y - int(target_height * 0.35)),
        (cx + body_w // 3, bottom_y),
        (60, 60, 75),
        -1,
    )


class ClassroomScenarioPlayer:
    """Thread-safe 5-stage classroom walkthrough supporting start, pause, resume, reset, and stage jump."""

    CYCLE_SECONDS = 28.0

    def __init__(self, width: int = 640, height: int = 480) -> None:
        self._lock = threading.RLock()
        self.width = width
        self.height = height
        self._patch = _load_person_patch()
        self._anchor_monotonic: float = time.monotonic()
        self._paused: bool = False
        self._paused_elapsed: float = 0.0
        self._active_case: str = "walkthrough"

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._paused = False
            self._paused_elapsed = 0.0
            self._anchor_monotonic = time.monotonic()
            self._active_case = "walkthrough"
            return self.get_state()

    def set_case(self, case_name: str) -> dict[str, Any]:
        key = str(case_name or "").strip().lower()
        if key not in CASE_DEFINITIONS:
            raise ValueError(
                f"Unsupported test case '{case_name}'. Expected one of {list(CASE_DEFINITIONS.keys())}."
            )
        with self._lock:
            self._active_case = key
            self._paused = False
            self._paused_elapsed = 0.0
            self._anchor_monotonic = time.monotonic()
            return self.get_state()

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if not self._paused:
                self._paused_elapsed = self._current_elapsed_locked()
                self._paused = True
            return self.get_state()

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self._paused:
                self._anchor_monotonic = time.monotonic() - self._paused_elapsed
                self._paused = False
            return self.get_state()

    def jump_to_stage(self, stage_num: int) -> dict[str, Any]:
        if not (1 <= int(stage_num) <= len(STAGE_DEFINITIONS)):
            raise ValueError("Stage must be between 1 and 5.")
        stage = STAGE_DEFINITIONS[int(stage_num) - 1]
        # Jump slightly past start of stage so motion/occupancy settles cleanly
        target_elapsed = float(stage["start_sec"]) + (1.6 if stage_num in (2, 4) else 2.6 if stage_num == 3 else 0.5)
        with self._lock:
            self._active_case = "walkthrough"
            self._paused_elapsed = target_elapsed
            self._anchor_monotonic = time.monotonic() - target_elapsed
            return self.get_state()

    def _current_elapsed_locked(self) -> float:
        if self._paused:
            return self._paused_elapsed % self.CYCLE_SECONDS
        return (time.monotonic() - self._anchor_monotonic) % self.CYCLE_SECONDS

    @staticmethod
    def stage_info_at(elapsed_sec: float) -> dict[str, Any]:
        t = elapsed_sec % ClassroomScenarioPlayer.CYCLE_SECONDS
        for st in STAGE_DEFINITIONS:
            if st["start_sec"] <= t < st["end_sec"]:
                return st
        return STAGE_DEFINITIONS[-1]

    @staticmethod
    def describe_stage(t: float) -> tuple[str, list[dict[str, float]]]:
        """Return (stage_label, normalized_person_specs) for elapsed cycle time t in [0, 28)."""
        t = t % ClassroomScenarioPlayer.CYCLE_SECONDS
        if t < 3.0:
            return "Stage 1/5: Empty Classroom", []
        if t < 8.5:
            alpha = min(1.0, (t - 3.0) / 1.5)
            nx = 0.25 + 0.20 * alpha
            return "Stage 2/5: Person A in Front Zone", [
                {"id": 1, "nx": nx, "ny": 0.84, "h_ratio": 0.48}
            ]
        if t < 14.5:
            alpha = min(1.0, (t - 8.5) / 2.5)
            ny = 0.84 - (0.84 - 0.38) * alpha
            h_ratio = 0.48 - (0.48 - 0.30) * alpha
            return "Stage 3/5: Person A Moving Front -> Back", [
                {"id": 1, "nx": 0.45, "ny": ny, "h_ratio": h_ratio}
            ]
        if t < 21.0:
            alpha = min(1.0, (t - 14.5) / 1.5)
            bx = 0.78 - 0.14 * alpha
            return "Stage 4/5: Both Front & Back Zones Occupied", [
                {"id": 1, "nx": 0.42, "ny": 0.38, "h_ratio": 0.30},
                {"id": 2, "nx": bx, "ny": 0.84, "h_ratio": 0.48},
            ]
        return "Stage 5/5: Classroom Vacated (Hysteresis Hold -> OFF)", []

    @staticmethod
    def describe_quadrant_loop(t: float) -> tuple[str, list[dict[str, float]]]:
        """Cycle through Empty -> Front Left -> Front Right -> Back Left -> Back Right -> All 4."""
        step_t = t % 24.0
        if step_t < 3.0:
            return "4-Quadrant Loop (1/6): Empty Classroom", []
        if step_t < 7.0:
            return "4-Quadrant Loop (2/6): Front Left (F1 ON)", [{"id": 1, "nx": 0.26, "ny": 0.84, "h_ratio": 0.48}]
        if step_t < 11.0:
            return "4-Quadrant Loop (3/6): Front Right (F2 ON)", [{"id": 2, "nx": 0.74, "ny": 0.84, "h_ratio": 0.48}]
        if step_t < 15.0:
            return "4-Quadrant Loop (4/6): Back Left (B1 ON)", [{"id": 3, "nx": 0.28, "ny": 0.38, "h_ratio": 0.30}]
        if step_t < 19.0:
            return "4-Quadrant Loop (5/6): Back Right (B2 ON)", [{"id": 4, "nx": 0.72, "ny": 0.38, "h_ratio": 0.30}]
        return "4-Quadrant Loop (6/6): All 4 Quadrants ON", list(CASE_DEFINITIONS["all"]["specs"])

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            elapsed = self._current_elapsed_locked()
            info = self.stage_info_at(elapsed)
            case_info = CASE_DEFINITIONS.get(self._active_case, CASE_DEFINITIONS["walkthrough"])
            if self._active_case == "quadrant_loop":
                q_label, _ = self.describe_quadrant_loop(elapsed)
                return {
                    "paused": self._paused,
                    "active_case": self._active_case,
                    "elapsed_sec": round(elapsed % 24.0, 2),
                    "cycle_seconds": 24.0,
                    "progress_pct": round(((elapsed % 24.0) / 24.0) * 100.0, 1),
                    "stage_index": 0,
                    "stage_title": q_label,
                    "stage_explanation": "Cycling through all 4 classroom blocks (Front Left, Front Right, Back Left, Back Right) independently.",
                    "expected_lights": {"front_1": False, "front_2": False, "back_1": False, "back_2": False},
                    "stages": [
                        {"stage": s["stage"], "title": s["title"], "start_sec": s["start_sec"], "end_sec": s["end_sec"]}
                        for s in STAGE_DEFINITIONS
                    ],
                    "cases": [{"id": k, "label": v["label"]} for k, v in CASE_DEFINITIONS.items()],
                }
            is_fixed_case = self._active_case != "walkthrough"
            return {
                "paused": self._paused,
                "active_case": self._active_case,
                "elapsed_sec": round(elapsed, 2),
                "cycle_seconds": self.CYCLE_SECONDS,
                "progress_pct": 100.0 if is_fixed_case else round((elapsed / self.CYCLE_SECONDS) * 100.0, 1),
                "stage_index": 0 if is_fixed_case else info["stage"],
                "stage_title": case_info["label"] if is_fixed_case else info["title"],
                "stage_explanation": (
                    f"Single-quadrant Hardware-Free Test ({case_info['label']}) driving 4-light AUTO control."
                    if is_fixed_case
                    else info["explanation"]
                ),
                "expected_lights": dict(case_info["expected_lights"] if is_fixed_case else info["expected_lights"]),
                "stages": [
                    {"stage": s["stage"], "title": s["title"], "start_sec": s["start_sec"], "end_sec": s["end_sec"]}
                    for s in STAGE_DEFINITIONS
                ],
                "cases": [{"id": k, "label": v["label"]} for k, v in CASE_DEFINITIONS.items()],
            }

    def render_at(self, elapsed_sec: float, case_name: Optional[str] = None) -> tuple[np.ndarray, str]:
        """Render a deterministic BGR classroom frame at elapsed_sec or for a fixed quadrant test case."""
        w, h = self.width, self.height
        canvas = np.zeros((h, w, 3), dtype=np.uint8)
        canvas[: int(h * 0.28), :] = (210, 205, 198)
        canvas[int(h * 0.28) :, :] = (168, 174, 182)
        cv2.line(canvas, (0, int(h * 0.28)), (w, int(h * 0.28)), (120, 125, 132), 2)
        cv2.line(canvas, (int(w * 0.14), int(h * 0.28)), (0, h), (138, 144, 152), 1)
        cv2.line(canvas, (int(w * 0.86), int(h * 0.28)), (w, h), (138, 144, 152), 1)

        active_case = case_name or "walkthrough"
        case_def = CASE_DEFINITIONS.get(active_case)
        if active_case == "quadrant_loop":
            stage_label, specs = self.describe_quadrant_loop(elapsed_sec)
        elif case_def is not None and case_def["specs"] is not None:
            stage_label = str(case_def["label"])
            specs = list(case_def["specs"])
        else:
            stage_label, specs = self.describe_stage(elapsed_sec)
        for spec in specs:
            cx = int(round(spec["nx"] * w))
            by = int(round(spec["ny"] * h))
            ph = int(round(spec["h_ratio"] * h))
            shift = -15 if spec["id"] in (2, 4) else 0
            _draw_person_sprite(canvas, self._patch, cx, by, ph, tint_shift=shift)

        cv2.rectangle(canvas, (0, h - 28), (w, h), (28, 22, 16), -1)
        cv2.putText(
            canvas,
            f"HARDWARE-FREE TEST | {stage_label}",
            (12, h - 9),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (240, 230, 210),
            1,
            cv2.LINE_AA,
        )
        return canvas, stage_label

    def read_frame(self) -> np.ndarray:
        with self._lock:
            elapsed = self._current_elapsed_locked()
            active_case = self._active_case
        frame, _ = self.render_at(elapsed, case_name=active_case)
        return frame


def write_recorded_scenario_video(output_path: Path, fps: float = 10.0) -> Path:
    """Create a repeatable recorded MP4 classroom video for file-based pipeline tests."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    player = ClassroomScenarioPlayer(width=640, height=480)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(output_path), fourcc, fps, (640, 480))
    total_frames = int(ClassroomScenarioPlayer.CYCLE_SECONDS * fps)
    for idx in range(total_frames):
        frame, _ = player.render_at(idx / fps)
        writer.write(frame)
    writer.release()
    return output_path
