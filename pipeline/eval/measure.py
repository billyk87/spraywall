#!/usr/bin/env python3
"""Independent measurement + visual audit harness for spray-wall hold outlines.

This file is deliberately self-contained: it does not import the solver pipeline
(scratch/lasso-v4/core, guides/, out/) so a solver author cannot grade themselves.
All image measurements are made on the clean HIRES reference
(scratch/lasso-v4/out/clean/clean_hi.png, 2x canonical) by default and reported
in canonical px. scratch/spraywall-v3/rectified_hi.png is colour-passed (fake
hold interiors) and must not be used.

Primary contract:
    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 eval/measure.py \
        --polys <file> --out eval/report_<name>

--polys accepts any of:
  * projects/spraywall-dev/holds.json        (dict with "holds", each has "d")
  * {"results":[{"hold_id","predicted_polygon",...}, ...]}   (agent output)
  * [{"hold_id": 1, "polygon": [[x,y], ...]}, ...]           (generic list)
  * {"1": [[x,y], ...], ...}                                  (id -> polygon map)
Coordinates are canonical 1584x2000 px.

Outputs (all under --out):
  metrics.json      every per-hold metric + wall-level distribution summary
  metrics.csv       flat table
  REPORT.md         human report (baseline numbers, thresholds, worst holds)
  sheet_worst.png   worst-N contact sheet  (photo | candidate | current)
  sheet_random.png  stratified random contact sheet
  overview.png      whole-wall overlay
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

# --------------------------------------------------------------------------- #
# Contract constants
# --------------------------------------------------------------------------- #

CANON_W, CANON_H = 1584, 2000          # canonical space (CONTRACT.md)
HIRES_W, HIRES_H = 3168, 4000          # HIRES = 2x canonical
HIRES_SCALE = 2.0

# sample spacing on the outline, canonical px (task: every ~2 canonical px)
SAMPLE_STEP_CANON = 2.0
# edge-support search half-window, canonical px (task: within 1.5 px)
SUPPORT_HALF_WINDOW = 1.5
# offset search half-window, canonical px. Wider than the support window so a
# systematically displaced outline still yields a measurable signed offset;
# still small relative to hold radii (median r ~= 17 canonical px).
OFFSET_HALF_WINDOW = 3.0
# profile sampling step, canonical px (0.25 HIRES px)
PROFILE_STEP_CANON = 0.125
# two-sided contrast sampling distance, canonical px
CONTRAST_DIST = 2.0
# texture window, HIRES px (5x5)
TEX_WIN = 5

# multi-scale Lab gradient: gaussian sigmas in HIRES px (== 0.4/0.8/1.6 canonical)
GRAD_SIGMAS = (0.8, 1.6, 3.2)

# --- thresholds (argued in REPORT.md, calibrated by calibrate.py) ---------- #
# An edge counts as "strong" when its Lab gradient peak is at least
#   max(EDGE_ABS_MIN, EDGE_REL_MIN * p90_lab_gradient_in_ROI)
# The absolute floor is ~2x the median bare-wall p95 gradient measured on this
# photo (2.6 dE/px); the relative term adapts to dark, low-contrast regions.
EDGE_ABS_MIN = 5.0
EDGE_REL_MIN = 0.35
# Failure levels for the score components.
EDGE_SUPPORT_GOOD = 0.75   # support at/below this earns no reward; 0.0 scores 1
# Signed offset, canonical px, ABSOLUTE because calibrate.py shows the metric
# recovers a known uniform normal displacement to +-0.12 px on this photo.
OFFSET_MEDIAN_TOL = 1.2
OFFSET_IQR_TOL = 1.5
# Contrast: a visible silhouette should differ by >= ~3 dE (JND ~2.3 dE).
CONTRAST_MIN_DE = 3.0
CONTRAST_GOOD = 7.0
# Area sanity vs locator disc (rings are rough guidance, so this is generous).
AREA_RATIO_MIN, AREA_RATIO_MAX = 0.35, 2.5
# Centroid displacement relative to locator radius.
CENTROID_TOL_R = 0.35
# Tiny = collapsed relative to its own locator disc (locator radii span 2.3..59 px,
# so no absolute area floor: an absolute floor wrongly flagged every small hold).
TINY_AREA_RATIO = 0.30
# Locators smaller than this have weak edge metrics: the 1.5 px search window is
# comparable to the hold radius.  Reported and counted separately, not hidden.
SMALL_LOCATOR_R = 8.0
# Duplicate: IoU above this with any other hold's polygon.
DUP_IOU = 0.60

# The reference of record is the CLEAN rebuild from the original photograph.
# scratch/spraywall-v3/rectified_hi.png and projects/spraywall-dev/rectified.jpg
# were written by a colour pass that overwrote hold interiors with flat colour
# patches; edge measurements on them are invalid (see SUPERSEDED.md).
COLOURPASS_PHOTO_SHA256 = (
    "47884a771b34345543d35b9de06a5dae4381c0f0e1589caeed44fa5113fac993"
)
DEFAULT_PATHS = {
    # repo root = .../Homelab ; this file = .../Homelab/scratch/lasso-v4/eval/measure.py
    "photo": "scratch/lasso-v4/out/clean/clean_hi.png",
    "locators": "scratch/outline-research/locators_all.json",
    "current": "projects/spraywall-dev/holds.json",
    "guides": "scratch/lasso-v4/guides.json",
    "agents": {
        "A": "scratch/outline-research/agentA/results_full.json",
        "B": "scratch/outline-research/agentB/results_full.json",
        "C": "scratch/outline-research/agentC/results_full.json",
        "D": "scratch/outline-research/agentD/results_full.json",
    },
}
REPO_ROOT = Path(__file__).resolve().parents[3]


# --------------------------------------------------------------------------- #
# small utilities
# --------------------------------------------------------------------------- #

def log(msg: str) -> None:
    print(f"[measure] {msg}", flush=True)


def _rel(p: str | Path) -> Path:
    """Resolve against the repo root (used for built-in default paths)."""
    p = Path(p)
    return p if p.is_absolute() else (REPO_ROOT / p)


def _resolve_in(p: str | Path) -> Path:
    """Resolve an input file: cwd-relative first, then repo-relative if it exists."""
    p = Path(p)
    if p.is_absolute():
        return p
    cwd = Path.cwd() / p
    if cwd.exists():
        return cwd
    repo = REPO_ROOT / p
    return repo if repo.exists() else cwd


def _out_path(p: str | Path) -> Path:
    """Output directories are always relative to the caller's cwd."""
    p = Path(p)
    return p if p.is_absolute() else (Path.cwd() / p)


