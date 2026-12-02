"""Rebuild one hold from a hand-drawn outline.

Pure standard library on purpose: the dev site is served by the machine's own
Python, which has no PIL, no numpy and no pip. Everything here works on a small
crop of pixels that the browser sends, so the heavy decoding happens in the
browser where it is free.

The output is one base shape (the drawn outline, lightly smoothed) plus a set of
flat colour patches quantised from the photo inside it, which is what gives a
hold its shading instead of a single plain fill.
"""
import math

# a patch has to be worth drawing: this share of the hold, or a distinctly
# different hue (which is how small coloured inserts survive)
MIN_PATCH_SHARE = 0.012
HUE_KEEP_DEGREES = 34.0
MERGE_DELTA_E = 8.0


# ---------------------------------------------------------------- colour

def _srgb_to_lab(r, g, b):
    def inv(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = inv(r), inv(g), inv(b)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3.0) if t > 0.008856 else 7.787 * t + 16 / 116.0

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def _hue_deg(lab):
    _, a, b = lab
    return math.degrees(math.atan2(b, a)) % 360.0


def _chroma(lab):
    return math.hypot(lab[1], lab[2])


def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _hue_gap(h1, h2):
    d = abs(h1 - h2) % 360.0
    return min(d, 360.0 - d)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def darken(hex_colour, factor=0.78):
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return _hex((r * factor, g * factor, b * factor))



def _lab_to_rgb(L, a, b):
    """inverse of _srgb_to_lab, good enough for a flat fill"""
    fy = (L + 16) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0

    def finv(t):
        return t ** 3 if t ** 3 > 0.008856 else (t - 16 / 116.0) / 7.787

    x, y, z = finv(fx) * 0.95047, finv(fy), finv(fz) * 1.08883
    r = 3.2406 * x - 1.5372 * y - 0.4986 * z
    g = -0.9689 * x + 1.8758 * y + 0.0415 * z
    bb = 0.0557 * x - 0.2040 * y + 1.0570 * z

    def gam(c):
        c = max(0.0, min(1.0, c))
        return 1.055 * (c ** (1 / 2.4)) - 0.055 if c > 0.0031308 else 12.92 * c

    return tuple(gam(c) * 255 for c in (r, g, bb))


# ---------------------------------------------------------------- geometry

def mask_from_polygon(points, w, h):
    """scanline fill of a polygon into a w*h bytearray (1 = inside)"""
    mask = bytearray(w * h)
    if len(points) < 3:
        return mask
    ys = [p[1] for p in points]
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(h - 1, int(math.ceil(max(ys))))
    n = len(points)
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
            for x in range(xs, xe + 1):
                mask[row + x] = 1
    return mask



def close_mask(mask, w, h, passes=1):
    """3x3 majority fill: closes pin-holes a highlight or bolt makes in a patch"""
    for _ in range(passes):
        out = bytearray(mask)
        for y in range(h):
            for x in range(w):
                i = y * w + x
                if mask[i]:
                    continue
                n = 0
                for dy in (-1, 0, 1):
                    yy = y + dy
                    if yy < 0 or yy >= h:
                        continue
                    for dx in (-1, 0, 1):
                        xx = x + dx
                        if 0 <= xx < w and mask[yy * w + xx]:
                            n += 1
                if n >= 5:
                    out[i] = 1
        mask = out
    return mask


