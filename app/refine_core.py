"""Seeded include/exclude refinement of one hold outline.

The browser sends a small crop of the rectified photo as raw RGB bytes, the
hold's current outline, and two sets of brush strokes in wall coordinates:

    plus    green "keep this" strokes   -> hard foreground seeds
    minus   red "drop this" strokes     -> hard background seeds / walls

This module grows a region out from the foreground seeds with a geodesic
Dijkstra over the 4-neighbour pixel grid.  The edge cost is the colour
distance from the pixel to a small local foreground colour model (a handful of
Lab representatives learned from the plus strokes and the safe interior of the
old outline), less a tolerance so that ordinary surface texture is free.  The
red strokes are walls, so the growth cannot cross them, and whatever they
cover is carved out of the result afterwards.  That is the dependency-free
cousin of a seeded graph cut: no graph object, no max-flow, no numpy.

Everything here is standard library.  The server's own Python has no PIL, no
numpy, no pip -- so the pixels arrive raw and the maths happens on a crop of a
couple of hundred pixels square.

Run ``python3 refine_core.py`` for a synthetic self-test and a timing check.
"""
import math
import sys
import time
from array import array
from collections import deque
from operator import and_ as _op_and
from operator import or_ as _op_or
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from rebuild_core import _srgb_to_lab, simplify, smooth, to_path, trace_loops  # noqa: E402

# crop protocol: a 200x200 crop must solve in well under 150 ms.  these are the
# knobs that keep it there.
MAX_SIDE = 240             # server-side crop cap (see crop_for_hold)
QUANT_BITS = 4             # per-channel colour quantisation for the palette
TOL_FLOOR = 5.0            # don't let a very flat hold make the tolerance zero
TOL_CEIL = 13.0
MAX_COST_FLOOR = 22        # accumulated geodesic budget, in Lab distance units
MAX_COST_CEIL = 60
RING_IN = 3                # background-sample ring: 3..14 px outside the base
RING_OUT = 14
SOFT_MIN_AREA = 24

_INVERT = bytes([1, 0]) + bytes(range(2, 256))


# ------------------------------------------------------------------ morphology
#
# A mask row is an integer whose *bytes* are 0/1: one base-256 digit per
# pixel.  That makes a one-pixel horizontal shift a shift by 8 bits and a
# 3x3 dilation five ORs on a 200-byte integer, instead of a Python loop over
# every pixel.  It is the same trick as packing bits into an int, but without
# having to pack or unpack.

def _rows(mask, w, h):
    return [int.from_bytes(mask[y * w:(y + 1) * w], "little") for y in range(h)]


def _unrows(rows, w, h):
    out = bytearray(w * h)
    for y, r in enumerate(rows):
        out[y * w:(y + 1) * w] = r.to_bytes(w, "little")
    return out


def _row_mask(w):
    return int.from_bytes(b"\x01" * w, "little")


def _dilate(mask, w, h, passes=1):
    rows = _rows(mask, w, h)
    full = _row_mask(w)
    for _ in range(passes):
        out = []
        for y in range(h):
            r = rows[y]
            if y:
                r |= rows[y - 1]
            if y + 1 < h:
                r |= rows[y + 1]
            r |= r << 8
            r |= r >> 8
            out.append(r & full)
        rows = out
    return _unrows(rows, w, h)


def _erode(mask, w, h, passes=1):
    # erosion is dilation of the complement, then complement again
    rows = _rows(mask, w, h)
    full = _row_mask(w)
    rows = [r ^ full for r in rows]
    for _ in range(passes):
        out = []
        for y in range(h):
            r = rows[y]
            if y:
                r |= rows[y - 1]
            if y + 1 < h:
                r |= rows[y + 1]
            r |= r << 8
            r |= r >> 8
            out.append(r & full)
        rows = out
    return _unrows(rows, w, h).translate(_INVERT)


def _and(a, b):
    return bytearray(map(_op_and, a, b))


def _or(a, b):
    return bytearray(map(_op_or, a, b))