def bilinear(img: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Bilinear sample a 2-D float32 image at float coords (clamped)."""
    h, w = img.shape
    x = np.clip(xs, 0.0, w - 1.001)
    y = np.clip(ys, 0.0, h - 1.001)
    x0 = x.astype(np.int32)
    y0 = y.astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1
    fx = x - x0
    fy = y - y0
    v00 = img[y0, x0]
    v01 = img[y0, x1]
    v10 = img[y1, x0]
    v11 = img[y1, x1]
    return (
        v00 * (1 - fx) * (1 - fy)
        + v01 * fx * (1 - fy)
        + v10 * (1 - fx) * fy
        + v11 * fx * fy
    )


def parse_svg_path(d: str) -> np.ndarray:
    """Parse an M/L/Z path into an (N,2) float array. Raises on unsupported cmd."""
    if not isinstance(d, str) or not d.strip():
        raise ValueError("empty path")
    toks = re.findall(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    pts: list[tuple[float, float]] = []
    i = 0
    cur: list[float] = []
    cmd = None
    while i < len(toks):
        t = toks[i]
        if t.isalpha():
            cmd = t.upper()
            if cmd not in ("M", "L", "Z"):
                raise ValueError(f"unsupported SVG command {t!r}")
            i += 1
            if cmd == "Z":
                continue
            cur = []
            # consume number pairs until next command letter
            while i < len(toks) and not toks[i].isalpha():
                cur.append(float(toks[i]))
                i += 1
            if len(cur) % 2:
                raise ValueError("odd coordinate count")
            for k in range(0, len(cur), 2):
                pts.append((cur[k], cur[k + 1]))
        else:
            i += 1
    if len(pts) < 3:
        raise ValueError(f"only {len(pts)} points")
    return np.asarray(pts, np.float64)


def polygon_signed_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def polygon_area(p: np.ndarray) -> float:
    return abs(polygon_signed_area(p))


def polygon_perimeter(p: np.ndarray) -> float:
    d = np.diff(np.vstack([p, p[:1]]), axis=0)
    return float(np.hypot(d[:, 0], d[:, 1]).sum())


def densify(p: np.ndarray, step: float, closed: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Resample a closed polygon at (near) constant arc-length step.

    Returns points (M,2) and outward unit normals (M,2), no duplicate end point.
    """
    q = np.vstack([p, p[:1]]) if closed else p
    seg = np.diff(q, axis=0)
    seglen = np.hypot(seg[:, 0], seg[:, 1])
    keep = seglen > 1e-9
    if not np.any(keep):
        raise ValueError("degenerate polygon")
    starts = q[:-1][keep]
    seg = seg[keep]
    seglen = seglen[keep]
    total = float(seglen.sum())
    cum = np.concatenate([[0.0], np.cumsum(seglen)])
    m = max(8, int(round(total / step)))
    s = np.linspace(0.0, total, m, endpoint=False)
    idx = np.searchsorted(cum, s, side="right") - 1
    idx = np.clip(idx, 0, len(seg) - 1)
    t = (s - cum[idx]) / seglen[idx]
    pts = starts[idx] + seg[idx] * t[:, None]
    tang = seg[idx] / seglen[idx][:, None]
    # outward normal for signed area > 0 (see REPORT / unit test)
    if polygon_signed_area(p) > 0:
        nrm = np.stack([tang[:, 1], -tang[:, 0]], axis=1)
    else:
        nrm = np.stack([-tang[:, 1], tang[:, 0]], axis=1)
    return pts, nrm


def segments_intersect(a, b, c, d) -> bool:
    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    d1 = cross(c, d, a)
    d2 = cross(c, d, b)
    d3 = cross(a, b, c)
    d4 = cross(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 != 0 and d2 != 0 and d3 != 0 and d4 != 0:
        return True
    # collinear/touching cases are not counted as self-intersection here
    return False


def count_self_intersections(p: np.ndarray) -> int:
    n = len(p)
    if n < 4:
        return 0
    cnt = 0
    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i or (j + 1) % n == i or (i + 1) % n == j:
                continue
            if segments_intersect(a, b, p[j], p[(j + 1) % n]):
                cnt += 1
    return cnt


def raster_iou(pa: np.ndarray, pb: np.ndarray, bbox: tuple[int, int, int, int],
               scale: int = 1) -> float:
    """IoU of two canonical polygons rasterised on a shared crop."""
    x0, y0, x1, y1 = bbox
    w = max(2, int(math.ceil((x1 - x0) * scale)) + 2)
    h = max(2, int(math.ceil((y1 - y0) * scale)) + 2)
    ma = np.zeros((h, w), np.uint8)
    mb = np.zeros((h, w), np.uint8)
    for p, m in ((pa, ma), (pb, mb)):
        q = ((p - np.array([x0, y0])) * scale)
        cv2.fillPoly(m, [np.round(q).astype(np.int32)], 1)
    inter = int(np.count_nonzero(ma & mb))
    union = int(np.count_nonzero(ma | mb))
    return inter / union if union else 0.0


# --------------------------------------------------------------------------- #
# image model
# --------------------------------------------------------------------------- #

class Photo:
    """HIRES photo with float32 CIELAB planes and a multi-scale Lab gradient."""

    def __init__(self, path: Path):
        if cv2 is None:
            raise RuntimeError("cv2 is required (use PYTHONPATH=/tmp/ocvtest)")
        t0 = time.time()
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            raise SystemExit(f"cannot read photo {path}")
        h, w = bgr.shape[:2]
        if (w, h) != (HIRES_W, HIRES_H):
            raise SystemExit(f"photo is {w}x{h}, expected {HIRES_W}x{HIRES_H} (HIRES)")
        self.path = Path(path)
        self.sha256 = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.bytes = Path(path).stat().st_size
        if self.sha256 == COLOURPASS_PHOTO_SHA256:
            log("WARNING: this is the colour-passed reference; its interiors are fake. "
                "Use scratch/lasso-v4/out/clean/clean_hi.png.")
        lab8 = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        # true CIELAB units: L 0..100, a/b around 0
        self.L = lab8[..., 0].astype(np.float32) * (100.0 / 255.0)
        self.a = lab8[..., 1].astype(np.float32) - 128.0
        self.b = lab8[..., 2].astype(np.float32) - 128.0
        del bgr, lab8
        self.grad_scales = [self._scale_grad(s) for s in GRAD_SIGMAS]
        self.grad = np.maximum.reduce(self.grad_scales)
        log(f"photo loaded {w}x{h}, Lab+{len(GRAD_SIGMAS)} gradient scales in {time.time()-t0:.1f}s")

    def _scale_grad(self, sigma: float) -> np.ndarray:
        g = np.zeros_like(self.L, dtype=np.float32)
        for ch in (self.L, self.a, self.b):
            sm = cv2.GaussianBlur(ch, (0, 0), sigma)
            gx = cv2.Sobel(sm, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
            gy = cv2.Sobel(sm, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
            g += gx * gx + gy * gy
        return np.sqrt(g, out=g)

    # -- sampling helpers --------------------------------------------------- #
    def lab_at(self, pts_canon: np.ndarray) -> np.ndarray:
        x = pts_canon[:, 0] * HIRES_SCALE
        y = pts_canon[:, 1] * HIRES_SCALE
        return np.stack([bilinear(self.L, x, y),
                         bilinear(self.a, x, y),
                         bilinear(self.b, x, y)], axis=1)

    def grad_profile(self, base_canon: np.ndarray, normal: np.ndarray,
                     half_window: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Max-over-scales Lab gradient along the normal for each base point.

        Returns (t, prof, argmax_scale) where t is (T,) canonical offsets along
        the normal and prof is (N,T).  t is ordered -half_window..+half_window.
        """
        n_t = int(round(2 * half_window / PROFILE_STEP_CANON)) + 1
        t = np.linspace(-half_window, half_window, n_t)             # canonical
        # positions: (N, T, 2)
        P = base_canon[:, None, :] + normal[:, None, :] * t[None, :, None]
        X = P[..., 0] * HIRES_SCALE
        Y = P[..., 1] * HIRES_SCALE
        best = np.full(X.shape, -1.0, np.float32)
        arg = np.zeros(X.shape, np.int8)
        for k, g in enumerate(self.grad_scales):
            v = bilinear(g, X, Y)
            upd = v > best
            best = np.where(upd, v, best)
            arg = np.where(upd, np.int8(k), arg)
        return t, best, arg

    def roi_p90_grad(self, cx: float, cy: float, r: float) -> float:
        half = 2.5 * r
        x0 = int(max(0, (cx - half) * HIRES_SCALE))
        x1 = int(min(HIRES_W, (cx + half) * HIRES_SCALE))
        y0 = int(max(0, (cy - half) * HIRES_SCALE))
        y1 = int(min(HIRES_H, (cy + half) * HIRES_SCALE))
        if x1 - x0 < 4 or y1 - y0 < 4:
            return float(np.percentile(self.grad, 90))
        return float(np.percentile(self.grad[y0:y1, x0:x1], 90))

    def texture_std(self, pts_canon: np.ndarray) -> np.ndarray:
        """std of L in a 5x5 HIRES window at each point."""
        x = np.clip(np.round(pts_canon[:, 0] * HIRES_SCALE).astype(np.int64), 0, HIRES_W - 1)
        y = np.clip(np.round(pts_canon[:, 1] * HIRES_SCALE).astype(np.int64), 0, HIRES_H - 1)
        off = TEX_WIN // 2
        vals = []
        for dy in range(-off, off + 1):
            for dx in range(-off, off + 1):
                yy = np.clip(y + dy, 0, HIRES_H - 1)
                xx = np.clip(x + dx, 0, HIRES_W - 1)
                vals.append(self.L[yy, xx])
        return np.std(np.stack(vals, axis=0), axis=0)


# --------------------------------------------------------------------------- #
# polygon loading
# --------------------------------------------------------------------------- #

def _poly_from_any(obj) -> np.ndarray:
    if isinstance(obj, dict):
        for k in ("polygon", "predicted_polygon", "polygon_canon", "poly_canon",
                  "guide_polygon", "guide_canon", "canonical", "points", "poly", "outline"):
            if k in obj and obj[k]:
                return _poly_from_any(obj[k])
        if obj.get("polygon_hires") or obj.get("guide_hires"):
            arr = _poly_from_any(obj.get("polygon_hires") or obj.get("guide_hires"))
            return arr / HIRES_SCALE  # HIRES -> canonical
        raise ValueError("no polygon field")
    arr = np.asarray(obj, np.float64)
    if arr.ndim == 1:
        if arr.size % 2:
            raise ValueError("odd coordinate count")
        arr = arr.reshape(-1, 2)
    if arr.ndim != 2 or arr.shape[1] < 2:
        raise ValueError(f"bad polygon shape {arr.shape}")
    return arr[:, :2]


def load_polys(path: Path) -> tuple[dict[int, np.ndarray], list[int]]:
    """Load a polygon set.

    Returns ({hold_id: (N,2) canonical float array}, [ids skipped for <3 points]).
    Empty / degenerate polygons (agent abstentions) are skipped, not invented.
    """
    raw = json.loads(Path(path).read_text())

    skipped: list[int] = []

    def add(out: dict, hid, poly, src: str):
        try:
            hid = int(hid)
        except (TypeError, ValueError):
            raise SystemExit(f"{src}: non-integer hold_id {hid!r}")
        try:
            p = _poly_from_any(poly)
        except ValueError:
            skipped.append(hid)
            return
        if len(p) < 3:
            skipped.append(hid)
            return
        if not np.all(np.isfinite(p)):
            raise SystemExit(f"{src}: hold {hid} has non-finite coords")
        out[hid] = p

    out: dict[int, np.ndarray] = {}
    if isinstance(raw, dict) and ("holds" in raw or "guides" in raw):
        for h in raw.get("holds", raw.get("guides")) or []:
            if isinstance(h, dict) and h.get("d"):
                add(out, h.get("id"), parse_svg_path(h["d"]), "holds.json")
            else:
                add(out, h.get("hold_id", h.get("id")), h, "guides")
    elif isinstance(raw, dict) and "results" in raw:
        for h in raw["results"]:
            add(out, h.get("hold_id"), h, "results")
    elif isinstance(raw, list):
        for h in raw:
            if isinstance(h, dict) and ("hold_id" in h or "id" in h):
                add(out, h.get("hold_id", h.get("id")), h, "list")
            else:
                raise SystemExit("list entries must be dicts with hold_id+polygon")
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, (list, dict)):
                add(out, k, v, "map")
    else:
        raise SystemExit(f"unrecognised polygon file structure: {type(raw)}")
    if not out:
        raise SystemExit(f"no polygons loaded from {path}")
    if skipped:
        log(f"  {Path(path).name}: skipped {len(skipped)} hold(s) with <3 points"
            f" (e.g. {skipped[:6]})")
    return out, skipped


def load_locators(path: Path) -> dict[int, dict]:
    raw = json.loads(Path(path).read_text())
    holds = raw["holds"] if isinstance(raw, dict) else raw
    out = {}
    for h in holds:
        hid = int(h["hold_id"])
        cx, cy, r = h["locator_canon"]
        out[hid] = {**h, "cx": float(cx), "cy": float(cy), "r": float(r),
                    "r_hires": float(h["locator"][2])}
    return out


# --------------------------------------------------------------------------- #
# per-hold measurement
# --------------------------------------------------------------------------- #

def measure_hold(photo: Photo, hid: int, poly: np.ndarray, loc: dict) -> dict:
    cx, cy, r = loc["cx"], loc["cy"], loc["r"]
    m: dict = {"hold_id": hid, "locator_source": loc.get("locator_source"),
               "loc_r": r, "loc_cx": cx, "loc_cy": cy}

    area = polygon_area(poly)
    perim = polygon_perimeter(poly)
    cen = poly.mean(axis=0)
    m["n_vertices"] = int(len(poly))
    m["area"] = area
    m["perimeter"] = perim
    m["area_ratio_locator"] = area / (math.pi * r * r) if r > 0 else float("nan")
    m["centroid_x"], m["centroid_y"] = float(cen[0]), float(cen[1])
    m["centroid_offset"] = float(np.hypot(cen[0] - cx, cen[1] - cy))
    m["centroid_offset_over_r"] = m["centroid_offset"] / r if r > 0 else float("nan")
    m["bbox"] = [float(poly[:, 0].min()), float(poly[:, 1].min()),
                 float(poly[:, 0].max()), float(poly[:, 1].max())]
    m["self_intersections"] = count_self_intersections(poly)
    m["tiny"] = bool(m["area_ratio_locator"] < TINY_AREA_RATIO)
    m["small_locator"] = bool(r < SMALL_LOCATOR_R)
    m["outside_image"] = bool(poly[:, 0].min() < -1 or poly[:, 1].min() < -1
                              or poly[:, 0].max() > CANON_W + 1 or poly[:, 1].max() > CANON_H + 1)

    try:
        pts, nrm = densify(poly, SAMPLE_STEP_CANON, closed=True)
    except ValueError:
        m.update(edge_support=float("nan"), n_samples=0)
        return m
    m["n_samples"] = int(len(pts))

    # ---- edge evidence ---------------------------------------------------- #
    p90 = photo.roi_p90_grad(cx, cy, r)
    thr = max(EDGE_ABS_MIN, EDGE_REL_MIN * p90)
    t_s, prof_s, _ = photo.grad_profile(pts, nrm, SUPPORT_HALF_WINDOW)
    peak_s = prof_s.max(axis=1)
    m["roi_grad_p90"] = p90
    m["edge_threshold"] = thr
    m["edge_support"] = float(np.mean(peak_s >= thr))
    m["grad_peak_mean"] = float(peak_s.mean())
    m["grad_peak_median"] = float(np.median(peak_s))
    m["grad_peak_mean_norm"] = float(peak_s.mean() / p90) if p90 > 0 else float("nan")
    m["grad_peak_median_norm"] = float(np.median(peak_s) / p90) if p90 > 0 else float("nan")

    # ---- signed normal offset --------------------------------------------- #
    t_o, prof_o, _ = photo.grad_profile(pts, nrm, OFFSET_HALF_WINDOW)
    j = prof_o.argmax(axis=1)
    peak_o = prof_o[np.arange(len(j)), j]
    tt = t_o[j]
    # parabolic subpixel refinement (canonical px)
    ok_par = (j > 0) & (j < len(t_o) - 1)
    sub = np.zeros_like(tt)
    denom = np.zeros_like(tt)
    denom[ok_par] = (prof_o[np.arange(len(j))[ok_par], j[ok_par] - 1]
                     - 2 * peak_o[ok_par]
                     + prof_o[np.arange(len(j))[ok_par], j[ok_par] + 1])
    local = prof_o[np.arange(len(j))[ok_par], j[ok_par] - 1] - prof_o[np.arange(len(j))[ok_par], j[ok_par] + 1]
    sub[ok_par] = np.where(np.abs(denom[ok_par]) > 1e-9,
                           local / (2.0 * denom[ok_par]), 0.0)
    t_edge = tt + np.clip(sub, -PROFILE_STEP_CANON, PROFILE_STEP_CANON)
    edge_ok = peak_o >= thr
    # positive offset == outline outside the edge (edge lies inward)
    offs = -t_edge
    # how much of the strongest edge within +-3 px is still inside +-1.5 px?
    # 1.0 == the outline sits on the dominant local edge, <<1 == a stronger edge
    # exists nearby (the outline is displaced).
    m["edge_peak_ratio_median"] = float(np.median(peak_s / np.maximum(peak_o, 1e-9)))
    m["edge_peak_ratio_p10"] = float(np.percentile(peak_s / np.maximum(peak_o, 1e-9), 10))
    m["offset_valid_frac"] = float(np.mean(edge_ok))
    m["offset_censored_frac"] = float(np.mean(np.abs(tt) >= OFFSET_HALF_WINDOW - 1e-6))
    if np.any(edge_ok):
        o = offs[edge_ok]
        m["offset_median"] = float(np.median(o))
        m["offset_iqr"] = float(np.percentile(o, 75) - np.percentile(o, 25))
        m["offset_p10"] = float(np.percentile(o, 10))
        m["offset_p90"] = float(np.percentile(o, 90))
        m["pct_outline_inside"] = float(np.mean(o < 0))
        m["pct_outline_outside"] = float(np.mean(o > 0))
        m["offset_median_over_r"] = m["offset_median"] / r if r > 0 else float("nan")
        m["offset_iqr_over_r"] = m["offset_iqr"] / r if r > 0 else float("nan")
    else:
        for k in ("offset_median", "offset_iqr", "offset_p10", "offset_p90",
                  "pct_outline_inside", "pct_outline_outside",
                  "offset_median_over_r", "offset_iqr_over_r"):
            m[k] = float("nan")

    # ---- two-sided contrast + texture ------------------------------------- #
    pin = pts - nrm * CONTRAST_DIST
    pout = pts + nrm * CONTRAST_DIST
    lin, lout = photo.lab_at(pin), photo.lab_at(pout)
    de = np.linalg.norm(lin - lout, axis=1)
    m["contrast_dE_median"] = float(np.median(de))
    m["contrast_dE_mean"] = float(de.mean())
    m["contrast_dE_p10"] = float(np.percentile(de, 10))
    sin = photo.texture_std(pin)
    sout = photo.texture_std(pout)
    m["tex_in_median"] = float(np.median(sin))
    m["tex_out_median"] = float(np.median(sout))
    ratio = float(np.median(sout) / np.median(sin)) if np.median(sin) > 1e-6 else float("nan")
    m["roughness_ratio"] = ratio
    return m


# --------------------------------------------------------------------------- #
# wall level
# --------------------------------------------------------------------------- #

def iou_matrix_sets(cand: dict[int, np.ndarray], ref: dict[int, np.ndarray] | None,
                    common_ids: list[int]) -> dict[int, float]:
    if not ref:
        return {}
    out = {}
    for hid in common_ids:
        if hid not in ref:
            continue
        pa, pb = cand[hid], ref[hid]
        x0 = int(math.floor(min(pa[:, 0].min(), pb[:, 0].min()))) - 1
        y0 = int(math.floor(min(pa[:, 1].min(), pb[:, 1].min()))) - 1
        x1 = int(math.ceil(max(pa[:, 0].max(), pb[:, 0].max()))) + 1
        y1 = int(math.ceil(max(pa[:, 1].max(), pb[:, 1].max()))) + 1
        out[hid] = raster_iou(pa, pb, (x0, y0, x1, y1))
    return out


def dup_flags(cand: dict[int, np.ndarray], ids: list[int],
              locs: dict[int, dict] | None = None) -> tuple[dict[int, int], dict[int, int]]:
    """Return ({hid: other_id}, {hid: other_id}) for duplicate polygons.

    A pair whose *locators* coincide (same centre within 2 px) is a duplicate
    locator in the input data, not a polygon error, and is returned separately.
    """
    found = {}
    coincident = {}
    arr = np.array([cand[i].mean(axis=0) for i in ids])
    for ii, hid in enumerate(ids):
        near = np.argsort(np.hypot(arr[:, 0] - arr[ii, 0], arr[:, 1] - arr[ii, 1]))
        for jj in near[1:6]:
            other = ids[jj]
            if locs and hid in locs and other in locs:
                d = math.hypot(locs[hid]["cx"] - locs[other]["cx"],
                               locs[hid]["cy"] - locs[other]["cy"])
                if d < 2.0:
                    coincident[hid] = other
                    continue
            pa, pb = cand[hid], cand[other]
            x0 = int(min(pa[:, 0].min(), pb[:, 0].min())) - 1
            y0 = int(min(pa[:, 1].min(), pb[:, 1].min())) - 1
            x1 = int(math.ceil(max(pa[:, 0].max(), pb[:, 0].max()))) + 1
            y1 = int(math.ceil(max(pa[:, 1].max(), pb[:, 1].max()))) + 1
            if raster_iou(pa, pb, (x0, y0, x1, y1)) > DUP_IOU:
                found[hid] = other
                break
    return found, coincident


# --------------------------------------------------------------------------- #
# failure score
# --------------------------------------------------------------------------- #

def failure_components(m: dict) -> dict[str, float]:
    """Normalised badness components in [0,1]; higher is worse.

    Each component is a clipped linear ramp whose 1.0 point is a stated,
    measurable failure level. See REPORT.md for the weights.
    """
    c = {}
    # edge support: 1.0 at zero support, 0.0 at >= EDGE_SUPPORT_GOOD
    es = m.get("edge_support", float("nan"))
    c["support"] = float(np.clip((EDGE_SUPPORT_GOOD - es) / EDGE_SUPPORT_GOOD, 0, 1)) if np.isfinite(es) else 1.0
    # signed offset: 0 at |median| <= 0.6 px (half the 1.2 px tolerance), 1 at 2.4 px
    om = m.get("offset_median", float("nan"))
    c["offset"] = 0.0 if not np.isfinite(om) else float(np.clip((abs(om) - 0.5 * OFFSET_MEDIAN_TOL) / (1.5 * OFFSET_MEDIAN_TOL), 0, 1))
    # offset spread (IQR): 0 at <= 1.5 px, 1 at >= 3.0 px
    oi = m.get("offset_iqr", float("nan"))
    c["spread"] = 0.0 if not np.isfinite(oi) else float(np.clip((oi - OFFSET_IQR_TOL) / OFFSET_IQR_TOL, 0, 1))
    # contrast: 1 at 0 dE, 0 at CONTRAST_GOOD
    de = m.get("contrast_dE_median", float("nan"))
    c["contrast"] = 0.0 if not np.isfinite(de) else float(np.clip((CONTRAST_GOOD - de) / CONTRAST_GOOD, 0, 1))
    # area sanity vs locator disc: log-ratio outside [1/1.8, 1.8]
    ar = m.get("area_ratio_locator", float("nan"))
    if not np.isfinite(ar) or ar <= 0:
        c["area"] = 1.0
    else:
        c["area"] = float(np.clip((abs(math.log(ar)) - math.log(1.8)) / math.log(1.8), 0, 1))
    # centroid displacement
    co = m.get("centroid_offset_over_r", float("nan"))
    c["centroid"] = 0.0 if not np.isfinite(co) else float(np.clip((co - 0.5 * CENTROID_TOL_R) / CENTROID_TOL_R, 0, 1))
    return c


# Weights sum to 1.0.  The ordering follows evidence strength: edge support and
# signed offset are direct measurements of where the photo's edge is; spread says
# whether the boundary is consistently on one edge; contrast says whether the
# silhouette is visible at all; area and centroid are weak locator priors.
COMPONENT_WEIGHTS = {
    "support": 0.34,
    "offset": 0.22,
    "spread": 0.16,
    "contrast": 0.10,
    "area": 0.10,
    "centroid": 0.08,
}
HARD_PENALTY = 35.0


def failure_score(m: dict) -> tuple[float, dict[str, float], list[str]]:
    c = failure_components(m)
    base = 100.0 * sum(COMPONENT_WEIGHTS[k] * c[k] for k in COMPONENT_WEIGHTS)
    reasons = []
    pen = 0.0
    if m.get("self_intersections", 0) > 0:
        reasons.append("self_intersect")
        pen += HARD_PENALTY
    if m.get("tiny"):
        reasons.append("tiny")
        pen += HARD_PENALTY
    if m.get("duplicate_of") is not None:
        reasons.append("duplicate")
        pen += HARD_PENALTY
    if m.get("outside_image"):
        reasons.append("outside_image")
        pen += HARD_PENALTY * 0.5
    if np.isfinite(m.get("edge_support", float("nan"))) and m["edge_support"] < 0.25:
        reasons.append("no_edge")
    if np.isfinite(m.get("contrast_dE_median", float("nan"))) and m["contrast_dE_median"] < 2.0:
        reasons.append("low_contrast")
    if np.isfinite(m.get("offset_median", float("nan"))) and abs(m["offset_median"]) > 2.0 * OFFSET_MEDIAN_TOL:
        reasons.append("displaced")
    score = min(100.0, base + pen)
    return float(score), c, reasons


def hard_fail_tests(m: dict) -> list[str]:
    """Names of the pass/fail tests a hold fails. One definition, used everywhere."""
    fails = []
    if not (m["edge_support"] >= EDGE_SUPPORT_GOOD):
        fails.append("edge_support")
    if np.isfinite(m.get("offset_median", np.nan)) and abs(m["offset_median"]) > OFFSET_MEDIAN_TOL:
        fails.append("offset_bias")
    if np.isfinite(m.get("offset_iqr", np.nan)) and m["offset_iqr"] > OFFSET_IQR_TOL:
        fails.append("offset_spread")
    if not (m["contrast_dE_median"] >= CONTRAST_MIN_DE):
        fails.append("contrast")
    if not (AREA_RATIO_MIN <= m["area_ratio_locator"] <= AREA_RATIO_MAX):
        fails.append("area")
    if not (m["centroid_offset_over_r"] <= CENTROID_TOL_R):
        fails.append("centroid")
    if m["self_intersections"] > 0:
        fails.append("self_intersect")
    if m["tiny"]:
        fails.append("tiny")
    if m.get("duplicate_of") is not None:
        fails.append("duplicate")
    if m["outside_image"]:
        fails.append("outside_image")
    return fails


# --------------------------------------------------------------------------- #
# rendering
# --------------------------------------------------------------------------- #

BG = (18, 18, 18)


def _lab_to_bgr_thumb(photo: Photo, x0, y0, x1, y1, out_w, out_h) -> np.ndarray:
    """Crop HIRES and render at requested size (BGR uint8)."""
    x0 = max(0, int(x0)); y0 = max(0, int(y0))
    x1 = min(HIRES_W, int(x1)); y1 = min(HIRES_H, int(y1))
    lab = np.stack([cv2.resize(photo.L[y0:y1, x0:x1], (out_w, out_h), interpolation=cv2.INTER_AREA) * 2.55,
                    cv2.resize(photo.a[y0:y1, x0:x1], (out_w, out_h), interpolation=cv2.INTER_AREA) + 128,
                    cv2.resize(photo.b[y0:y1, x0:x1], (out_w, out_h), interpolation=cv2.INTER_AREA) + 128],
                   axis=-1)
    lab8 = np.clip(lab, 0, 255).astype(np.uint8)
    return cv2.cvtColor(lab8, cv2.COLOR_LAB2BGR)


def _draw_poly(img, poly_canon, x0, y0, tile_w, tile_h, colour, scale=1.0):
    q = (poly_canon - np.array([x0, y0])) * scale
    q[:, 0] = np.clip(q[:, 0], -1000, tile_w + 1000)
    q[:, 1] = np.clip(q[:, 1], -1000, tile_h + 1000)
    cv2.polylines(img, [np.round(q).astype(np.int32)], True, colour, 2, cv2.LINE_AA)


def make_cell(photo, hid, cand_poly, cur_poly, m, tile=190, zoom=3.0):
    """One hold cell: [photo | candidate overlay | current overlay]."""
    cx, cy, r = m["loc_cx"], m["loc_cy"], max(m["loc_r"], 4.0)
    half = 2.5 * r
    tile = int(np.clip(round(2 * half * zoom), 130, 300))
    x0, y0 = cx - half, cy - half
    x1, y1 = cx + half, cy + half
    panels = []
    base = _lab_to_bgr_thumb(photo, x0 * HIRES_SCALE, y0 * HIRES_SCALE,
                             x1 * HIRES_SCALE, y1 * HIRES_SCALE, tile, tile)
    panels.append(base.copy())
    ov1 = base.copy()
    _draw_poly(ov1, cand_poly, x0, y0, tile, tile, (60, 60, 255), scale=tile / (2 * half))
    panels.append(ov1)
    ov2 = base.copy()
    if cur_poly is not None:
        _draw_poly(ov2, cur_poly, x0, y0, tile, tile, (0, 255, 0), scale=tile / (2 * half))
    panels.append(ov2)
    strip = np.hstack([np.pad(p, ((2, 2), (2, 2), (0, 0))) for p in panels])
    head = np.full((34, strip.shape[1], 3), BG, np.uint8)
    lbl = f"#{hid}  r={r:.0f}px  F={m.get('fail_score', float('nan')):.0f}"
    lbl2 = f"es={m.get('edge_support', float('nan')):.2f}  off={m.get('offset_median', float('nan')):+.1f}" \
           f"  iqr={m.get('offset_iqr', float('nan')):.1f}  dE={m.get('contrast_dE_median', float('nan')):.1f}"
    cv2.putText(head, lbl, (5, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (245, 245, 245), 1, cv2.LINE_AA)
    cv2.putText(head, lbl2, (5, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.40, (170, 210, 255), 1, cv2.LINE_AA)
    return np.vstack([head, strip])


def make_sheet(photo, ids, cand, cur, metrics, path, tile=190, zoom=3.0, per_row=6,
               title="contact sheet"):
    cells = [make_cell(photo, hid, cand[hid], cur.get(hid), metrics[hid], tile=tile, zoom=zoom)
             for hid in ids]
    if not cells:
        return None
    cw = max(c.shape[1] for c in cells) + 6
    ch = max(c.shape[0] for c in cells) + 6
    rows = int(math.ceil(len(cells) / per_row))
    head_h = 58
    sheet = np.full((rows * ch + head_h, per_row * cw, 3), BG, np.uint8)
    cv2.putText(sheet, title, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(sheet, "panels: photo | this set (red) | current build (green)   "
                       "F=failure score es=edge support off=median offset px iqr=offset spread dE=contrast",
                (8, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (170, 200, 170), 1, cv2.LINE_AA)
    for k, c in enumerate(cells):
        rr, cc = divmod(k, per_row)
        y = head_h + rr * ch + (ch - c.shape[0]) // 2
        x = cc * cw + (cw - c.shape[1]) // 2
        sheet[y:y + c.shape[0], x:x + c.shape[1]] = c
    cv2.imwrite(str(path), sheet)
    return sheet.shape


def make_overview(photo, cand, cur, path, width=900):
    h = int(round(width * HIRES_H / HIRES_W))
    img = _lab_to_bgr_thumb(photo, 0, 0, HIRES_W, HIRES_H, width, h)
    s = width / CANON_W
    for hid, p in cand.items():
        _draw_poly(img, p, 0, 0, width, h, (40, 40, 255), scale=s)
    for hid, p in (cur or {}).items():
        _draw_poly(img, p, 0, 0, width, h, (60, 255, 60), scale=s)
    cv2.imwrite(str(path), img)
    return img.shape


def poly_signature(polys: dict[int, np.ndarray]) -> str:
    """sha256 over the canonical polygons (sorted ids), rounded to 1e-3 px."""
    h = hashlib.sha256()
    for hid in sorted(polys):
        h.update(str(hid).encode())
        h.update(np.round(np.asarray(polys[hid], np.float64), 3).astype("<f8").tobytes())
    return h.hexdigest()


def write_snapshot(path: Path, polys: dict[int, np.ndarray]) -> None:
    """Pin the exact polygon set that was measured (canonical coords)."""
    payload = [{"hold_id": int(i), "polygon": np.round(polys[i], 3).tolist()}
               for i in sorted(polys)]
    Path(path).write_text(json.dumps(payload))


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #

def dist_summary(vals: np.ndarray) -> dict:
    v = np.asarray([x for x in vals if np.isfinite(x)], float)
    if v.size == 0:
        return {"n": 0}
    return {
        "n": int(v.size),
        "mean": float(v.mean()),
        "std": float(v.std()),
        "min": float(v.min()),
        "p05": float(np.percentile(v, 5)),
        "p25": float(np.percentile(v, 25)),
        "p50": float(np.percentile(v, 50)),
        "p75": float(np.percentile(v, 75)),
        "p95": float(np.percentile(v, 95)),
        "max": float(v.max()),
    }


def fnum(x, nd=2):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:.{nd}f}"


def fmt_signed(x, nd=2):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:+.{nd}f}"


def write_report(path, name, polys_path, payload, metrics, ids, cur, agents, guides_used,
                 sheet_info, elapsed, skipped, worst_n=40, calib=None, note=None,
                 calib_path=None):
    n = len(metrics)
    by = {m["hold_id"]: m for m in metrics}
    ordered = [by[i] for i in ids]
    ranked = sorted(ordered, key=lambda m: (-m["fail_score"], m["hold_id"]))
    rs = calib.get("reference_stats", {}) if calib else {}
    rec = {r_["true_offset"]: r_ for r_ in (calib or {}).get("offset_recovery", [])}

    def col(key):
        return [m.get(key, float("nan")) for m in ordered]

    def failing(key, pred):
        return sum(1 for m in ordered
                   if isinstance(m.get(key), (int, float)) and np.isfinite(m.get(key)) and pred(m[key]))

    A = []
    A.append(f"# Outline audit — `{name}`")
    A.append("")
    ph = payload.get("photo", {})
    if note:
        A.append(f"> **NOTE.** {note}")
        A.append("")
    if ph.get("colourpassed"):
        A.append("> **INVALID REFERENCE.** This run measured the colour-passed image "
                 "(`scratch/spraywall-v3/rectified_hi.png`), whose hold interiors are fake. "
                 "Do not use these numbers. Re-run with "
                 "`--photo scratch/lasso-v4/out/clean/clean_hi.png`.")
        A.append("")
    A.append(f"* polygon set: `{polys_path}`  \n  sha256(canonical polygons): "
             f"`{payload.get('poly_hash', '')[:16]}`"
             + (f", snapshot `{payload['snapshot']}`" if payload.get("snapshot") else ""))
    A.append(f"* source file last modified: {payload.get('source_mtime', '?')} "
             f"({payload.get('source_bytes', '?')} bytes)")
    A.append(f"* reference image: `{ph.get('path', '?')}`  \n  sha256 "
             f"`{str(ph.get('sha256', ''))[:16]}`"
             + ("  **(colour-passed — INVALID)**" if ph.get("colourpassed") else ""))
    if calib_path:
        A.append(f"* threshold calibration: `{calib_path}`")
    A.append(f"* measured holds: **{n}**"
             + (f"  (skipped {len(skipped)} with fewer than 3 points: "
                f"{', '.join(str(i) for i in skipped[:12])}{' …' if len(skipped) > 12 else ''})"
                if skipped else ""))
    miss = payload.get("missing_from_set") or []
    unknown = payload.get("unknown_ids") or []
    total_expected = payload.get("coverage", {}).get("expected", n + len(skipped) + len(miss))
    A.append(f"* coverage: **{n} / {total_expected}** locator holds measured"
             + (f"; {len(skipped)} present but empty/abstained" if skipped else "")
             + (f"; {len(miss)} locator holds with no polygon in this set" if miss else "")
             + (f"; {len(unknown)} polygon ids with no locator (ignored)" if unknown else "")
             + ("" if not (skipped or miss or unknown) else
                "  — gaps are reported, never invented"))
    A.append("* locators: `scratch/outline-research/locators_all.json`")
    A.append(f"* generated: {time.strftime('%Y-%m-%d %H:%M:%S')}, run time {elapsed:.0f}s")
    A.append("")
    A.append("Everything is measured at HIRES and reported in **canonical px** (1584x2000). "
             "Positive signed offset means the outline lies **outside** the measured edge.")
    A.append("")
    A.append("## Headline")
    A.append("")
    A.append("| metric | mean | p05 | p50 | p95 |")
    A.append("|---|---|---|---|---|")
    headline_keys = [("edge_support", 3), ("grad_peak_mean_norm", 2), ("offset_median", 2),
                    ("offset_iqr", 2), ("offset_valid_frac", 2),
                    ("pct_outline_inside", 2), ("pct_outline_outside", 2),
                    ("contrast_dE_median", 1), ("area_ratio_locator", 2),
                    ("centroid_offset_over_r", 3), ("fail_score", 1)]
    if payload["counts"].get("guide_polygons", 0):
        headline_keys.insert(8, ("area_ratio_guide", 2))
    for key, nd in headline_keys:
        d = payload["distribution"][key]
        A.append(f"| `{key}` | {fnum(d.get('mean'), nd)} | {fnum(d.get('p05'), nd)} | "
                 f"{fnum(d.get('p50'), nd)} | {fnum(d.get('p95'), nd)} |")
    A.append("")
    c = payload["counts"]
    A.append(f"{c['any_fail']} of {n} holds fail at least one test; "
             f"{sum(1 for m in metrics if m['hard_fail_count'] >= 3)} fail three or more. "
             f"Score exactly 0: {sum(1 for m in metrics if m['fail_score'] <= 1e-9)}.")
    A.append("")
    A.append("## How to read the metrics")
    A.append("")
    A.append("| metric | good | definition |")
    A.append("|---|---|---|")
    A.append("| `edge_support` | → 1 | fraction of boundary samples (one every 2 canonical px) whose max multi-scale Lab gradient within ±1.5 px of the outline is a *strong* edge (see threshold argument) |")
    A.append("| `grad_peak_mean_norm` | ↑ | mean boundary gradient / 90th-percentile gradient in the hold's 2.5 r ROI |")
    A.append("| `offset_median` | → 0 | median signed normal distance to the nearest strong edge; + = outline outside the edge. Displacement recovery is calibrated in `calibration.json` and tabulated below |")
    A.append("| `offset_iqr` | ↓ | spread (p75−p25) of that per-sample signed offset: does the outline follow one edge or wander between edges |")
    A.append("| `offset_valid_frac` | → 1 | fraction of samples with any strong edge in the ±3 px offset window; the rest are censored |")
    A.append("| `edge_peak_ratio_median` | → 1 | median(strongest gradient within ±1.5 px / strongest within ±3 px). 1.0 means the outline sits on the dominant local edge; lower means a stronger edge exists nearby. Diagnostic, largely redundant with support |")
    A.append("| `contrast_dE_median` | ↑ | median CIELAB ΔE76 between 2 px inside and 2 px outside the boundary |")
    A.append("| `roughness_ratio` | — | median 5x5 L-std outside / inside. Reported for completeness; the expected >1 direction is **contradicted by this photo** (see Limitations) |")
    A.append("| `area_ratio_locator` | ~1 | outline area / (π r_locator²). Ring locators are routinely larger than the hold, so do not over-read this |")
    A.append("| `centroid_offset_over_r` | ↓ | outline centroid offset from the locator centre / locator radius |")
    if payload["counts"].get("guide_polygons", 0):
        A.append("| `area_ratio_guide` | ~1 | outline area / ring-guide area (`guides.json`); guides are rough guidance, not truth |")
        A.append("| `iou_guide` | ↑ | IoU with the ring-guide polygon; agreement only, not accuracy |")
    A.append("")
    A.append("")
    A.append("## Failure thresholds and counts")
    A.append("")
    A.append("| test | pass rule | failing | share | why this rule |")
    A.append("|---|---|---|---|---|")
    small = [m for m in metrics if m["small_locator"]]
    big_n = n - len(small)
    sup2 = f"{rec[2.0]['support_median']:.2f}" if 2.0 in rec else "~0.9"
    sup3 = f"{rec[3.0]['support_median']:.2f}" if 3.0 in rec else "~0.7"
    iqr50 = rs.get("offset_iqr_p50")
    iqr90 = rs.get("offset_iqr_p90")
    iqr_txt = (f"the best-measured reference outlines have IQR p50 {iqr50:.2f} / p90 {iqr90:.2f} px"
               if iqr50 is not None else "the best-measured outlines have a tight offset distribution")
    rec0 = rec.get(0.0, {})
    off_spread = (rec0.get("p90", float("nan")) - rec0.get("p10", float("nan")))
    off_txt = (f"on this image the recovery error at zero displacement spans "
               f"{off_spread:.2f} px (p10–p90)" if np.isfinite(off_spread) else
               "displacement recovery is calibrated in calibration.json")
    tests = [
        ("edge support", f"`edge_support` >= {EDGE_SUPPORT_GOOD:.2f}",
         sum(1 for m in ordered if not (m["edge_support"] >= EDGE_SUPPORT_GOOD)),
         f"calibration on this image: a 2 px displacement leaves support at {sup2}, 3 px at {sup3}; the rule is a gross-failure gate"),
        ("offset bias", f"`abs(offset_median)` <= {OFFSET_MEDIAN_TOL:.1f} px",
         failing("offset_median", lambda v: abs(v) > OFFSET_MEDIAN_TOL),
         f"{off_txt}; {OFFSET_MEDIAN_TOL:.1f} px also sits below this image's ~2 px edge blur"),
        ("offset spread", f"`offset_iqr` <= {OFFSET_IQR_TOL:.1f} px",
         failing("offset_iqr", lambda v: v > OFFSET_IQR_TOL),
         f"{iqr_txt}; above that the boundary alternates between different edges"),
        ("contrast", f"`contrast_dE_median` >= {CONTRAST_MIN_DE:.1f} dE",
         failing("contrast_dE_median", lambda v: v < CONTRAST_MIN_DE),
         "below ~3 dE the silhouette is at the just-noticeable limit; no claim can be made about it"),
        ("area", f"`area_ratio_locator` in [{AREA_RATIO_MIN:.2f}, {AREA_RATIO_MAX:.2f}]",
         failing("area_ratio_locator", lambda v: not (AREA_RATIO_MIN <= v <= AREA_RATIO_MAX)),
         "catches collapsed or exploded polygons; generous because ring locators are rough"),
        ("centroid", f"`centroid_offset_over_r` <= {CENTROID_TOL_R:.2f}",
         failing("centroid_offset_over_r", lambda v: v > CENTROID_TOL_R),
         "gross drift off the locator; the locator is not truth, so this is a weak prior"),
        ("self-intersection", "`self_intersections` == 0",
         sum(1 for m in ordered if m["self_intersections"] > 0), "invalid polygon"),
        ("tiny", f"`area_ratio_locator` >= {TINY_AREA_RATIO:.2f}",
         sum(1 for m in ordered if m["tiny"]), "collapsed sliver"),
        ("duplicate", "`duplicate_of` == None",
         sum(1 for m in ordered if m.get("duplicate_of") is not None), "same polygon claimed for two holds"),
        ("coincident locator", "`coincident_locator_of` == None",
         sum(1 for m in ordered if m.get("coincident_locator_of") is not None),
         "input-data issue: two hold ids share one locator; not scored as a polygon failure"),
    ]
    for label, rule, cnt, why in tests:
        A.append(f"| {label} | {rule} | {cnt} / {n} ({cnt/n*100:.0f}%) | {why} |")
    A.append("")
    A.append(f"`small_locator` holds (r < {SMALL_LOCATOR_R:.0f} canonical px): {len(small)}. "
             f"The ±1.5 px edge window is comparable to their radius, so their edge metrics are weak evidence. "
             f"Excluding them, edge support fails "
             f"{sum(1 for m in ordered if not m['small_locator'] and not (m['edge_support'] >= EDGE_SUPPORT_GOOD))}"
             f" / {big_n}, offset bias fails "
             f"{sum(1 for m in ordered if not m['small_locator'] and np.isfinite(m.get('offset_median', np.nan)) and abs(m['offset_median']) > OFFSET_MEDIAN_TOL)}"
             f" / {big_n}, spread fails "
             f"{sum(1 for m in ordered if not m['small_locator'] and np.isfinite(m.get('offset_iqr', np.nan)) and m['offset_iqr'] > OFFSET_IQR_TOL)}"
             f" / {big_n}.")
    A.append("")
    # ---- threshold sensitivity + clean-reference caveats ------------------ #
    ref_iqr = rs.get("offset_iqr_p50")
    if ref_iqr is not None and ref_iqr > 0.75 * OFFSET_IQR_TOL:
        A.append(f"> **THRESHOLD FLAG.** `OFFSET_IQR_TOL = {OFFSET_IQR_TOL:.1f} px` sits inside the "
                 f"reference set's own spread (IQR p50 {ref_iqr:.2f} px, p90 "
                 f"{rs.get('offset_iqr_p90', float('nan')):.2f} px) on this reference image, so a large "
                 "share of even the best-measured outlines fail it. It was calibrated on the sharper "
                 "colour-passed image, whose recoloured silhouettes gave reference IQR p50 0.50 px. "
                 f"Suggested clean value: ~{max(OFFSET_IQR_TOL, rs.get('offset_iqr_p90', 2.0)):.1f} px "
                 "(reference p90). It is left unchanged here so runs stay comparable; the sensitivity "
                 "table below quantifies the effect.")
        A.append("")
    if rs.get("abs_offset_median_p50") is not None:
        A.append(f"> **THRESHOLD NOTE.** `OFFSET_MEDIAN_TOL = {OFFSET_MEDIAN_TOL:.1f} px`; the reference "
                 f"set's own |offset_median| is {rs['abs_offset_median_p50']:.2f} px (p50) on this image, "
                 "so the usable margin is that much smaller.")
        A.append("")
    rec_sup = None
    if 3.0 in rec and 2.0 in rec:
        rec_sup = (rec[2.0]["support_median"], rec[3.0]["support_median"])
    if rec_sup:
        A.append(f"> **SENSITIVITY NOTE.** On this reference image a 2 px uniform displacement leaves "
                 f"edge support at {rec_sup[0]:.2f} and a 3 px displacement at {rec_sup[1]:.2f}; the "
                 f"`EDGE_SUPPORT_GOOD = {EDGE_SUPPORT_GOOD:.2f}` gate therefore only catches gross "
                 "failure (~2.5–3 px). The signed offset is the sharp metric.")
        A.append("")
    A.append("**Threshold sensitivity on this set** (same metrics, alternative cut-offs; the run itself")
    A.append("uses the fixed values above):")
    A.append("")
    A.append("| metric | cut-off | holds failing |")
    A.append("|---|---|---|")
    for label, key, cuts in (
        ("edge_support", "edge_support", (0.60, 0.75, 0.85, 0.90)),
        ("abs(offset_median)", "offset_median", (OFFSET_MEDIAN_TOL, 1.5, 2.0)),
        ("offset_iqr", "offset_iqr", (2.0, 1.5, 2.5, 3.5)),
    ):
        for cut in cuts:
            if key == "offset_median":
                cnt = sum(1 for m in ordered if np.isfinite(m.get("offset_median", np.nan))
                          and abs(m["offset_median"]) > abs(cut))
                txt = f"abs > {abs(cut):g} px"
            elif key == "edge_support":
                cnt = sum(1 for m in ordered if m["edge_support"] < cut)
                txt = f"< {cut:g}"
            else:
                cnt = sum(1 for m in ordered if np.isfinite(m.get("offset_iqr", np.nan))
                          and m["offset_iqr"] > cut)
                txt = f"> {cut:g} px"
            A.append(f"| `{label}` | {txt} | {cnt} / {n} |")
    A.append("")
    A.append("## Failure score")
    A.append("")
    A.append("`score = 100 * Σ wᵢ·cᵢ + hard penalties`, clipped to [0, 100]. Each `cᵢ` is a clip(·,0,1) ramp")
    A.append("from a *good* level (0) to a *failure* level (1), so a hold at every good level scores 0.")
    A.append("")
    A.append("| component | weight | 0 at | 1 at |")
    A.append("|---|---|---|---|")
    A.append(f"| support | {COMPONENT_WEIGHTS['support']:.2f} | edge_support >= {EDGE_SUPPORT_GOOD:.2f} | edge_support = 0 |")
    A.append(f"| offset | {COMPONENT_WEIGHTS['offset']:.2f} | abs(median) <= {0.5*OFFSET_MEDIAN_TOL:.2f} px | abs(median) >= {2.0*OFFSET_MEDIAN_TOL:.2f} px |")
    A.append(f"| spread | {COMPONENT_WEIGHTS['spread']:.2f} | IQR <= {OFFSET_IQR_TOL:.1f} px | IQR >= {2*OFFSET_IQR_TOL:.1f} px |")
    A.append(f"| contrast | {COMPONENT_WEIGHTS['contrast']:.2f} | dE >= {CONTRAST_GOOD:.1f} | dE = 0 |")
    A.append(f"| area | {COMPONENT_WEIGHTS['area']:.2f} | ratio in [1/1.8, 1.8] | ratio >= 3.24 or <= 0.31 |")
    A.append(f"| centroid | {COMPONENT_WEIGHTS['centroid']:.2f} | centroid offset <= {0.5*CENTROID_TOL_R:.2f} r | centroid offset >= {1.5*CENTROID_TOL_R:.2f} r |")
    A.append("")
    A.append(f"Hard penalties: self-intersection, tiny and duplicate +{HARD_PENALTY:.0f} each; outside the image +{HARD_PENALTY/2:.0f}.")
    A.append("Weights are ordered by evidence strength: support and offset are direct measurements of where the")
    A.append("photo's edge is; spread says whether the boundary is consistently on one edge; contrast says whether")
    A.append("the silhouette is visible; area and centroid are weak locator priors.")
    A.append("")
    bands = [(0, 1e-9), (1e-9, 5), (5, 15), (15, 30), (30, 50), (50, 101)]
    A.append("| score band | holds |")
    A.append("|---|---|")
    band_names = ["0 (no penalty)", "0–5", "5–15", "15–30", "30–50", "50–100"]
    for (lo, hi), bname in zip(bands, band_names):
        A.append(f"| {bname} | {sum(1 for m in metrics if lo <= m['fail_score'] < hi)} |")
    A.append("")
    A.append(f"## Worst {min(len(ranked), worst_n)} holds")
    A.append("")
    A.append("Ranked by failure score; `sheet_worst.png` shows photo | this set | current build for each.")
    A.append("")
    A.append("| rank | id | score | fails | small | edge_sup | off_med | off_iqr | dE | area/r² | cen/r | reasons |")
    A.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k, m in enumerate(ranked[:worst_n], 1):
        A.append(f"| {k} | {m['hold_id']} | {m['fail_score']:.0f} | {m['hard_fail_count']} | "
                 f"{'y' if m['small_locator'] else ''} | {fnum(m['edge_support'], 2)} | "
                 f"{fmt_signed(m.get('offset_median'))} | {fnum(m.get('offset_iqr'), 2)} | "
                 f"{fnum(m['contrast_dE_median'], 1)} | {fnum(m['area_ratio_locator'], 2)} | "
                 f"{fnum(m['centroid_offset_over_r'], 2)} | {', '.join(m['fail_reasons']) or '—'} |")
    A.append("")
    A.append("## By locator source")
    A.append("")
    A.append("| source | n | edge_support p50 | offset_median p50 | area ratio p50 | score p50 |")
    A.append("|---|---|---|---|---|---|")
    for src in ("ring", "centroid"):
        sub = [m for m in ordered if m["locator_source"] == src]
        if not sub:
            continue
        A.append(f"| {src} | {len(sub)} | "
                 f"{np.median([m['edge_support'] for m in sub]):.3f} | "
                 f"{np.median([m['offset_median'] for m in sub if np.isfinite(m.get('offset_median', np.nan))]):+.2f} | "
                 f"{np.median([m['area_ratio_locator'] for m in sub]):.2f} | "
                 f"{np.median([m['fail_score'] for m in sub]):.1f} |")
    A.append("")
    if agents:
        A.append("## Cross-reference IoU (secondary, not pass/fail)")
        A.append("")
        A.append("Per-hold IoU against other sets, over the holds present in both. Agreement only — two")
        A.append("wrong sets can agree, and a set can disagree with a better one.")
        A.append("")
        A.append("| reference | n common | mean IoU | p10 | p50 | holds IoU>=0.7 |")
        A.append("|---|---|---|---|---|---|")
        for lbl, vals in agents.items():
            v = np.array([x for x in vals.values() if np.isfinite(x)])
            if v.size == 0:
                continue
            A.append(f"| {lbl} | {v.size} | {v.mean():.3f} | {np.percentile(v, 10):.3f} | "
                     f"{np.median(v):.3f} | {int((v >= 0.7).sum())} |")
        A.append("")
    A.append("## Threshold argument (measured on the reference image above)")
    A.append("")
    nf = calib.get("noise_floor", {}) if calib else {}
    ncal = len(calib.get("holds", [])) if calib else 0
    if nf:
        A.append(f"* **Edge strength floor {EDGE_ABS_MIN:.1f} dE/px.** {nf.get('n_patches', 0)} random "
                 f"{nf.get('patch_px', 40)}x{nf.get('patch_px', 40)} canonical patches of bare wall "
                 f"(>=3.2 r from every locator) have a *p95* multi-scale Lab gradient of "
                 f"{nf.get('p95_median', float('nan')):.2f} dE/px at the median patch "
                 f"(p90 across patches {nf.get('p95_p90_across_patches', float('nan')):.1f} dE/px — wall "
                 f"speckle, screws and chalk are real edges). The floor is ~2x the typical bare-wall "
                 f"strong gradient, so texture alone does not pass for a hold edge, while a real hold "
                 f"boundary on this set has a median peak gradient of "
                 f"{np.median([m['grad_peak_median'] for m in ordered]):.1f} dE/px.")
    if calib and calib.get("offset_recovery"):
        rec = {r_["true_offset"]: r_ for r_ in calib["offset_recovery"]}
        A.append(f"* **Edge support {EDGE_SUPPORT_GOOD:.2f}.** Measured transfer function "
                 f"(`calibrate.py`, {ncal} well-constrained holds, uniform normal displacement): support "
                 + ", ".join(f"{rec[d]['support_median']:.2f} at {d:+.0f} px" for d in (-2.0, 0.0, 2.0, 3.0) if d in rec)
                 + ". Support is a gross-failure gate (it only collapses past ~2.5 px), not a precision "
                 "metric; the precision comes from the signed offset.")
        A.append(f"* **Offset ±{OFFSET_MEDIAN_TOL:.1f} px.** The same calibration recovers a known uniform "
                 "normal displacement as "
                 + ", ".join(f"{rec[d]['median']:+.2f}" for d in sorted(rec) if abs(d) <= 3)
                 + f" px for true {', '.join(f'{d:+.1f}' for d in sorted(rec) if abs(d) <= 3)} "
                 f"(p10-p90 of per-hold medians ±0.25 px). {OFFSET_MEDIAN_TOL:.1f} px is ~10x that error "
                 "and below the photo's own ~2 px edge blur.")
    if rs:
        A.append(f"* **Offset IQR {OFFSET_IQR_TOL:.1f} px.** The {rs.get('n', 0)} best-measured reference "
                 f"outlines have per-hold IQR p50 {rs.get('offset_iqr_p50', float('nan')):.2f} px "
                 f"(p90 {rs.get('offset_iqr_p90', float('nan')):.2f} px); {OFFSET_IQR_TOL:.1f} px sits "
                 "between that and this set's median.")
    A.append(f"* **Contrast {CONTRAST_MIN_DE:.1f} dE.** 2.3 dE is the classic just-noticeable difference for "
             "large uniform fields; 3 dE is the level below which the outline cannot be checked by eye or "
             "by any edge method on this photo.")
    A.append("* **Locator area.** Ring locators are drawn by hand around a hold and are consistently "
             "larger than it: ring-sourced area ratio median is "
             f"{np.median([m['area_ratio_locator'] for m in ordered if m['locator_source'] == 'ring']):.2f} "
             "while centroid-sourced holds sit at 1.00 by construction. The [0.35, 2.5] band only "
             "catches gross errors.")
    if rec:
        A.append("")
        A.append("Calibration table (`calibrate.py`, uniform displacement of 60 well-constrained "
                 "reference outlines):")
        A.append("")
        A.append("| true offset (px) | recovered median | p10 | p90 | edge support |")
        A.append("|---|---|---|---|---|")
        for r_ in calib["offset_recovery"]:
            A.append(f"| {r_['true_offset']:+.1f} | {r_['median']:+.2f} | {r_['p10']:+.2f} | "
                     f"{r_['p90']:+.2f} | {r_['support_median']:.3f} |")
        A.append("")
        if 0.0 in rec:
            A.append(f"The offset is recovered to within "
                     f"{rec[0.0]['p90']-rec[0.0]['p10']:.2f} px (p10–p90) at zero displacement, and edge")
            A.append("support only reacts once the boundary is more than ~2 px from the edge.")
        else:
            A.append("This is the transfer function behind the offset and support thresholds.")
    if calib and calib.get("roughness"):
        A.append("")
        A.append("Roughness prior check (local high-pass L std, hold interior vs bare wall):")
        A.append("")
        A.append("| window (HIRES px) | inside hold | bare wall | out/in |")
        A.append("|---|---|---|---|")
        for key, v in calib["roughness"].items():
            A.append(f"| {key} | {v['inside_p50']:.2f} | {v['outside_p50']:.2f} | "
                     f"{v['ratio_out_over_in']:.2f} |")
    A.append("")
    A.append("## What this harness cannot measure")
    A.append("")
    A.append(f"* **There is no ground truth.** No hand-traced reference exists for these {n} holds, so every")
    A.append("  number is agreement-with-the-photo, not accuracy against truth. A method that looks")
    A.append("  plausible on most holds can hide inside the averages; the worst-hold sheet is the")
    A.append("  counterweight and must be looked at.")
    A.append("* **Partially visible holds.** Holds obscured by another hold, cut by the frame or in deep")
    A.append("  shadow cannot be measured; their low scores are evidence about the photo, not the method.")
    rg = calib.get("roughness", {}) if calib else {}
    if rg:
        txt = "; ".join(f"{v['inside_p50']:.1f} vs {v['outside_p50']:.1f} at {k}"
                        for k, v in rg.items())
        A.append("* **Roughness prior is contradicted.** The task assumed holds are smooth and the wall is")
        A.append(f"  rough. Measured instead (local high-pass L std, hold interior vs bare wall): {txt} —")
        A.append("  the **wall is smoother**. Holds carry shading, specular highlights and bolts.")
        A.append("  `roughness_ratio` is reported but not used as a pass/fail test: it would measure the")
        A.append("  wrong thing.")
    else:
        A.append("* **Roughness prior is contradicted.** Measured local high-pass L std is higher inside")
        A.append("  holds than on bare wall, opposite to the brief; reported but not gated.")
    A.append("* **Overlapping silhouettes.** Two holds can overlap in the photo; an outline that is")
    A.append("  correct on the visible part but cuts through the neighbour scores like a bad outline.")
    A.append(f"* **Small locators (r < {SMALL_LOCATOR_R:.0f} px).** For those holds the 1.5 px search window is comparable to")
    A.append("  the hold itself; the numbers are reported but weak.")
    A.append("")
    A.append("## Reproduce")
    A.append("")
    A.append("```bash")
    A.append("cd /data/home/Homelab")
    A.append("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \\")
    A.append(f"  scratch/lasso-v4/eval/measure.py --polys {polys_path} \\")
    A.append(f"  --photo {payload.get('photo', {}).get('path', '')} --out {path.parent}")
    A.append("```")
    A.append("")
    if payload.get("snapshot"):
        A.append(f"The measured polygons are pinned in `{payload['snapshot']}` next to this report;")
        A.append("`--polys` accepts that file, so these numbers can be reproduced even if the source")
        A.append("polygon file changes later.")
    A.append("")
    if sheet_info:
        A.append("Contact sheets (written next to this report):")
        A.append("")
        for item in sheet_info:
            A.append(f"* `{item}`")
        A.append("")
    Path(path).write_text("\n".join(A) + "\n")
    return ranked

def write_csv(path, metrics):
    keys = ["hold_id", "locator_source", "loc_r", "n_vertices", "area", "perimeter",
            "area_ratio_locator", "centroid_offset", "centroid_offset_over_r",
            "self_intersections", "tiny", "duplicate_of", "outside_image",
            "edge_support", "n_samples", "roi_grad_p90", "edge_threshold",
            "grad_peak_mean", "grad_peak_mean_norm", "grad_peak_median_norm",
            "offset_median", "offset_iqr", "offset_p10", "offset_p90",
            "offset_median_over_r", "offset_iqr_over_r", "offset_valid_frac",
            "offset_censored_frac", "pct_outline_inside", "pct_outline_outside",
            "edge_peak_ratio_median", "edge_peak_ratio_p10", "small_locator",
            "contrast_dE_median", "contrast_dE_mean", "contrast_dE_p10",
            "tex_in_median", "tex_out_median", "roughness_ratio",
            "fail_score", "hard_fail_count", "fail_reasons"]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(keys)
        for m in metrics:
            row = []
            for k in keys:
                v = m.get(k, "")
                if isinstance(v, float):
                    v = f"{v:.6g}"
                row.append(v)
            w.writerow(row)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--polys", required=True, help="polygon set: holds.json / agent results / list")
    ap.add_argument("--out", required=True, help="output directory, e.g. eval/report_current")
    ap.add_argument("--name", default=None, help="report name (default: basename of --out)")
    ap.add_argument("--photo", default=DEFAULT_PATHS["photo"])
    ap.add_argument("--locators", default=DEFAULT_PATHS["locators"])
    ap.add_argument("--current", default=DEFAULT_PATHS["current"],
                    help="reference build for the third sheet panel and IoU ('none' to skip)")
    ap.add_argument("--guides", default=DEFAULT_PATHS["guides"],
                    help="ring guide polygons (used if the file exists)")
    ap.add_argument("--agents", default=None,
                    help="comma-separated agent keys to cross-reference (default A,B,C,D if present)")
    ap.add_argument("--worst", type=int, default=40, help="number of worst holds on the sheet")
    ap.add_argument("--random-n", type=int, default=30, help="stratified random sheet size")
    ap.add_argument("--per-row", type=int, default=6, help="cells per sheet row")
    ap.add_argument("--zoom", type=float, default=3.0, help="contact-sheet zoom, display px per canonical px")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--no-sheets", action="store_true")
    ap.add_argument("--no-snapshot", action="store_true",
                    help="do not pin the measured polygons to <out>/polys_snapshot.json")
    ap.add_argument("--note", default=None,
                    help="free-text banner put at the top of REPORT.md (e.g. why this run supersedes an older one)")
    ap.add_argument("--calibration", default=None,
                    help="calibration.json used to justify the thresholds (default: beside measure.py)")
    ap.add_argument("--no-agents", action="store_true")
    return ap.parse_args(argv)


def stratified_sample(ids, metrics, n, rng):
    """Stratified by locator radius tercile x locator source; deterministic."""
    by = {m["hold_id"]: m for m in metrics}
    strata: dict[tuple, list[int]] = defaultdict(list)
    rs = np.array([by[i]["loc_r"] for i in ids])
    q1, q2 = np.percentile(rs, [33.3, 66.7])
    for i in ids:
        m = by[i]
        sz = 0 if m["loc_r"] <= q1 else (1 if m["loc_r"] <= q2 else 2)
        strata[(sz, m["locator_source"])].append(i)
    keys = sorted(strata)
    out = []
    remaining = n
    for k, key in enumerate(keys):
        pool = strata[key]
        take = min(len(pool), max(0, remaining // (len(keys) - k)))
        pick = rng.choice(np.array(pool), size=take, replace=False)
        out.extend(int(x) for x in pick)
        remaining -= take
    while len(out) < n and len(ids) > len(out):
        cand = int(rng.choice(np.array(ids)))
        if cand not in out:
            out.append(cand)
    return sorted(out)


def main(argv=None):
    args = parse_args(argv)
    t0 = time.time()
    outdir = _out_path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    name = args.name or outdir.name.replace("report_", "")
    polys_path = _resolve_in(args.polys)
    photo_path = _resolve_in(args.photo)
    loc_path = _resolve_in(args.locators)
    cur_path = None if str(args.current).lower() in ("none", "0", "") else _resolve_in(args.current)
    guides_path = _resolve_in(args.guides)

    log(f"polygons  : {polys_path}")
    log(f"photo     : {photo_path}")
    log(f"out       : {outdir}")

    cand, cand_skipped = load_polys(polys_path)
    locs = load_locators(loc_path)
    ids = sorted(i for i in cand if i in locs)
    unknown_ids = sorted(set(cand) - set(locs))
    missing_loc = sorted(set(locs) - set(cand) - set(cand_skipped))
    if unknown_ids:
        log(f"WARNING: {len(unknown_ids)} polygon ids have no locator and are skipped: {unknown_ids[:8]}")
    if missing_loc:
        log(f"NOTE: {len(missing_loc)} locator holds have no polygon in this set: {missing_loc[:8]}")
    if not ids:
        raise SystemExit("no hold ids match the locator file")

    cur, cur_skipped = load_polys(cur_path) if cur_path and cur_path.exists() else ({}, [])
    if cur_path and not cur_path.exists():
        log(f"WARNING: current build not found at {cur_path}; third panel will be blank")

    guides = {}
    guides_used = False
    if guides_path.exists():
        try:
            guides, _ = load_polys(guides_path)
            guides_used = bool(guides)
            log(f"guides    : {guides_path} ({len(guides)} polygons)")
        except SystemExit as e:
            log(f"WARNING: could not use guides file: {e}")

    agent_keys = (args.agents.split(",") if args.agents else
                  [k for k, v in DEFAULT_PATHS["agents"].items() if _rel(v).exists()])
    agent_sets: dict[str, dict[int, np.ndarray]] = {}
    if not args.no_agents:
        for k in agent_keys:
            p = _rel(DEFAULT_PATHS["agents"].get(k, "")) if k in DEFAULT_PATHS["agents"] else None
            if p and p.exists():
                try:
                    agent_sets[k], _ = load_polys(p)
                except Exception as e:  # noqa: BLE001 - external file, keep going
                    log(f"WARNING: agent {k}: {e}")

    photo = Photo(photo_path)

    metrics = []
    for k, hid in enumerate(ids):
        m = measure_hold(photo, hid, cand[hid], locs[hid])
        if guides.get(hid) is not None:
            ga = polygon_area(guides[hid])
            m["guide_area"] = ga
            m["area_ratio_guide"] = (m["area"] / ga) if ga > 0 else float("nan")
            m["iou_guide"] = None  # filled below
        metrics.append(m)
        if (k + 1) % 100 == 0:
            log(f"measured {k+1}/{len(ids)}")
    log(f"per-hold measurement done ({time.time()-t0:.1f}s)")

    by = {m["hold_id"]: m for m in metrics}

    # duplicates inside the candidate set
    dups, coincident = dup_flags(cand, ids, locs)
    for hid, other in dups.items():
        by[hid]["duplicate_of"] = other
    for hid, other in coincident.items():
        by[hid]["coincident_locator_of"] = other

    # cross-reference IoU (explicitly secondary)
    refs: dict[str, dict[int, np.ndarray]] = {}
    if cur:
        refs["current build"] = {i: cur[i] for i in ids if i in cur}
    for k, s in agent_sets.items():
        refs[f"agent {k}"] = {i: s[i] for i in ids if i in s}
    if guides:
        refs["ring guide"] = {i: guides[i] for i in ids if i in guides}
    ious = {}
    for lbl, ref in refs.items():
        ious[lbl] = iou_matrix_sets(cand, ref, ids)
    # keep the important ones on each metric row
    for lbl, vals in ious.items():
        key = {"current build": "iou_current", "ring guide": "iou_guide"}.get(lbl)
        if key is None:
            key = "iou_" + lbl.split()[-1].replace("agent ", "agent")
        for hid, v in vals.items():
            by[hid][key] = v

    # failure score + tests
    for m in metrics:
        m["fail_score"], m["components"], m["fail_reasons_list"] = failure_score(m)
        fails = hard_fail_tests(m)
        seen = set()
        merged = []
        for reason in m["fail_reasons_list"] + fails:
            if reason not in seen:
                seen.add(reason)
                merged.append(reason)
        m["fail_reasons"] = merged
        m["hard_fail_count"] = len(fails)
        # serialisable components
        m["components"] = {k: round(float(v), 4) for k, v in m["components"].items()}
        m["fail_reasons_list"] = "; ".join(m["fail_reasons"])

    ranked = sorted(metrics, key=lambda m: (-m["fail_score"], m["hold_id"]))
    worst = [m["hold_id"] for m in ranked[: args.worst]]

    rng = np.random.default_rng(args.seed)
    rand = stratified_sample(ids, metrics, min(args.random_n, len(ids)), rng)

    sheet_info = []
    if not args.no_sheets:
        s1 = make_sheet(photo, worst, cand, cur, by, outdir / "sheet_worst.png",
                        per_row=args.per_row, zoom=args.zoom,
                        title=f"WORST {len(worst)} — photo | " + name + " | current build")
        sheet_info.append(f"sheet_worst.png ({s1[1]}x{s1[0]}, worst {len(worst)})")
        s2 = make_sheet(photo, rand, cand, cur, by, outdir / "sheet_random.png",
                        per_row=args.per_row, zoom=args.zoom,
                        title=f"stratified random {len(rand)} — photo | " + name + " | current build")
        sheet_info.append(f"sheet_random.png ({s2[1]}x{s2[0]}, stratified random {len(rand)})")
        make_overview(photo, cand, cur, outdir / "overview.png")
        sheet_info.append("overview.png (whole wall, this set red, current green)")
        log("sheets written")

    elapsed = time.time() - t0
    payload = {
        "name": name,
        "polys": str(polys_path),
        "poly_hash": poly_signature(cand),
        "photo": {"path": str(photo_path), "sha256": photo.sha256, "bytes": photo.bytes,
                  "colourpassed": photo.sha256 == COLOURPASS_PHOTO_SHA256},
        "source_mtime": time.strftime("%Y-%m-%dT%H:%M:%S",
                                      time.localtime(polys_path.stat().st_mtime)),
        "source_bytes": polys_path.stat().st_size,
        "n_holds": len(metrics),
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_s": round(elapsed, 1),
        "thresholds": {
            "EDGE_ABS_MIN": EDGE_ABS_MIN, "EDGE_REL_MIN": EDGE_REL_MIN,
            "EDGE_SUPPORT_GOOD": EDGE_SUPPORT_GOOD,
            "OFFSET_MEDIAN_TOL": OFFSET_MEDIAN_TOL,
            "OFFSET_IQR_TOL": OFFSET_IQR_TOL,
            "CONTRAST_MIN_DE": CONTRAST_MIN_DE, "CONTRAST_GOOD": CONTRAST_GOOD,
            "AREA_RATIO_MIN": AREA_RATIO_MIN, "AREA_RATIO_MAX": AREA_RATIO_MAX,
            "CENTROID_TOL_R": CENTROID_TOL_R, "TINY_AREA_RATIO": TINY_AREA_RATIO,
            "SMALL_LOCATOR_R": SMALL_LOCATOR_R,
            "DUP_IOU": DUP_IOU, "COMPONENT_WEIGHTS": COMPONENT_WEIGHTS,
            "HARD_PENALTY": HARD_PENALTY,
        },
        "distribution": {k: dist_summary([m.get(k, float("nan")) for m in metrics])
                         for k in ("edge_support", "grad_peak_mean_norm", "offset_median",
                                   "offset_iqr", "offset_valid_frac", "edge_peak_ratio_median", "contrast_dE_median",
                                   "roughness_ratio", "area_ratio_locator",
                                   "centroid_offset_over_r", "area_ratio_guide", "pct_outline_inside",
                                   "pct_outline_outside", "fail_score", "hard_fail_count")},
        "counts": {
            "edge_support_fail": sum(1 for m in metrics if not (m["edge_support"] >= EDGE_SUPPORT_GOOD)),
            "offset_bias_fail": sum(1 for m in metrics if np.isfinite(m.get("offset_median", np.nan))
                                    and abs(m["offset_median"]) > OFFSET_MEDIAN_TOL),
            "offset_spread_fail": sum(1 for m in metrics if np.isfinite(m.get("offset_iqr", np.nan))
                                      and m["offset_iqr"] > OFFSET_IQR_TOL),
            "contrast_fail": sum(1 for m in metrics if not (m["contrast_dE_median"] >= CONTRAST_MIN_DE)),
            "area_fail": sum(1 for m in metrics if not (AREA_RATIO_MIN <= m["area_ratio_locator"] <= AREA_RATIO_MAX)),
            "centroid_fail": sum(1 for m in metrics if not (m["centroid_offset_over_r"] <= CENTROID_TOL_R)),
            "self_intersect": sum(1 for m in metrics if m["self_intersections"] > 0),
            "tiny": sum(1 for m in metrics if m["tiny"]),
            "duplicate": sum(1 for m in metrics if m.get("duplicate_of") is not None),
            "coincident_locator": sum(1 for m in metrics if m.get("coincident_locator_of") is not None),
            "guide_polygons": sum(1 for m in metrics if np.isfinite(m.get("area_ratio_guide", np.nan))),
            "outside_image": sum(1 for m in metrics if m["outside_image"]),
            "any_fail": sum(1 for m in metrics if m["hard_fail_count"] > 0),
            "small_locator": sum(1 for m in metrics if m["small_locator"]),
            "no_edge_support_data": sum(1 for m in metrics if not np.isfinite(m.get("edge_support", np.nan))),
            "low_contrast_lte2": sum(1 for m in metrics if not np.isfinite(m.get("contrast_dE_median", np.nan))
                                     or m["contrast_dE_median"] <= 2.0),
        },
        "iou_summary": {lbl: dist_summary(list(v.values())) for lbl, v in ious.items()},
        "worst_ids": worst,
        "random_ids": rand,
        "missing_from_set": missing_loc,
        "unknown_ids": unknown_ids,
        "skipped_ids": cand_skipped,
        "coverage": {"measured": len(metrics),
                     "skipped": len(cand_skipped),
                     "missing_from_set": len(missing_loc),
                     "unknown_ids": len(unknown_ids),
                     "expected": len(locs)},
        "per_hold": [
            {k: (None if isinstance(v, float) and not np.isfinite(v) else v)
             for k, v in m.items() if k not in ("components",)}
            for m in metrics
        ],
    }
    if not args.no_snapshot:
        write_snapshot(outdir / "polys_snapshot.json", cand)
        payload["snapshot"] = "polys_snapshot.json"
    (outdir / "metrics.json").write_text(json.dumps(payload, indent=1, default=str))
    write_csv(outdir / "metrics.csv", metrics)
    calib = None
    calib_path = (_resolve_in(args.calibration) if args.calibration
                  else Path(__file__).resolve().parent / "calibration.json")
    if calib_path.exists():
        try:
            calib = json.loads(calib_path.read_text())
        except (OSError, ValueError):
            calib = None
    write_report(outdir / "REPORT.md", name, polys_path, payload, metrics, ids, cur,
                 {"current build": ious.get("current build", {}),
                  **{k: v for k, v in ious.items() if k != "current build"}},
                 guides_used, sheet_info, elapsed, cand_skipped, args.worst, calib,
                 note=args.note, calib_path=str(calib_path))

    # console summary
    print("\n=== summary:", name, f"({len(metrics)} holds) ===")
    for k in ("edge_support", "offset_median", "offset_iqr", "contrast_dE_median",
              "roughness_ratio", "area_ratio_locator", "fail_score"):
        d = payload["distribution"][k]
        print(f"  {k:22s} mean={d.get('mean', float('nan')):8.3f}  p50={d.get('p50', float('nan')):8.3f}"
              f"  p10={d.get('p05', float('nan')):8.3f}")
    print("  fails:", json.dumps(payload["counts"]))
    print("  worst ids:", worst)
    print(f"  wrote {outdir} in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