def components(mask, w, h, min_pixels=1):
    """4-connected components as lists of pixel indices"""
    seen = bytearray(len(mask))
    out = []
    for start in range(len(mask)):
        if not mask[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        comp = []
        while stack:
            i = stack.pop()
            comp.append(i)
            y, x = divmod(i, w)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    j = ny * w + nx
                    if mask[j] and not seen[j]:
                        seen[j] = 1
                        stack.append(j)
        if len(comp) >= min_pixels:
            out.append(comp)
    return out


def trace_loops(comp, w, h):
    """boundary of one component as closed loops of pixel-corner points"""
    inside = set(comp)
    edges = {}

    def add(a, b):
        edges.setdefault(a, []).append(b)

    for i in comp:
        y, x = divmod(i, w)
        if (i - w) not in inside or y == 0:
            add((x, y), (x + 1, y))
        if (i + w) not in inside or y == h - 1:
            add((x + 1, y + 1), (x, y + 1))
        if (i - 1) not in inside or x == 0:
            add((x, y + 1), (x, y))
        if (i + 1) not in inside or x == w - 1:
            add((x + 1, y), (x + 1, y + 1))

    loops = []
    for start in list(edges.keys()):
        while edges.get(start):
            loop = [start]
            cur = start
            guard = 0
            while edges.get(cur) and guard < 200000:
                guard += 1
                nxt = edges[cur].pop()
                loop.append(nxt)
                cur = nxt
                if cur == start:
                    break
            if len(loop) > 8:
                loops.append(loop[:-1])
    return loops


def simplify(points, eps):
    """Douglas-Peucker"""
    if len(points) < 3:
        return points

    def dp(pts):
        if len(pts) < 3:
            return pts
        ax, ay = pts[0]
        bx, by = pts[-1]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy)
        best, idx = -1.0, 0
        for i in range(1, len(pts) - 1):
            px, py = pts[i]
            if norm == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                d = abs(dy * px - dx * py + bx * ay - by * ax) / norm
            if d > best:
                best, idx = d, i
        if best <= eps:
            return [pts[0], pts[-1]]
        return dp(pts[:idx + 1])[:-1] + dp(pts[idx:])

    # an open dp pass on a closed loop: split it in half first so it does not
    # collapse to the single chord between the start and end point
    half = len(points) // 2
    left = dp(points[:half + 1])
    right = dp(points[half:] + [points[0]])
    return left[:-1] + right[:-1]


def smooth(points, passes=1):
    """light Chaikin, keeps the loop closed"""
    for _ in range(passes):
        out = []
        n = len(points)
        for i in range(n):
            x0, y0 = points[i]
            x1, y1 = points[(i + 1) % n]
            out.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
            out.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
        points = out
    return points


