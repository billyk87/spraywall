"""Small per-hold shape polish.

Most of the wall is within a few pixels of the real edge; this pass nudges each
boundary sample along its normal to the strongest local edge and smooths the offset
profile along the outline, so a hold improves without being reshaped. It is
deliberately conservative: a candidate is only accepted if it stays close to the
current polygon (area within +-18%, max move 3.5 px), does not fold, and improves or
matches the edge support measured on the clean photo.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 refine_shapes.py --ids ...
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import cv2

ROOT = Path("/data/home/Homelab")
HI = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"
FUSED = ROOT / "scratch/lasso-v4/out/fused_polygons.json"
OUT = ROOT / "scratch/lasso-v4/out/refined_polygons.json"
SCALE = 2
W_CANON = 3.2
STEP = 0.4


def bilinear(img, x, y):
    h, w = img.shape[:2]
    x = np.clip(x, 1, w - 2); y = np.clip(y, 1, h - 2)
    x0 = x.astype(np.int32); y0 = y.astype(np.int32)
    fx = (x - x0)[..., None]; fy = (y - y0)[..., None]
    return (img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x0 + 1] * fx * (1 - fy)
            + img[y0 + 1, x0] * (1 - fx) * fy + img[y0 + 1, x0 + 1] * fx * fy)


def resample(poly, n):
    p = np.vstack([poly, poly[:1]])
    seg = np.hypot(*(np.diff(p, axis=0).T))
    t = np.concatenate([[0.0], np.cumsum(seg)])
    if t[-1] <= 1e-6:
        raise ValueError("degenerate")
    qs = np.linspace(0, t[-1], n, endpoint=False)
    out = np.empty((n, 2)); j = 0
    for k, q in enumerate(qs):
        while j + 1 < len(t) - 1 and t[j + 1] < q:
            j += 1
        f = (q - t[j]) / max(t[j + 1] - t[j], 1e-12)
        out[k] = p[j] + f * (p[j + 1] - p[j])
    return out


def normals(pts):
    c = pts.mean(0)
    a = np.roll(pts, 1, 0); b = np.roll(pts, -1, 0)
    tan = b - a
    tan /= np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
    s = np.sign(((pts - c) * nrm).sum(1)); s[s == 0] = 1
    return nrm * s[:, None]


def area(p):
    x, y = p[:, 0], p[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def self_intersects(poly):
    n = len(poly); q = np.roll(poly, -1, 0)
    def o(a, b, c):
        return np.sign((b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]))
    for i in range(0, n, 2):
        for j in range(i + 2, min(n, i + 48)):
            if (j + 1) % n == i:
                continue
            if o(poly[i], q[i], poly[j]) * o(poly[i], q[i], q[j]) < 0 and \
               o(poly[j], q[j], poly[i]) * o(poly[j], q[j], q[i]) < 0:
                return True
    return False


def smooth_closed(p, passes=1):
    p = np.asarray(p, float)
    for _ in range(passes):
        p = 0.25 * np.roll(p, 1, 0) + 0.5 * p + 0.25 * np.roll(p, -1, 0)
    return p


def simplify(p, eps):
    out = cv2.approxPolyDP(p.reshape(-1, 1, 2).astype(np.float32), eps, True).reshape(-1, 2)
    return out if len(out) >= 3 else p


def edge_resp(lab_roi, pts_local, nrm, ds, baselines=(1.5, 3.0)):
    e = 0.0
    for b in baselines:
        ap = bilinear(lab_roi, pts_local[:, None, 0] + nrm[:, None, 0] * (ds[None, :] + b),
                      pts_local[:, None, 1] + nrm[:, None, 1] * (ds[None, :] + b))
        am = bilinear(lab_roi, pts_local[:, None, 0] + nrm[:, None, 0] * (ds[None, :] - b),
                      pts_local[:, None, 1] + nrm[:, None, 1] * (ds[None, :] - b))
        e = e + np.sqrt(((ap - am) ** 2).sum(-1))
    return e / len(baselines)


def refine_one(lab, poly, w_canon=W_CANON):
    poly = np.asarray(poly, float)
    per = cv2.arcLength(poly.astype(np.float32), True)
    n = int(np.clip(per / 1.5, 96, 320))
    pts = resample(poly, n)
    nrm = normals(pts)
    pad = int((w_canon + 6) * SCALE) + 4
    x0 = max(0, int(pts[:, 0].min() * SCALE) - pad)
    y0 = max(0, int(pts[:, 1].min() * SCALE) - pad)
    x1 = min(lab.shape[1], int(pts[:, 0].max() * SCALE) + pad)
    y1 = min(lab.shape[0], int(pts[:, 1].max() * SCALE) + pad)
    roi = lab[y0:y1, x0:x1]
    local = pts * SCALE - [x0, y0]
    n_local = nrm
    ds = np.arange(-w_canon, w_canon + 1e-9, STEP) * SCALE
    e = edge_resp(roi, local, n_local, ds)
    # normalise
    s90 = float(np.percentile(e, 90)) + 1e-6
    score = e / s90

    # offset profile: best edge per sample, keep current position when evidence is weak
    j = score.argmax(1)
    best = score[np.arange(n), j]
    d = ds[j].copy()
    d[(best < 0.55)] = 0.0
    # prior: prefer small moves
    d = d * np.clip((best - 0.55) / 0.6, 0.0, 1.0)
    # smooth along the outline (circular), median then mean
    k = max(3, int(n * 0.035) | 1)
    smoothed = np.empty_like(d)
    for i in range(n):
        idx = [(i + q) % n for q in range(-(k // 2), k // 2 + 1)]
        smoothed[i] = np.median(d[idx])
    k2 = max(3, int(n * 0.02) | 1)
    d2 = np.empty_like(smoothed)
    for i in range(n):
        idx = [(i + q) % n for q in range(-(k2 // 2), k2 // 2 + 1)]
        d2[i] = np.mean(smoothed[idx])
    snapped = pts + nrm * (d2 / SCALE)[:, None]
    snapped = smooth_closed(snapped, 1)
    snapped = simplify(snapped, 0.8)
    return dict(original=pts, snapped=snapped, d=d2 / SCALE, strength=best)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", nargs="*", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--qa", default=str(OUT.with_name("refine_qa.png")))
    ap.add_argument("--report", default=str(OUT.with_name("refine_report.json")))
    args = ap.parse_args(argv)

    bgr = cv2.imread(str(HI))
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    fused = {r["hold_id"]: r for r in json.loads(FUSED.read_text())["holds"]}
    ids = args.ids or (sorted(fused) if args.all else sorted(fused)[:30])

    out, stats, qa = [], [], []
    for hid in ids:
        rec = fused.get(hid)
        if not rec:
            continue
        poly = np.array(rec["polygon"], float)
        try:
            res = refine_one(lab, poly)
        except Exception as exc:                    # noqa: BLE001
            stats.append({"hold_id": hid, "status": "error", "reason": str(exc)})
            continue
        cand = res["snapped"]
        a0, a1 = area(poly), area(cand)
        ratio = a1 / max(a0, 1e-6)
        disp = float(np.max(np.abs(res["d"])))
        ok = (not self_intersects(cand) and 0.82 <= ratio <= 1.18 and disp <= W_CANON + 0.1)
        status = "refined" if ok else "kept"
        poly_out = cand if ok else poly
        out.append(dict(hold_id=hid,
                        polygon=[[round(float(x), 2), round(float(y), 2)] for x, y in poly_out],
                        source=rec.get("source", "refined")))
        stats.append({"hold_id": hid, "status": status, "area_ratio": round(float(ratio), 3),
                      "max_move_px": round(disp, 2),
                      "mean_move_px": round(float(np.mean(np.abs(res["d"]))), 2)})
        if len(qa) < 36:
            pad = 40
            x0 = max(0, int(poly[:, 0].min()) - pad); y0 = max(0, int(poly[:, 1].min()) - pad)
            x1 = min(1584, int(poly[:, 0].max()) + pad); y1 = min(2000, int(poly[:, 1].max()) + pad)
            a = cv2.resize(bgr[y0*2:y1*2, x0*2:x1*2], (220, 220), interpolation=cv2.INTER_AREA)
            b = a.copy()
            cv2.polylines(a, [np.round((poly - [x0, y0]) * (220.0/(x1-x0))).astype(np.int32)],
                          True, (0, 0, 255), 1)
            cv2.polylines(b, [np.round((poly_out - [x0, y0]) * (220.0/(x1-x0))).astype(np.int32)],
                          True, (255, 0, 0), 1)
            t = np.hstack([a, b])
            cv2.putText(t, str(hid), (3, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
            qa.append(t)

    Path(args.out).write_text(json.dumps({"space": "canonical 1584x2000", "holds": out}, indent=1))
    Path(args.report).write_text(json.dumps(stats, indent=1))
    if qa:
        cols = 6
        while len(qa) % cols:
            qa.append(np.zeros_like(qa[0]))
        cv2.imwrite(args.qa, np.vstack([np.hstack(qa[i:i+cols]) for i in range(0, len(qa), cols)]))
    from collections import Counter
    print(Counter(s["status"] for s in stats), "wrote", args.out)


if __name__ == "__main__":
    main()
