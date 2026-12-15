"""Video of a local (Python world) run, drawn from its own trajectory: a top view of the road, the ego and the other cars.

The local world of a handed-over scenario (handoff.xsim) is a vehicle model, not a 3D simulator, so there is no camera to film.
This draws what that run computed, tick by tick (s, lateral offset, heading; each car's gap and lateral offset), on the
scenario's own road (handoff.xsim.common.Road), north-up, following the ego. Nothing is added or smoothed: one frame per
simulation tick. The overlay says "drawn from the trajectory", so it is never mistaken for a simulator recording.

Pure Python (no numpy/PIL): polygons are scan-filled into an RGB buffer and piped to ffmpeg (handoff.videos.encode adds the label).
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

W, H = 960, 540
GRASS, ASPHALT, LINE, EGO, CAR, TRAIL, OUTLINE = (58, 92, 52), (70, 72, 76), (235, 235, 230), (40, 120, 230), (220, 60, 50), (120, 170, 250), (15, 15, 15)


class Canvas:
    def __init__(self, w: int, h: int, color: tuple[int, int, int]) -> None:
        self.w, self.h = w, h
        self.buf = bytearray(bytes(color) * (w * h))

    def poly(self, pts: list[tuple[float, float]], color: tuple[int, int, int]) -> None:
        """Even-odd scanline fill of a polygon given in pixel coordinates."""
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        y0, y1 = max(0, int(math.floor(min(ys)))), min(self.h - 1, int(math.ceil(max(ys))))
        px = bytes(color)
        n = len(pts)
        for y in range(y0, y1 + 1):
            yc = y + 0.5
            xs = []
            for i in range(n):
                (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
                if (ay <= yc < by) or (by <= yc < ay):
                    xs.append(ax + (yc - ay) * (bx - ax) / (by - ay))
            xs.sort()
            row = y * self.w
            for k in range(0, len(xs) - 1, 2):
                a, b = max(0, int(round(xs[k]))), min(self.w, int(round(xs[k + 1])))
                if b > a:
                    self.buf[(row + a) * 3:(row + b) * 3] = px * (b - a)

    def crop(self, x0: int, y0: int, w: int, h: int, fill: tuple[int, int, int]) -> "Canvas":
        out = Canvas(w, h, fill)
        for y in range(h):
            sy = y0 + y
            if not 0 <= sy < self.h:
                continue
            a, b = max(0, x0), min(self.w, x0 + w)
            if b <= a:
                continue
            out.buf[(y * w + a - x0) * 3:(y * w + b - x0) * 3] = self.buf[(sy * self.w + a) * 3:(sy * self.w + b) * 3]
        return out


def _rect(cx: float, cy: float, heading: float, length: float, width: float) -> list[tuple[float, float]]:
    c, s = math.cos(heading), math.sin(heading)
    out = []
    for dx, dy in ((length / 2, width / 2), (length / 2, -width / 2), (-length / 2, -width / 2), (-length / 2, width / 2)):
        out.append((cx + dx * c - dy * s, cy + dx * s + dy * c))
    return out


def frames(run: dict, road) -> tuple[list[bytes], dict]:
    """One RGB frame (W x H) per tick of the run. Returns the frames and what was drawn (for frames.json)."""
    ticks = run.get("ticks") or []
    if not ticks:
        raise ValueError("궤적(ticks)이 없는 실행이라 그릴 수 없어요")
    veh = ((run.get("xsim") or {}).get("vehicle") or {})
    ego_l, ego_w = float(veh.get("length") or 4.9), float(veh.get("width") or 2.1)
    car_l, car_w = 4.8, 2.1
    right, left = road.edge()
    s_lo = max(0.0, min(t["s"] for t in ticks) - 40.0)
    s_hi = min(road.length, max(t["s"] + max((c.get("gap", 0.0) for c in (t.get("cars") or {}).values()), default=0.0) for t in ticks) + 40.0)
    samples = [road.pose(s, e) for s in [s_lo + i for i in range(int(s_hi - s_lo) + 1)] for e in (right - 3, left + 3)]
    xs, ys = [p[0] for p in samples], [p[1] for p in samples]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    scale = min(8.0, 2600.0 / span)  # px per metre; the canvas stays under ~3.6k px
    margin = max(W, H)
    cw, ch = int((max(xs) - min(xs)) * scale) + 2 * margin, int((max(ys) - min(ys)) * scale) + 2 * margin
    ox, oy = min(xs), max(ys)

    def px(x: float, y: float) -> tuple[float, float]:  # north-up: image y grows downwards
        return (x - ox) * scale + margin, (oy - y) * scale + margin

    bg = Canvas(cw, ch, GRASS)
    step = 1.0
    s = s_lo
    while s < s_hi:
        a, b = s, min(s + step, s_hi)
        quad = [px(*road.pose(a, right)[:2]), px(*road.pose(b, right)[:2]), px(*road.pose(b, left)[:2]), px(*road.pose(a, left)[:2])]
        bg.poly(quad, ASPHALT)
        s = b
    w = road.lane_width
    bounds = [right + k * w for k in range(1, int(round((left - right) / w)))]
    s = s_lo
    while s < s_hi:
        for e in (right + 0.15, left - 0.15):  # solid edge lines
            b = min(s + step, s_hi)
            bg.poly([px(*road.pose(s, e - 0.08)[:2]), px(*road.pose(b, e - 0.08)[:2]), px(*road.pose(b, e + 0.08)[:2]), px(*road.pose(s, e + 0.08)[:2])], LINE)
        if (s - s_lo) % 9.0 < 3.0:  # dashed lane lines: 3 m of every 9 m
            b = min(s + step, s_hi)
            for e in bounds:
                bg.poly([px(*road.pose(s, e - 0.07)[:2]), px(*road.pose(b, e - 0.07)[:2]), px(*road.pose(b, e + 0.07)[:2]), px(*road.pose(s, e + 0.07)[:2])], LINE)
        s += step

    out, trail = [], []
    for i, t in enumerate(ticks):
        ex, ey, h = road.pose(t["s"], t["e_y"])
        heading = h + float(t.get("e_psi") or 0.0)
        cx, cy = px(ex, ey)
        x0, y0 = int(cx - W * 0.4), int(cy - H / 2)
        frame = bg.crop(x0, y0, W, H, GRASS)
        to_f = lambda p: (p[0] - x0, p[1] - y0)  # noqa: E731
        if i % 4 == 0:
            trail.append((cx, cy))
        for tx, ty in trail[-60:]:
            frame.poly([to_f((tx - 2, ty - 2)), to_f((tx + 2, ty - 2)), to_f((tx + 2, ty + 2)), to_f((tx - 2, ty + 2))], TRAIL)
        for car in (t.get("cars") or {}).values():
            cs = t["s"] + float(car.get("gap", 0.0)) + (ego_l + car_l) / 2
            ce = t["e_y"] + float(car.get("lateral", 0.0))
            ox_, oy_, oh = road.pose(cs, ce)
            q = [to_f(px(*p)) for p in _rect(ox_, oy_, oh, car_l, car_w)]
            frame.poly([to_f(px(*p)) for p in _rect(ox_, oy_, oh, car_l + 0.3, car_w + 0.3)], OUTLINE)
            frame.poly(q, CAR)
        frame.poly([to_f(px(*p)) for p in _rect(ex, ey, heading, ego_l + 0.3, ego_w + 0.3)], OUTLINE)
        frame.poly([to_f(px(*p)) for p in _rect(ex, ey, heading, ego_l, ego_w)], EGO)
        nose = _rect(ex + math.cos(heading) * ego_l * 0.3, ey + math.sin(heading) * ego_l * 0.3, heading, ego_l * 0.3, ego_w * 0.6)
        frame.poly([to_f(px(*p)) for p in nose], (200, 225, 255))
        out.append(bytes(frame.buf))
    return out, {"scale_px_per_m": round(scale, 2), "view": "top view, north up, following the ego", "ticks": len(ticks)}


def render(run: dict, road, out: Path, *, meta: dict) -> Path:
    """Frames -> H.264 MP4 at the simulation rate, with the platform's label (handoff.videos.encode)."""
    from handoff import videos

    exe = videos.ffmpeg()
    if exe is None:
        raise RuntimeError("ffmpeg가 없어요")
    pics, _ = frames(run, road)
    with tempfile.TemporaryDirectory(prefix="topview-") as tmp:
        raw = Path(tmp) / "raw.mp4"
        proc = subprocess.Popen([exe, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(meta["fps"]), "-i", "-",
                                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p", str(raw)], stdin=subprocess.PIPE)
        assert proc.stdin is not None
        for p in pics:
            proc.stdin.write(p)
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg가 로컬 궤적 영상을 만들지 못했어요")
        videos.encode(raw, "", meta, out)
    return out