def to_path(loops):
    parts = []
    for loop in loops:
        if len(loop) < 3:
            continue
        parts.append("M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in loop) + " Z")
    return " ".join(parts)


# ---------------------------------------------------------------- rebuild

def rebuild(points, crop, pixels, k=4, seed=None):
    """points: outline in wall coords. crop: (x0, y0, cw, ch). pixels: RGB bytes."""
    import random

    x0, y0, cw, ch = crop
    local = [(px - x0, py - y0) for px, py in points]
    mask = mask_from_polygon(local, cw, ch)
    total = sum(mask)
    if total < 40:
        raise ValueError("outline encloses too little of the photo")

    # sample the inside pixels in Lab
    samples = []
    for i in range(len(mask)):
        if mask[i]:
            j = i * 3
            r, g, b = pixels[j], pixels[j + 1], pixels[j + 2]
            samples.append((i, _srgb_to_lab(r, g, b), (r, g, b)))
    if len(samples) > 12000:
        random.Random(seed).shuffle(samples)
        samples = samples[:12000]

    # the base is the hold's mid-tone, not its biggest cluster: on a textured
    # hold the clusters come out near-equal, so "largest" is arbitrary and
    # tends to pick a shadow. the mid-tone is stable and the patches carry
    # the lighting.
    labs = sorted((s[1] for s in samples), key=lambda L: L[0])
    base_lab = labs[len(labs) // 2]

    centres = _kmeans([s[1] for s in samples], k, seed)
    # keep distinct colours apart, but drop anything that is the base tone
    merged = []
    for c in centres:
        if _dist(c, base_lab) <= MERGE_DELTA_E:
            continue
        if all(_dist(c, m) > MERGE_DELTA_E for m in merged):
            merged.append(c)
    centres = merged if merged else []

    # assign every masked pixel to its nearest centre; with no centres left
    # every pixel belongs to the base tone and there are simply no patches
    owner = [-1] * (cw * ch)
    for i, lab, rgb in samples:
        if not centres:
            break
        best, bi = 1e9, 0
        for ci, c in enumerate(centres):
            d = _dist(lab, c)
            if d < best:
                best, bi = d, ci
        owner[i] = bi

    counts = [0] * len(centres)
    for i in range(len(owner)):
        if owner[i] >= 0:
            counts[owner[i]] += 1

    # average the actual rgb per cluster for a truer hex than the centre
    sums = [[0.0, 0.0, 0.0, 0] for _ in centres] if centres else []
    for i, lab, rgb in samples:
        ci = owner[i]
        if ci >= 0:
            s = sums[ci]
            s[0] += rgb[0]
            s[1] += rgb[1]
            s[2] += rgb[2]
            s[3] += 1
    fills = []
    for s in sums:
        fills.append(_hex((s[0] / s[3], s[1] / s[3], s[2] / s[3])) if s[3] else "#808080")

    # patches for every cluster that is not the base tone
    patches = []
    for ci in range(len(centres)):
        if counts[ci] == 0:
            continue
        share = counts[ci] / total
        gap = _hue_gap(_hue_deg(centres[ci]), _hue_deg(base_lab))
        if share < MIN_PATCH_SHARE and gap < HUE_KEEP_DEGREES:
            continue
        m = bytearray(cw * ch)
        for i in range(len(owner)):
            if owner[i] == ci:
                m[i] = 1
        m = close_mask(m, cw, ch, passes=1)
        comps = components(m, cw, ch, min_pixels=max(12, int(total * 0.004)))
        if not comps:
            continue
        loops = []
        for comp in comps:
            for loop in trace_loops(comp, cw, ch):
                loop = simplify(loop, 1.1)
                if len(loop) >= 3:
                    # the tracer follows pixel corners, so ease the staircase
                    loop = smooth(loop, 2)
                    loops.append([(x + x0, y + y0) for x, y in loop])
        if loops:
            patches.append({"fill": fills[ci], "d": to_path(loops), "share": round(share, 3)})

    patches.sort(key=lambda p: -p["share"])

    # the drawn outline is the shape; a light smooth takes off the hand wobble
    shape = simplify([(x, y) for x, y in points], 1.0)
    if len(shape) < 3:
        shape = points[:]
    shape = smooth(shape, 1)

    # centre and equivalent radius from the mask, so the hold stays consistent
    sx = sy = 0.0
    for i in range(len(mask)):
        if mask[i]:
            y, x = divmod(i, cw)
            sx += x
            sy += y
    cx = sx / total + x0
    cy = sy / total + y0
    r = math.sqrt(total / math.pi)

    fill = _hex(tuple(int(round(c)) for c in
                      _lab_to_rgb(*base_lab)))
    return {
        "d": to_path([shape]),
        "fill": fill,
        "stroke": darken(fill),
        "patches": patches,
        "cx": round(cx, 2),
        "cy": round(cy, 2),
        "r": round(r, 2),
        "area": total,
    }


def _kmeans(labs, k, seed=None):
    import random

    rnd = random.Random(seed)
    if len(labs) <= k:
        return list(labs)
    centres = rnd.sample(labs, k)
    for _ in range(8):
        buckets = [[] for _ in centres]
        for lab in labs:
            best, bi = 1e9, 0
            for ci, c in enumerate(centres):
                d = _dist(lab, c)
                if d < best:
                    best, bi = d, ci
            buckets[bi].append(lab)
        moved = False
        for ci, bucket in enumerate(buckets):
            if not bucket:
                continue
            new = (sum(p[0] for p in bucket) / len(bucket),
                   sum(p[1] for p in bucket) / len(bucket),
                   sum(p[2] for p in bucket) / len(bucket))
            if _dist(new, centres[ci]) > 0.5:
                moved = True
            centres[ci] = new
        if not moved:
            break
    return centres
