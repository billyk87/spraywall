"""SAM 2 outline pass: re-segment every hold on the clean photo.

Each hold is prompted with its previous outline: a box (two paddings) and the ring
guide's box, an interior point (distance-transform maximum), and the interior points
of neighbouring holds as negative points; plus point-only prompts so a hold whose
previous outline was far too big can still come out tight. Every prompt returns 3
masks; each mask is cleaned (component on the prior, holes filled, thin spurs
trimmed when that costs < 8% of the area) and gated (overlap with the prior, area
ratio, no overlap with neighbours, not touching the crop, not ragged). Survivors are
ranked by SAM's own score, agreement with the other survivors, edge strength along
the boundary and raggedness. The best and up to 3 distinct alternatives are written.

    pip install torch torchvision opencv-python-headless \
        "git+https://github.com/facebookresearch/sam2.git"
    curl -LO https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt
    python3 core/sam_outline.py --ckpt sam2.1_hiera_large.pt [ids...]

~90 s for all holds on a 12 GB GPU; runs on CPU too (slowly).
"""
import argparse, json, math
from pathlib import Path
import numpy as np, cv2, torch
from sam2.build_sam import build_sam2
from sam2.sam2_image_predictor import SAM2ImagePredictor

PIPE = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--photo", default=str(PIPE / "out/clean/clean_hi.png"), help="clean photo, 2x canonical (core/clean_source.py)")
ap.add_argument("--polys", default=str(PIPE / "out/refined7_polygons.json"), help="previous outlines (the prompts)")
ap.add_argument("--guides", default=str(PIPE / "out/guides.json"))
ap.add_argument("--ckpt", required=True, help="sam2.1_hiera_large.pt")
ap.add_argument("--out", default=str(PIPE / "out/sam_candidates_run.json"))
ap.add_argument("ids", nargs="*", type=int)
A = ap.parse_args()
photo_p, polys_p, guides_p, ckpt, out_p = A.photo, A.polys, A.guides, A.ckpt, A.out
only = set(A.ids)
S = 2.0  # hires / canonical

img = cv2.cvtColor(cv2.imread(photo_p), cv2.COLOR_BGR2RGB)
IH, IW = img.shape[:2]
holds = json.load(open(polys_p))["holds"]
guides = {int(g["hold_id"]): np.array(g["guide_canon"], float)
          for g in json.load(open(guides_p))["holds"]}
P = {h["hold_id"]: np.array(h["polygon"], float) for h in holds}


def poly_mask(poly, shape, off, scale):
    m = np.zeros(shape, np.uint8)
    q = np.round((poly * scale - off) * 4).astype(np.int32)
    cv2.fillPoly(m, [q], 1, lineType=cv2.LINE_8, shift=2)
    return m.astype(bool)


def interior_point(mask):
    d = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)
    y, x = np.unravel_index(np.argmax(d), d.shape)
    return np.array([x, y], float), float(d[y, x])


