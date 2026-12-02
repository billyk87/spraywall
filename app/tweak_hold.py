"""Adjust one hold — the operations a chat request usually asks for.

This is the agent's side of the in-page chat: a request lands in requests.jsonl,
this changes the hold in holds.json, regenerates wall.svg, and the page picks
the change up on its next poll.

    tweak_hold.py --id 153 --show
    tweak_hold.py --id 153 --lighten 1.12
    tweak_hold.py --id 153 --saturate 1.2
    tweak_hold.py --id 153 --recolour --k 5
    tweak_hold.py --id 153 --bolt-auto
    tweak_hold.py --id 153 --bolt 792,656 --bolt-r 3.2
    tweak_hold.py --id 153 --no-bolt
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

from PIL import Image

HERE = Path("/data/home/Homelab/projects/spraywall-dev")
HOLDS = HERE / "holds.json"
PHOTO = HERE / "rectified.jpg"

sys.path.insert(0, str(HERE))
import rebuild_core as rc      # noqa: E402
from serve import write_wall_svg   # noqa: E402


# ---------------------------------------------------------------- colour

def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hsv(r, g, b):
    r, g, b = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    v = mx
    s = 0.0 if mx == 0 else (mx - mn) / mx
    if mx == mn:
        h = 0.0
    elif mx == r:
        h = (60 * ((g - b) / (mx - mn))) % 360
    elif mx == g:
        h = 60 * ((b - r) / (mx - mn)) + 120
    else:
        h = 60 * ((r - g) / (mx - mn)) + 240
    return h, s, v


def _hsv_to_hex(h, s, v):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, max(0, min(1, s)),
                                  max(0, min(1, v)))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def scale_light(hex_colour, factor):
    h, s, v = _rgb_to_hsv(*_hex_to_rgb(hex_colour))
    return _hsv_to_hex(h, s, v * factor)


def scale_sat(hex_colour, factor):
    h, s, v = _rgb_to_hsv(*_hex_to_rgb(hex_colour))
    return _hsv_to_hex(h, s * factor, v)


# ---------------------------------------------------------------- geometry

def polygon_of(d):
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    return list(zip(nums[0::2], nums[1::2]))


def find_bolt(hold, photo):
    """darkest compact blob inside the hold, as (x, y, r)"""
    poly = polygon_of(hold["d"])
    pad = 6
    x0 = max(0, int(min(p[0] for p in poly)) - pad)
    y0 = max(0, int(min(p[1] for p in poly)) - pad)
    x1 = min(photo.width, int(max(p[0] for p in poly)) + pad)
    y1 = min(photo.height, int(max(p[1] for p in poly)) + pad)
    crop = photo.crop((x0, y0, x1, y1)).convert("RGB")
    cw, ch = crop.size
    px = crop.load()

    local = [(p[0] - x0, p[1] - y0) for p in poly]
    mask = rc.mask_from_polygon(local, cw, ch)

    inside = [sum(px[x, y]) / 3.0 for y in range(ch) for x in range(cw)
              if mask[y * cw + x]]
    if not inside:
        return None
    base = sorted(inside)[int(len(inside) * 0.75)]

    dark = bytearray(cw * ch)
    for y in range(ch):
        for x in range(cw):
            if mask[y * cw + x] and sum(px[x, y]) / 3.0 < base * 0.62:
                dark[y * cw + x] = 1

    comps = rc.components(dark, cw, ch, min_pixels=6)
    if not comps:
        return None
    cx, cy = sum(p[0] for p in local) / len(local), sum(p[1] for p in local) / len(local)

    best, best_score = None, -1
    for comp in comps:
        xs = [i % cw for i in comp]
        ys = [i // cw for i in comp]
        bw = max(xs) - min(xs) + 1
        bh = max(ys) - min(ys) + 1
        area = len(comp)
        fill = area / float(bw * bh)
        circ = 4 * math.pi * area / (2.0 * (bw + bh)) ** 2
        mx = sum(xs) / area
        my = sum(ys) / area
        if not (2 <= bw <= 14 and 2 <= bh <= 14):
            continue
        if abs(bw - bh) > 4:
            continue
        score = fill * circ - 0.02 * math.hypot(mx - cx, my - cy)
        if score > best_score:
            best_score = score
            best = (mx + x0, my + y0, max(bw, bh) / 2.0)
    return best


# ---------------------------------------------------------------- ops

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=int, required=True)
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--lighten", type=float)
    ap.add_argument("--saturate", type=float)
    ap.add_argument("--recolour", action="store_true")
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--bolt-auto", action="store_true")
    ap.add_argument("--bolt", help="x,y")
    ap.add_argument("--bolt-r", type=float, default=None)
    ap.add_argument("--no-bolt", action="store_true")
    args = ap.parse_args()

    data = json.loads(HOLDS.read_text())
    hold = next((h for h in data["holds"] if h["id"] == args.id), None)
    if hold is None:
        sys.exit(f"no hold {args.id}")

    if args.show or not any([args.lighten, args.saturate, args.recolour,
                             args.bolt_auto, args.bolt, args.no_bolt]):
        print(f"hold {hold['id']}  fill {hold['fill']}  stroke {hold['stroke']}")
        print(f"  r {hold['r']}  at ({hold['cx']}, {hold['cy']})  shape {hold.get('shape')}")
        print(f"  patches {len(hold.get('patches') or [])}: "
              f"{[p['fill'] for p in (hold.get('patches') or [])]}")
        print(f"  bolts {hold.get('bolts')}  colours {hold.get('bolt_colours')}")
        return

    photo = Image.open(PHOTO).convert("RGB")
    changed = []

    if args.lighten:
        hold["fill"] = scale_light(hold["fill"], args.lighten)
        hold["stroke"] = rc.darken(hold["fill"])
        for p in hold.get("patches") or []:
            p["fill"] = scale_light(p["fill"], args.lighten)
        hold["tones"] = [hold["fill"]] + [p["fill"] for p in hold.get("patches") or []]
        changed.append(f"lightness x{args.lighten}")

    if args.saturate:
        hold["fill"] = scale_sat(hold["fill"], args.saturate)
        hold["stroke"] = rc.darken(hold["fill"])
        for p in hold.get("patches") or []:
            p["fill"] = scale_sat(p["fill"], args.saturate)
        hold["tones"] = [hold["fill"]] + [p["fill"] for p in hold.get("patches") or []]
        changed.append(f"saturation x{args.saturate}")

    if args.recolour:
        poly = polygon_of(hold["d"])
        pad = 8
        x0 = max(0, int(min(p[0] for p in poly)) - pad)
        y0 = max(0, int(min(p[1] for p in poly)) - pad)
        x1 = min(photo.width, int(max(p[0] for p in poly)) + pad)
        y1 = min(photo.height, int(max(p[1] for p in poly)) + pad)
        crop = photo.crop((x0, y0, x1, y1))
        out = rc.rebuild(poly, (x0, y0, x1 - x0, y1 - y0), crop.tobytes(),
                         k=args.k, seed=hold["id"])
        hold["fill"] = out["fill"]
        hold["stroke"] = out["stroke"]
        hold["patches"] = out["patches"]
        hold["tones"] = [out["fill"]] + [p["fill"] for p in out["patches"]]
        changed.append(f"recoloured k={args.k} ({len(out['patches'])} patches)")

    if args.recolour or args.bolt_auto:
        b = find_bolt(hold, photo)
        if b:
            r = args.bolt_r or max(1.8, min(6.5, b[2] * 0.8))
            hold["bolts"] = [[round(b[0], 1), round(b[1], 1), round(r, 2)]]
            hold["bolt_colours"] = ["#3b3b3b"]
            changed.append(f"bolt auto at ({b[0]:.0f},{b[1]:.0f}) r{r:.1f}")
        elif args.bolt_auto:
            hold["bolts"] = []
            hold["bolt_colours"] = []
            changed.append("no bolt found")

    if args.bolt:
        bx, by = (float(v) for v in args.bolt.split(","))
        r = args.bolt_r or (hold.get("bolts") or [[0, 0, 2.5]])[0][2]
        hold["bolts"] = [[bx, by, r]]
        hold["bolt_colours"] = ["#3b3b3b"]
        changed.append(f"bolt moved to ({bx:.0f},{by:.0f}) r{r}")

    if args.no_bolt:
        hold["bolts"] = []
        hold["bolt_colours"] = []
        changed.append("bolt removed")

    HOLDS.write_text(json.dumps(data, separators=(",", ":")))
    write_wall_svg(data)
    print(f"hold {args.id}: " + "; ".join(changed) + "  -> holds.json + wall.svg rewritten")


if __name__ == "__main__":
    main()