def _sub(a, b):
    """a and not b"""
    return bytearray(map(_op_and, a, b.translate(_INVERT)))


def _mask_count(mask):
    return mask.count(1)


# ------------------------------------------------------------------ rasterising

def _poly_mask(points, w, h):
    """scanline fill of a polygon into a w*h bytearray (1 = inside)"""
    mask = bytearray(w * h)
    if len(points) < 3:
        return mask
    ys = [p[1] for p in points]
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(h - 1, int(math.ceil(max(ys))))
    n = len(points)
    one = b"\x01"
    for y in range(y0, y1 + 1):
        cy = y + 0.5
        crossings = []
        for i in range(n):
            ax, ay = points[i]
            bx, by = points[(i + 1) % n]
            if (ay <= cy < by) or (by <= cy < ay):
                t = (cy - ay) / (by - ay)
                crossings.append(ax + t * (bx - ax))
        crossings.sort()
        row = y * w
        for i in range(0, len(crossings) - 1, 2):
            xs = max(0, int(math.ceil(crossings[i] - 0.5)))
            xe = min(w - 1, int(math.floor(crossings[i + 1] - 0.5)))
            if xe >= xs:
                mask[row + xs:row + xe + 1] = one * (xe - xs + 1)
    return mask


def _line(mask, w, h, x0, y0, x1, y1):
    """Bresenham, clipped to the crop"""
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        if 0 <= x0 < w and 0 <= y0 < h:
            mask[y0 * w + x0] = 1
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _clip_strokes(strokes, x0, y0, w, h, margin=2):
    """drop points far outside the crop so a stray pointer cannot make the
    Bresenham loop walk a million pixels"""
    lo_x, hi_x = x0 - margin, x0 + w + margin
    lo_y, hi_y = y0 - margin, y0 + h + margin
    out = []
    for pts in strokes:
        kept = [p for p in pts if lo_x <= p[0] <= hi_x and lo_y <= p[1] <= hi_y]
        if kept:
            out.append(kept)
    return out


def _stroke_mask(strokes, w, h, x0, y0, grow=1):
    """mark brush polylines, then widen by ``grow`` pixels for brush width"""
    mask = bytearray(w * h)
    hit = False
    for pts in strokes:
        prev = None
        for px, py in pts:
            p = (int(round(px - x0)), int(round(py - y0)))
            if prev is None:
                if 0 <= p[0] < w and 0 <= p[1] < h:
                    mask[p[1] * w + p[0]] = 1
                    hit = True
            else:
                _line(mask, w, h, prev[0], prev[1], p[0], p[1])
                hit = True
            prev = p
    if hit and grow:
        mask = _dilate(mask, w, h, passes=grow)
    return mask


# ------------------------------------------------------------------ colour

def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _palettise(pixels, n, masks):
    """Map pixels to a small quantised palette; histogram three seed masks.

    Returns (pids, labs, counts) where counts holds the per-palette frequency
    inside each mask.  The palette entry's Lab is the Lab of its mean RGB, so
    JPEG noise averages out instead of costing a Lab conversion per pixel.
    """
    rr = pixels[0::3]
    gg = pixels[1::3]
    bb = pixels[2::3]
    shift = 8 - QUANT_BITS
    lut = {}
    sums = []                       # [r, g, b, count]
    pids = [0] * n
    hist = [dict() for _ in masks]
    for i, (r, g, b) in enumerate(zip(rr, gg, bb)):
        q = ((r >> shift) << (QUANT_BITS * 2)) | ((g >> shift) << QUANT_BITS) | (b >> shift)
        k = lut.get(q)
        if k is None:
            k = len(sums)
            lut[q] = k
            sums.append([r, g, b, 1])
        else:
            e = sums[k]
            e[0] += r
            e[1] += g
            e[2] += b
            e[3] += 1
        pids[i] = k
        for h, m in zip(hist, masks):
            if m[i]:
                h[k] = h.get(k, 0) + 1
    labs = []
    for e in sums:
        c = e[3]
        labs.append(_srgb_to_lab(e[0] / c, e[1] / c, e[2] / c))
    return pids, labs, hist