def clean(mask, seed_mask):
    m = mask.astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    if n <= 1:
        return None
    # keep the component(s) that overlap the prior; at least the best one
    ov = [(np.count_nonzero(seed_mask & (lab == i)), i) for i in range(1, n)]
    ov.sort(reverse=True)
    if ov[0][0] == 0:
        return None
    keep = np.zeros_like(m)
    tot = sum(o for o, _ in ov)
    for o, i in ov:
        if o >= 0.08 * tot or i == ov[0][1]:
            keep[lab == i] = 1
    # fill holes (bolt holes, dimples)
    cnts, _ = cv2.findContours(keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    filled = np.zeros_like(keep)
    cv2.drawContours(filled, cnts, -1, 1, -1)
    # bridge multi-piece results into one silhouette only if pieces are close
    if len(cnts) > 1:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        closed = cv2.morphologyEx(filled, cv2.MORPH_CLOSE, k)
        cnts2, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if len(cnts2) == 1:
            filled = np.zeros_like(keep)
            cv2.drawContours(filled, cnts2, -1, 1, -1)
        else:
            big = max(cnts, key=cv2.contourArea)
            filled = np.zeros_like(keep)
            cv2.drawContours(filled, [big], -1, 1, -1)
    # light open to drop 1-2 px spurs
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    filled = cv2.morphologyEx(filled, cv2.MORPH_OPEN, k3)
    if filled.sum() < 30:
        return None
    return filled.astype(bool)


def to_poly(mask_soft, off):
    """Contour of a soft mask at 4x supersampling, back to canonical coords."""
    up = cv2.resize(mask_soft.astype(np.float32), None, fx=4, fy=4,
                    interpolation=cv2.INTER_LINEAR)
    b = (up > 0.5).astype(np.uint8)
    cnts, _ = cv2.findContours(b, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)
    c = cv2.approxPolyDP(c, 0.35 * 4 * S, True)  # 0.35 canonical px
    pts = c[:, 0, :].astype(float) / 4.0 + 0.125
    return (pts + off) / S


def grad_img(crop):
    lab = cv2.cvtColor(cv2.GaussianBlur(crop, (0, 0), 1.0), cv2.COLOR_RGB2LAB).astype(np.float32)
    g = np.zeros(crop.shape[:2], np.float32)
    for c in range(3):
        gx = cv2.Sobel(lab[..., c], cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(lab[..., c], cv2.CV_32F, 0, 1, ksize=3)
        g += gx * gx + gy * gy
    g = np.sqrt(g)
    return g / max(np.percentile(g, 90), 1e-3)


def shape_metrics(m, g):
    m8 = m.astype(np.uint8)
    cnts, _ = cv2.findContours(m8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cnts, key=cv2.contourArea)
    per = cv2.arcLength(c, True)
    sm = cv2.approxPolyDP(c, 2.5, True)
    jag = per / max(cv2.arcLength(sm, True), 1)
    # edge strength: best gradient within 2 px of each boundary pixel
    gd = cv2.dilate(g, np.ones((5, 5), np.uint8))
    pts = c[:, 0, :]
    edge = float(np.mean(np.minimum(gd[pts[:, 1], pts[:, 0]], 3.0)))
    hull = cv2.convexHull(c)
    solid = cv2.contourArea(c) / max(cv2.contourArea(hull), 1)
    return jag, edge, solid


def iou(a, b):
    u = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / u if u else 0.0


def main():
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = build_sam2("configs/sam2.1/sam2.1_hiera_l.yaml", ckpt, device=dev)
    pred = SAM2ImagePredictor(model)
    out = []
    ids = [h["hold_id"] for h in holds if not only or h["hold_id"] in only]
    for n, hid in enumerate(ids):
        poly = P[hid]
        x0, y0 = poly.min(0) * S
        x1, y1 = poly.max(0) * S
        bw, bh = x1 - x0, y1 - y0
        side = max(bw, bh) * 2.4 + 60
        side = max(side, 220)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        cx0 = int(max(0, min(IW - side, cx - side / 2)))
        cy0 = int(max(0, min(IH - side, cy - side / 2)))
        cx1, cy1 = int(min(IW, cx0 + side)), int(min(IH, cy0 + side))
        crop = img[cy0:cy1, cx0:cx1]
        off = np.array([cx0, cy0], float)
        shape = crop.shape[:2]
        prior = poly_mask(poly, shape, off, S)
        pin, prad = interior_point(prior)

        # neighbours: interior points of other holds near this one -> negatives
        negs = []
        others = np.zeros(shape, bool)
        for oid, op in P.items():
            if oid == hid:
                continue
            q = op * S - off
            if q[:, 0].max() < 0 or q[:, 1].max() < 0 or q[:, 0].min() > shape[1] or q[:, 1].min() > shape[0]:
                continue
            om = poly_mask(op, shape, off, S)
            if not om.any():
                continue
            others |= om
            # only use as negative if it sits near the box
            ex = 0.35 * max(bw, bh)
            oq = op * S
            if (oq[:, 0].max() > x0 - ex and oq[:, 0].min() < x1 + ex and
                    oq[:, 1].max() > y0 - ex and oq[:, 1].min() < y1 + ex):
                ip, r = interior_point(om & ~prior)
                if r >= 2:
                    negs.append(ip)
        pred.set_image(crop)
        G = grad_img(crop)
        prior_d = cv2.dilate(prior.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
        cands = []
        g = guides.get(hid)
        boxes = []
        for pad in (0.06, 0.15):
            px, py = pad * bw + 3, pad * bh + 3
            boxes.append(("cur%.2f" % pad, np.array([x0 - px, y0 - py, x1 + px, y1 + py]) - [*off, *off]))
        if g is not None:
            gx0, gy0 = g.min(0) * S
            gx1, gy1 = g.max(0) * S
            boxes.append(("ring", np.array([gx0, gy0, gx1, gy1]) - [*off, *off]))
        boxes.append(("pt", None))
        for name, box in boxes:
            for use_neg in (True, False):
                pts = [pin] + (negs if use_neg else [])
                lab = [1] + ([0] * len(negs) if use_neg else [])
                masks, scores, logits = pred.predict(
                    point_coords=np.array(pts), point_labels=np.array(lab),
                    box=None if box is None else box, multimask_output=True, return_logits=True)
                for k in range(len(scores)):
                    soft = 1 / (1 + np.exp(-masks[k]))
                    m = clean(soft > 0.5, prior)
                    if m is None:
                        continue
                    # trim thin spurs (bolt loops, shadow tails) if it costs < 8% area
                    rr = max(2, int(round(0.035 * 2 * math.sqrt(m.sum() / math.pi))))
                    ko = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rr + 1, 2 * rr + 1))
                    mo = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, ko).astype(bool)
                    if mo.sum() >= 0.92 * m.sum():
                        mo = clean(mo, prior)
                        if mo is not None:
                            m = mo
                    soft = np.where(m, np.maximum(soft, 0.51), np.minimum(soft, 0.49))
                    ar = m.sum() / max(prior.sum(), 1)
                    edge_touch = m[0].any() or m[-1].any() or m[:, 0].any() or m[:, -1].any()
                    over = np.count_nonzero(m & others) / max(m.sum(), 1)
                    inside = np.count_nonzero(m & prior_d) / max(m.sum(), 1)
                    jag, edge, solid = shape_metrics(m, G)
                    cands.append(dict(name=f"{name}{'-n' if use_neg else ''}#{k}",
                                      inside=float(inside), jag=float(jag), edge=edge, solid=float(solid),
                                      score=float(scores[k]), iou_prior=iou(m, prior),
                                      area_ratio=float(ar), overlap=float(over),
                                      touch=bool(edge_touch), mask=m, soft=soft))
        ok = [c for c in cands if (c["iou_prior"] >= 0.45 and 0.55 <= c["area_ratio"] <= 1.8
              or c["inside"] >= 0.9 and 0.2 <= c["area_ratio"] < 0.55)
              and c["overlap"] < 0.12 and not c["touch"] and c["jag"] < 1.6]
        rec = dict(hold_id=hid, n_cands=len(cands), n_ok=len(ok))
        if ok:
            # agreement: candidates that many prompts converge on are more trustworthy
            for c in ok:
                c["agree"] = float(np.mean([iou(c["mask"], o["mask"]) for o in ok]))
                c["rank"] = (c["score"] + 0.5 * c["agree"] + 0.15 * c["iou_prior"] - 0.8 * c["overlap"]
                             + 0.35 * min(c["edge"], 2.0) - 1.0 * max(0.0, c["jag"] - 1.15))
            ok.sort(key=lambda c: -c["rank"])
            best = ok[0]
            alts = []
            for c in ok[1:]:
                if all(iou(c["mask"], a["mask"]) < 0.9 for a in [best] + alts):
                    alts.append(c)
                if len(alts) == 3:
                    break
            rec["alts"] = []
            for c in alts:
                pa = to_poly(c["soft"], off)
                if pa is not None and len(pa) >= 5:
                    rec["alts"].append(dict(cand=c["name"], rank=round(c["rank"], 3),
                                            polygon=[[round(float(a), 2), round(float(b), 2)] for a, b in pa]))
            poly2 = to_poly(best["soft"], off)
            if poly2 is not None and len(poly2) >= 5:
                rec.update(rank=round(best["rank"], 3), polygon=[[round(float(a), 2), round(float(b), 2)] for a, b in poly2],
                           cand=best["name"], score=round(best["score"], 4),
                           agree=round(best["agree"], 3), iou_prior=round(best["iou_prior"], 3),
                           area_ratio=round(best["area_ratio"], 3), overlap=round(best["overlap"], 3),
                           edge=round(best["edge"], 3), jag=round(best["jag"], 3), solid=round(best["solid"], 3))
        out.append(rec)
        if n % 25 == 0:
            print(n, hid, {k: v for k, v in rec.items() if k != "polygon"}, flush=True)
    json.dump({"space": "canonical 1584x2000", "method": "sam2.1_hiera_large, prompted by current outline",
               "holds": out}, open(out_p, "w"))
    print("wrote", out_p, sum(1 for r in out if "polygon" in r), "/", len(out))


if __name__ == "__main__":
    with torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
        main()