def _pick_reps(hist, labs, total, max_reps=8, min_share=0.012):
    """up to max_reps distinct Lab representatives, most common first"""
    if not total:
        return []
    items = sorted(hist.items(), key=lambda kv: -kv[1])
    reps = []
    seen = 0
    for k, c in items:
        if len(reps) >= 2 and c < total * min_share:
            break
        lab = labs[k]
        if all(_dist(lab, r) > 6.0 for r in reps):
            reps.append(lab)
        seen += c
        if len(reps) >= max_reps or seen >= total * 0.97:
            break
    return reps


def _fg_tolerance(hist, labs, reps, total):
    """weighted 75th percentile of distance-to-model, clamped"""
    if not total:
        return TOL_FLOOR
    pairs = []
    for k, c in hist.items():
        lab = labs[k]
        d = min(_dist(lab, r) for r in reps) if reps else 0.0
        pairs.append((d, c))
    pairs.sort()
    want = total * 0.60
    run = 0
    q = pairs[-1][0] if pairs else TOL_FLOOR
    for d, c in pairs:
        run += c
        if run >= want:
            q = d
            break
    return max(TOL_FLOOR, min(TOL_CEIL, q + 1.5))


def _palette_cost(labs, reps, bg_reps, tol, veto=4.0):
    """Edge cost per palette entry.

    Two terms, both from the local colour models:
      * distance to the nearest foreground representative, less the texture
        tolerance -- the geodesic term proper;
      * a background veto: if a pixel is closer to the background model than
        to the foreground one, dropping the growth here is cheap.  Without it
        a wall tone that happens to sit ~10 Lab from a shadowed rim colour
        would bleed a few pixels per stroke.
    """
    out = bytearray(len(labs))
    for k, lab in enumerate(labs):
        if reps:
            dfg = min(_dist(lab, r) for r in reps)
        else:
            dfg = 255.0
        c = dfg - tol
        if c < 0:
            c = 0.0
        if bg_reps:
            dbg = min(_dist(lab, r) for r in bg_reps)
            extra = dfg - dbg + veto
            if extra > 0:
                c += extra
        out[k] = 0 if c <= 0 else (255 if c > 255 else int(c))
    return out


# ------------------------------------------------------------------ mask plumbing

def _fill_holes(mask, w, h):
    """flood the outside in from the border; everything unreached is a hole"""
    n = w * h
    outside = bytearray(n)
    dq = deque()

    def push(i):
        if not mask[i] and not outside[i]:
            outside[i] = 1
            dq.append(i)

    for x in range(w):
        push(x)
        push((h - 1) * w + x)
    for y in range(1, h - 1):
        push(y * w)
        push(y * w + w - 1)
    while dq:
        i = dq.popleft()
        y, x = divmod(i, w)
        if x:
            push(i - 1)
        if x + 1 < w:
            push(i + 1)
        if y:
            push(i - w)
        if y + 1 < h:
            push(i + w)
    filled = bytearray(mask)
    for i in range(n):
        if not outside[i]:
            filled[i] = 1
    return filled


def _largest_component(mask, w, h):
    """4-connected components; returns (pixel list of the largest, its mask)"""
    n = w * h
    seen = bytearray(n)
    best = []
    for start in range(n):
        if not mask[start] or seen[start]:
            continue
        seen[start] = 1
        stack = [start]
        comp = []
        while stack:
            i = stack.pop()
            comp.append(i)
            y, x = divmod(i, w)
            if x:
                j = i - 1
                if mask[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            if x + 1 < w:
                j = i + 1
                if mask[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            if y:
                j = i - w
                if mask[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            if y + 1 < h:
                j = i + w
                if mask[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
        if len(comp) > len(best):
            best = comp
    out = bytearray(n)
    for i in best:
        out[i] = 1
    return best, out


def _grow(pcost, w, h, sources, wall, max_cost):
    """multi-source Dijkstra with integer costs and a bucket queue

    The bucket queue is Dial's algorithm: costs are small non-negative ints,
    so ``buckets[d]`` holds every pixel whose best path so far costs d.  No
    heap, no tuple allocation per push -- which is what keeps a 200x200 crop
    inside the budget.
    """
    n = w * h
    inf = 1 << 30
    dist = array("I", [inf]) * n
    buckets = [[] for _ in range(max_cost + 1)]
    for i in range(n):
        if not sources[i] or wall[i]:
            continue
        dist[i] = 0
        buckets[0].append(i)
    visited = bytearray(n)
    cur = 0
    while cur <= max_cost:
        bucket = buckets[cur]
        while bucket:
            i = bucket.pop()
            if visited[i] or dist[i] != cur:
                continue
            visited[i] = 1
            y, x = divmod(i, w)
            if x:
                j = i - 1
                if not visited[j] and not wall[j]:
                    nd = cur + pcost[j]
                    if nd <= max_cost and nd < dist[j]:
                        dist[j] = nd
                        buckets[nd].append(j)
            if x + 1 < w:
                j = i + 1
                if not visited[j] and not wall[j]:
                    nd = cur + pcost[j]
                    if nd <= max_cost and nd < dist[j]:
                        dist[j] = nd
                        buckets[nd].append(j)
            if y:
                j = i - w
                if not visited[j] and not wall[j]:
                    nd = cur + pcost[j]
                    if nd <= max_cost and nd < dist[j]:
                        dist[j] = nd
                        buckets[nd].append(j)
            if y + 1 < h:
                j = i + w
                if not visited[j] and not wall[j]:
                    nd = cur + pcost[j]
                    if nd <= max_cost and nd < dist[j]:
                        dist[j] = nd
                        buckets[nd].append(j)
        cur += 1
    return visited


def _loop_area(loop):
    a = 0.0
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a * 0.5


def _gate_for(base_mask, plus_mask, w, h):
    """where the growth is allowed to go.

    Three pixels of slack around the old outline (enough to nudge an edge),
    plus a bubble around every green stroke (enough to pull in a clipped
    chunk).  Widening the whole base to fit a distant stroke would let a halo
    grow everywhere, which is exactly what this avoids.
    """
    gate = _dilate(base_mask, w, h, 3)
    if any(plus_mask):
        gate = _or(gate, _dilate(plus_mask, w, h, 14))
    return gate


# ------------------------------------------------------------------ solver

def solve(crop, pixels, base, plus, minus, radius=1):
    """Run one refine edit.

    crop    : (x0, y0, w, h) canonical crop box
    pixels  : raw RGB bytes, w*h*3
    base    : [[x, y], ...] canonical polygon of the current outline
    plus    : [[x, y], ...] canonical points of every green stroke
    minus   : [[x, y], ...] canonical points of every red stroke

    Returns {polygon, holes, d, area, elapsed_ms, ...} with the polygon in
    canonical coordinates.
    """
    t0 = time.perf_counter()
    marks = []
    x0, y0, w, h = (int(v) for v in crop)
    n = w * h
    if w <= 2 or h <= 2:
        raise ValueError("crop is too small")
    if len(pixels) < n * 3:
        raise ValueError("pixel buffer too short for the crop")
    if not isinstance(base, (list, tuple)):
        raise ValueError("base must be a list of points")

    base_local = [(float(p[0]) - x0, float(p[1]) - y0) for p in base]
    if len(base_local) < 3:
        base_local = [(0.5, 0.5), (w - 1.5, 0.5), (w - 1.5, h - 1.5), (0.5, h - 1.5)]

    plus_strokes = _clip_strokes(_clean_strokes(plus), x0, y0, w, h)
    minus_strokes = _clip_strokes(_clean_strokes(minus), x0, y0, w, h)
    grow = max(1, min(12, int(radius or 1)))

    base_mask = _poly_mask(base_local, w, h)
    base_area = _mask_count(base_mask)
    if base_area < SOFT_MIN_AREA:
        base_mask = bytearray(n)

    # strokes in pixels, widened by ~1 px to respect the brush width
    plus_mask = _stroke_mask(plus_strokes, w, h, x0, y0, grow)
    minus_mask = _stroke_mask(minus_strokes, w, h, x0, y0, grow)
    marks.append(("masks", time.perf_counter()))

    # nothing to refine: hand the current outline straight back
    if not any(plus_mask) and not any(minus_mask):
        loops = [[(x + x0, y + y0) for x, y in base_local]] if len(base_local) >= 3 else []
        poly = [[round(p[0], 2), round(p[1], 2)] for p in loops[0]] if loops else []
        return {
            "polygon": poly,
            "holes": [],
            "d": to_path(loops),
            "area": round(abs(_loop_area(base_local)), 1) if len(base_local) >= 3 else 0.0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "seed_plus": 0, "seed_minus": 0, "colours": 0,
            "max_cost": 0,
        }

    # safe interior: eroded base, minus whatever the red brush covered
    if base_area >= SOFT_MIN_AREA:
        interior = _sub(_erode(base_mask, w, h, 2), minus_mask)
    else:
        interior = bytearray(n)

    # background sample ring just outside the old outline
    ring = _sub(_dilate(base_mask, w, h, RING_OUT) if base_area else bytearray(n),
                _dilate(base_mask, w, h, RING_IN) if base_area else bytearray(n))

    fg_masks = [plus_mask, interior]
    bg_masks = [minus_mask, ring]
    pids, labs, hists = _palettise(pixels, n, fg_masks + bg_masks)
    marks.append(("palette", time.perf_counter()))
    plus_hist, int_hist, minus_hist, ring_hist = hists

    plus_total = sum(plus_hist.values())
    int_total = sum(int_hist.values())
    reps = _pick_reps(plus_hist, labs, plus_total, max_reps=6)
    if int_total:
        reps += _pick_reps(int_hist, labs, int_total, max_reps=8)
    # merge duplicates / near duplicates
    merged = []
    for r in reps:
        if all(_dist(r, m) > 5.0 for m in merged):
            merged.append(r)
    reps = merged[:12]
    if not reps:
        raise ValueError("no foreground to refine from — paint a green stroke")

    total_fg = plus_total + int_total
    tol = _fg_tolerance({**plus_hist, **{k: v + plus_hist.get(k, 0)
                                          for k, v in int_hist.items()}},
                        labs, reps, total_fg)
    # background model: red strokes plus a ring just outside the base
    bg_reps = _pick_reps(minus_hist, labs, sum(minus_hist.values()), max_reps=4)
    bg_reps += _pick_reps(ring_hist, labs, sum(ring_hist.values()), max_reps=4)
    pcost = _palette_cost(labs, reps, bg_reps[:8], tol)
    pixcost = bytes(map(pcost.__getitem__, pids))
    marks.append(("model", time.perf_counter()))

    max_cost = max(MAX_COST_FLOOR, min(MAX_COST_CEIL, int(2.5 * tol) + 10))

    if base_area >= SOFT_MIN_AREA:
        gate = _gate_for(base_mask, plus_mask, w, h)
    else:
        gate = _dilate(plus_mask, w, h, 14)
    gate = _or(gate, plus_mask)
    wall = _or(minus_mask, gate.translate(_INVERT))

    sources = _or(plus_mask, interior)
    if not any(sources):
        sources = plus_mask

    region = _grow(pixcost, w, h, sources, wall, max_cost)
    marks.append(("grow", time.perf_counter()))
    region = _fill_holes(region, w, h)
    region = _sub(region, minus_mask)
    comp, comp_mask = _largest_component(region, w, h)
    if len(comp) < SOFT_MIN_AREA:
        raise ValueError("the strokes leave too little hold to draw")

    loops = []
    for loop in trace_loops(comp, w, h):
        if len(loop) < 6:
            continue
        area = _loop_area(loop)
        if abs(area) < 6:
            continue
        loops.append((abs(area), loop))
    if not loops:
        raise ValueError("could not trace an outline")
    loops.sort(key=lambda t: -t[0])

    out_loops = []
    for _, loop in loops:
        pts = simplify(loop, 1.2)
        if len(pts) < 3:
            pts = loop
        pts = smooth(pts, 1)
        out_loops.append([(x + x0, y + y0) for x, y in pts])

    net = sum(_loop_area(l) for l in out_loops)
    outer = out_loops[0]
    polygon = [[round(p[0], 2), round(p[1], 2)] for p in outer]
    holes = [[[round(p[0], 2), round(p[1], 2)] for p in l] for l in out_loops[1:]]

    stats = {}
    prev = t0
    for name, when in marks:
        stats[name] = round((when - prev) * 1000, 1)
        prev = when
    stats["finish"] = round((time.perf_counter() - prev) * 1000, 1)
    return {
        "polygon": polygon,
        "holes": holes,
        "d": to_path(out_loops),
        "area": round(abs(net), 1),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "stats": stats,
        "seed_plus": plus_total,
        "seed_minus": sum(minus_hist.values()),
        "colours": len(labs),
        "tol": round(tol, 2),
        "max_cost": max_cost,
    }


def _clean_strokes(strokes):
    """accept [[x,y], ...] (one line) or [[[x,y], ...], ...] (many lines)"""
    if not strokes:
        return []
    first = strokes[0]
    flat = (isinstance(first, (list, tuple)) and len(first) >= 2
            and isinstance(first[0], (int, float)))
    groups = [strokes] if flat else strokes
    out = []
    for pts in groups:
        cleaned = []
        for p in pts or []:
            try:
                cleaned.append((float(p[0]), float(p[1])))
            except (TypeError, ValueError, IndexError):
                continue
        if cleaned:
            out.append(cleaned)
    return out


# ------------------------------------------------------------------ crop box

def crop_for_hold(hold, view_w, view_h):
    """The square, native-resolution crop the client should send.

    Centred on the hold locator, three radii each way, clamped to the wall,
    with two usability guards: a minimum side for tiny holds (a 3 px hold
    still needs room to paint) and a maximum side that keeps the solve inside
    the timing budget.  Returned as [x0, y0, w, h] in canonical integer
    pixels.
    """
    W, H = int(view_w), int(view_h)
    cx, cy, r = float(hold.get("cx", 0)), float(hold.get("cy", 0)), float(hold.get("r", 12))
    half = max(3.0 * r, 18.0)
    side = min(MAX_SIDE, max(36, int(round(half * 2))))
    x0 = int(round(cx - side / 2.0))
    y0 = int(round(cy - side / 2.0))
    x0 = max(0, min(W - side, x0)) if W > side else 0
    y0 = max(0, min(H - side, y0)) if H > side else 0
    w = min(side, W - x0)
    h = min(side, H - y0)
    return [int(x0), int(y0), int(w), int(h)]


def loops_of_path(d):
    """every M/L/Z subpath of a path, largest first

    Holds are single loops in the generated data.  A hold refined with an
    enclosed exclusion has a second subpath in ``d``; the outer loop is the
    largest, and is the only thing a single-polygon ``base`` can carry.
    """
    import re
    loops = []
    for chunk in str(d).split("M")[1:]:
        vals = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", chunk)]
        pts = [[vals[i], vals[i + 1]] for i in range(0, len(vals) - 1, 2)]
        if len(pts) >= 3:
            loops.append(pts)
    loops.sort(key=lambda pts: -abs(_loop_area(pts)))
    return loops


def polygon_of_path(d):
    """the outer loop of a path (the only loop a single-polygon base holds)"""
    loops = loops_of_path(d)
    return loops[0] if loops else []


# ------------------------------------------------------------------ self-test

def _synthetic(w=200, h=200):
    """grey wall, one blue ellipse hold, deterministic JPEG-ish noise"""
    px = bytearray(w * h * 3)
    seed = 12345

    def rnd():
        nonlocal seed
        seed = (1103515245 * seed + 12345) & 0x7FFFFFFF
        return seed / 0x7FFFFFFF

    cx, cy, rx, ry = w // 2, h // 2, 46.0, 35.0
    for y in range(h):
        for x in range(w):
            i = (y * w + x) * 3
            inside = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0
            if inside:
                # blue hold with a lit top-left and a darker rim
                shade = 1.0 + 0.10 * ((cx - x) / rx) - 0.16 * (((x - cx) / rx) ** 2 +
                                                              ((y - cy) / ry) ** 2)
                r = int(max(0, min(255, 62 * shade + rnd() * 6)))
                g = int(max(0, min(255, 118 * shade + rnd() * 6)))
                b = int(max(0, min(255, 203 * shade + rnd() * 6)))
            else:
                # warm grey wall, chalky noise, a little vignette
                base = 148 + 10 * math.sin(x / 33.0) + 6 * math.cos(y / 27.0)
                r = int(max(0, min(255, base + 12 + rnd() * 14)))
                g = int(max(0, min(255, base + 6 + rnd() * 14)))
                b = int(max(0, min(255, base - 6 + rnd() * 14)))
            px[i], px[i + 1], px[i + 2] = r, g, b
    return px, (cx, cy, rx, ry)


def _ellipse(cx, cy, rx, ry, n=40, scale=1.0):
    return [[cx + rx * scale * math.cos(2 * math.pi * i / n),
             cy + ry * scale * math.sin(2 * math.pi * i / n)] for i in range(n)]


def _point_in_poly(p, poly):
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def _self_test():
    w = h = 200
    px, (cx, cy, rx, ry) = _synthetic(w, h)
    true_area = math.pi * rx * ry
    # the starting outline is deliberately a bit small
    base = _ellipse(cx, cy, rx * 0.93, ry * 0.93, 36)
    plus = [[[cx - 12, cy], [cx - 4, cy + 2], [cx + 6, cy - 1], [cx + 14, cy + 3]]]
    crop = [0, 0, w, h]

    t = time.perf_counter()
    out = solve(crop, bytes(px), base, plus, [])
    wall_ms = (time.perf_counter() - t) * 1000
    poly = out["polygon"]
    area = out["area"]
    assert len(poly) >= 8, "polygon too simple: %d pts" % len(poly)
    assert abs(area - true_area) / true_area < 0.20, \
        "area %.0f vs true %.0f" % (area, true_area)
    cx_out = sum(p[0] for p in poly) / len(poly)
    cy_out = sum(p[1] for p in poly) / len(poly)
    assert abs(cx_out - cx) < 6 and abs(cy_out - cy) < 6, "centroid moved"
    assert all(0 <= p[0] <= w and 0 <= p[1] <= h for p in poly), "outside crop"

    # a red stroke across the right half must carve a notch that is not drawn
    minus = [[[cx + 8, cy], [cx + 30, cy], [cx + 52, cy]]]
    out2 = solve(crop, bytes(px), base, plus, minus)
    assert out2["area"] < out["area"], "minus stroke did not remove anything"
    notch = [cx + 30, cy]
    assert not _point_in_poly(notch, out2["polygon"]), "minus stroke still inside"

    # no strokes: the current outline comes straight back
    out3 = solve(crop, bytes(px), base, [], [])
    assert abs(out3["area"] - abs(_loop_area(base))) < 1.0, "no-op changed the shape"

    # timing: median of five 200x200 solves
    times = []
    for _ in range(5):
        a = time.perf_counter()
        solve(crop, bytes(px), base, plus, [])
        times.append((time.perf_counter() - a) * 1000)
    times.sort()
    med = times[len(times) // 2]
    p95 = times[-1]
    print("refine_core self-test")
    print("  crop            %dx%d, %.0f colours" % (w, h, out["colours"]))
    print("  polygon         %d pts, area %.0f (true %.0f), centroid %.1f,%.1f"
          % (len(poly), area, true_area, cx_out, cy_out))
    print("  exclude         area %.0f, notch excluded" % out2["area"])
    print("  elapsed         first %.1f ms, median %.1f ms, worst %.1f ms"
          % (wall_ms, med, p95))
    assert med < 150.0, "200x200 solve took %.1f ms (budget 150)" % med
    print("  ok")


if __name__ == "__main__":
    _self_test()
