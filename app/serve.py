"""Dev server for the spray wall: static files plus a per-hold rebuild endpoint.

The machine's own Python has no PIL, numpy or pip, so the browser sends the
crop of the photo as raw pixels and this does pure-stdlib maths on it.

    python3 serve.py [port]

Endpoints
    GET  /*                     static files from this folder
    POST /api/rebuild           {id, points:[[x,y]...], crop:[x0,y0,w,h],
                                 pixels:"<base64 rgb>"}  -> {ok, group, hold}
    POST /api/restore           put holds.json and wall.svg back to the backup
    POST /api/request           {id, message, points}  -> queued for the agent
    GET  /api/requests          open requests plus replies since ?since=
    POST /api/reply             {id, text, changed}   -> agent's answer to a request
    GET  /api/version           wall.svg fingerprint, for hot reload
    GET  /api/review/status     how many holds are approved, which are left
    POST /api/review            {id, verdict:"good"|"redrawn", points?}  lock a hold
    GET  /api/health            counts and viewBox
    GET  /api/refine/<id>       current polygon and the crop box to refine in
    POST /api/refine            {id, crop, pixels, plus, minus, base}
                                -> {ok, id, polygon, holes, d, area, elapsed_ms}
    POST /api/refine/accept     {id, polygon, holes?, strokes}
                                -> stores polygon, rebuilds wall.svg
"""
import base64
import json
import shutil
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOLDS = HERE / "holds.json"
SVG = HERE / "wall.svg"
BACKUP = HERE / "holds.backup.json"
BACKUP_SVG = HERE / "wall.backup.svg"

sys.path.insert(0, str(HERE))
import rebuild_core as rc          # noqa: E402
import refine_core as rfc          # noqa: E402

LOCK = threading.RLock()   # handlers re-enter the queue helpers
REVIEW_LOG = HERE / "review.jsonl"
REQUESTS = HERE / "requests.jsonl"
GROUND_TRUTH = HERE / "ground_truth_verified.json"
MAX_REFINE_PIXELS = 300 * 300      # keep a hostile crop off the timing budget


def _append_request(rec):
    with LOCK:
        with REQUESTS.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")


def _read_requests():
    if not REQUESTS.exists():
        return []
    out = []
    for line in REQUESTS.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def _rewrite_requests(records):
    with LOCK:
        REQUESTS.write_text("".join(json.dumps(r) + "\n" for r in records))


def read_data():
    return json.loads(HOLDS.read_text())


def write_wall_svg(data):
    """regenerate wall.svg from holds.json, deterministically"""
    w, h = data["viewBox"][2], data["viewBox"][3]
    wall = data.get("wall", {})
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
           f'width="{w}" height="{h}" role="img" aria-label="Spray wall hold map">']
    out.append(f'<rect class="wall" x="0" y="0" width="{w}" height="{h}" fill="#14161c"/>')
    kb = wall.get("kickboard") or {}
    if kb.get("y0") and kb.get("y1"):
        out.append(f'<rect class="kickboard" x="0" y="{kb["y0"]}" '
                   f'width="{w}" height="{kb["y1"] - kb["y0"]}" fill="#8d8577"/>')
    else:
        out.append(f'<rect class="kickboard" x="0" y="{int(h * 0.898)}" width="{w}" '
                   f'height="{h - int(h * 0.898)}" fill="#8d8577"/>')

    for hold in data["holds"]:
        hid = hold["id"]
        fills = [hold["fill"]] + [p["fill"] for p in hold.get("patches", [])]
        out.append(f'<g class="hold" data-hold-id="{hid}" data-hex="{hold["fill"]}" '
                   f'data-colours="{",".join(dict.fromkeys(fills))}" '
                   f'data-shape="{hold.get("shape", "poly")}">')
        out.append(f'<path class="hold-shape" d="{hold["d"]}" fill="{hold["fill"]}" '
                   f'stroke="{hold.get("stroke", rc.darken(hold["fill"]))}" '
                   f'stroke-width="0.7"/>')
        for patch in hold.get("patches", []):
            out.append(f'<path class="hold-tone" d="{patch["d"]}" fill="{patch["fill"]}"/>')
        for i, bolt in enumerate(hold.get("bolts") or []):
            bx, by, br = bolt[0], bolt[1], bolt[2]
            colour = (hold.get("bolt_colours") or ["#3a3a3a"] * (i + 1))[i] \
                if hold.get("bolt_colours") else "#3a3a3a"
            out.append(f'<circle class="bolt-outer" cx="{bx:.1f}" cy="{by:.1f}" '
                       f'r="{br + 2.4:.2f}" fill="#1d2128"/>')
            out.append(f'<circle class="bolt-silver" cx="{bx:.1f}" cy="{by:.1f}" '
                       f'r="{br + 1.3:.2f}" fill="#c9ccd1"/>')
            out.append(f'<circle class="bolt-core" cx="{bx:.1f}" cy="{by:.1f}" '
                       f'r="{br:.2f}" fill="{colour}"/>')
        out.append("</g>")
    out.append("</svg>")
    SVG.write_text("\n".join(out))


def _smooth_outline(points):
    """the drawn line is the shape; a light smooth takes off the hand wobble"""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 3:
        raise ValueError("need at least 3 points")
    simplified = rc.simplify(pts, 1.0)
    if len(simplified) < 3:
        simplified = pts
    return rc.to_path([rc.smooth(simplified, 1)])


def _area_centroid(poly):
    """polygon area, centroid and equivalent radius"""
    n = len(poly)
    a = cx = cy = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(a) < 1e-6:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        return 0.0, sum(xs) / n, sum(ys) / n, 1.0
    a *= 0.5
    return abs(a), cx / (6 * a), cy / (6 * a), max(1.0, (abs(a) / 3.14159) ** 0.5)


def review_hold(payload):
    hid = int(payload["id"])
    verdict = str(payload.get("verdict") or "")
    data = read_data()
    hold = next((h for h in data["holds"] if h["id"] == hid), None)
    if hold is None:
        raise ValueError(f"no hold {hid}")

    stamp = {"ts": round(__import__("time").time(), 3), "verdict": verdict}
    note = str(payload.get("note") or "").strip()
    if note:
        stamp["note"] = note[:1000]
    if verdict == "good":
        hold["locked"] = True
        hold["review"] = stamp
    elif verdict in ("redrawn", "drawn"):
        points = payload.get("points") or []
        hold["d"] = _smooth_outline(points)
        poly = [(float(x), float(y)) for x, y in points]
        area, cx, cy, r = _area_centroid(poly)
        hold["cx"], hold["cy"], hold["r"] = round(cx, 2), round(cy, 2), round(r, 2)
        hold["label"] = [round(cx, 1), round(cy, 1)]
        hold["locked"] = True
        hold["shape"] = "drawn"
        stamp["verdict"] = "redrawn"
        stamp["points"] = len(points)
        hold["review"] = stamp
    elif verdict == "wrong":
        hold["review"] = dict(stamp)      # keep the note with the verdict
    else:
        raise ValueError("verdict must be good, redrawn or wrong")

    with LOCK:
        with REVIEW_LOG.open("a") as fh:
            fh.write(json.dumps({"ts": stamp["ts"], "id": hid, "verdict": verdict,
                                 "note": note or None,
                                 "points": payload.get("points") or None}) + "\n")
        HOLDS.write_text(json.dumps(data, separators=(",", ":")))
        write_wall_svg(data)

    return data, hid


def rebuild_hold(payload):
    hid = int(payload["id"])
    points = [(float(p[0]), float(p[1])) for p in payload["points"]]
    if len(points) < 3:
        raise ValueError("need at least 3 points")
    x0, y0, cw, ch = (int(v) for v in payload["crop"])
    pixels = base64.b64decode(payload["pixels"])
    if len(pixels) < cw * ch * 3:
        raise ValueError("pixel buffer too short for the crop")

    if not payload.get("force"):
        current = next((h for h in read_data()["holds"] if h["id"] == hid), None)
        if current and current.get("locked"):
            raise ValueError(
                f"hold {hid} is approved; pass force to reshape it anyway")

    rebuilt = rc.rebuild(points, (x0, y0, cw, ch), pixels, k=4, seed=hid)

    data = read_data()
    for hold in data["holds"]:
        if hold["id"] != hid:
            continue
        hold["d"] = rebuilt["d"]
        hold["fill"] = rebuilt["fill"]
        hold["stroke"] = rebuilt["stroke"]
        hold["patches"] = [{"d": p["d"], "fill": p["fill"]} for p in rebuilt["patches"]]
        hold["tones"] = [rebuilt["fill"]] + [p["fill"] for p in rebuilt["patches"]]
        hold["cx"] = rebuilt["cx"]
        hold["cy"] = rebuilt["cy"]
        hold["r"] = rebuilt["r"]
        hold["shape"] = "custom"
        hold["label"] = [round(rebuilt["cx"], 1), round(rebuilt["cy"], 1)]
        break
    else:
        raise ValueError(f"no hold {hid}")

    HOLDS.write_text(json.dumps(data, separators=(",", ":")))
    write_wall_svg(data)
    return data, hid


def _view_box():
    """viewBox is stable; read it once instead of parsing holds.json per edit"""
    vb = read_data()["viewBox"]
    return float(vb[2]), float(vb[3])


_VIEW_CACHE = {}


def view_box():
    if "w" not in _VIEW_CACHE:
        _VIEW_CACHE["w"], _VIEW_CACHE["h"] = _view_box()
    return _VIEW_CACHE["w"], _VIEW_CACHE["h"]


def _find_hold(data, hid):
    hold = next((h for h in data["holds"] if h["id"] == hid), None)
    if hold is None:
        raise ValueError(f"no hold {hid}")
    return hold


def refine_info(hid):
    """GET /api/refine/<id>: current polygon and the crop the client should send"""
    data = read_data()
    hold = _find_hold(data, hid)
    w, h = view_box()
    loops = rfc.loops_of_path(hold["d"])
    return {
        "ok": True,
        "id": hid,
        "polygon": loops[0] if loops else [],
        "holes": loops[1:],
        "d": hold["d"],
        "crop": rfc.crop_for_hold(hold, w, h),
        "viewBox": [w, h],
        "cx": hold.get("cx"),
        "cy": hold.get("cy"),
        "r": hold.get("r"),
        "fill": hold.get("fill"),
        "locked": bool(hold.get("locked")),
    }


def _stroke_points(strokes):
    total = 0
    for line in strokes or []:
        try:
            total += len(line)
        except TypeError:
            total += 1
    return total


def refine_edit(payload):
    """POST /api/refine: one stroke edit, solved locally on the crop"""
    hid = int(payload["id"])
    crop = payload.get("crop") or []
    if len(crop) != 4:
        raise ValueError("crop must be [x0,y0,w,h]")
    x0, y0, cw, ch = (int(v) for v in crop)
    if cw < 4 or ch < 4:
        raise ValueError("crop is too small")
    if cw * ch > MAX_REFINE_PIXELS:
        raise ValueError(f"crop is too large ({cw}x{ch})")
    W, H = view_box()
    if x0 < 0 or y0 < 0 or x0 + cw > W or y0 + ch > H:
        raise ValueError("crop is outside the wall")
    try:
        pixels = base64.b64decode(payload["pixels"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pixels are not valid base64: {exc}")
    need = cw * ch * 3
    if len(pixels) < need:
        raise ValueError("pixel buffer too short for the crop")

    base = payload.get("base")
    if not base:
        data = read_data()
        base = rfc.polygon_of_path(_find_hold(data, hid)["d"])
    if len(base) > 5000:
        raise ValueError("base polygon has too many points")
    plus = payload.get("plus") or []
    minus = payload.get("minus") or []
    if _stroke_points(plus) + _stroke_points(minus) > 20000:
        raise ValueError("too many stroke points")
    radius = payload.get("radius", 1)

    out = rfc.solve((x0, y0, cw, ch), pixels[:need], base, plus, minus, radius=radius)
    return {
        "ok": True,
        "id": hid,
        "polygon": out["polygon"],
        "holes": out["holes"],
        "d": out["d"],
        "area": out["area"],
        "elapsed_ms": out["elapsed_ms"],
        "colours": out.get("colours"),
        "max_cost": out.get("max_cost"),
        "crop": [x0, y0, cw, ch],
    }


def _refine_path(poly, holes):
    """the same simplify+smooth+path the review redraw uses, per loop"""
    loops = []
    for loop in [poly] + list(holes or []):
        pts = [(float(p[0]), float(p[1])) for p in loop]
        simplified = rc.simplify(pts, 1.0)
        if len(simplified) < 3:
            simplified = pts
        loops.append(rc.smooth(simplified, 1))
    return rc.to_path(loops)


def _read_ground_truth():
    if not GROUND_TRUTH.exists():
        return []
    try:
        recs = json.loads(GROUND_TRUTH.read_text())
    except ValueError:
        return []
    return recs if isinstance(recs, list) else []


def _split_strokes(strokes):
    """accept {plus:[...], minus:[...]} or [{kind, points}, ...]"""
    plus, minus = [], []
    if isinstance(strokes, dict):
        plus = strokes.get("plus") or []
        minus = strokes.get("minus") or []
    elif isinstance(strokes, list):
        for s in strokes:
            if not isinstance(s, dict):
                continue
            pts = s.get("points") or []
            if s.get("kind") == "plus":
                plus.append(pts)
            elif s.get("kind") == "minus":
                minus.append(pts)
    return plus, minus


def refine_accept(payload):
    """POST /api/refine/accept: persist the refined outline and redraw the wall"""
    hid = int(payload["id"])
    poly = payload.get("polygon") or []
    if len(poly) < 3:
        raise ValueError("polygon needs at least 3 points")
    poly = [[float(p[0]), float(p[1])] for p in poly]
    W, H = view_box()
    for x, y in poly:
        if not (-2 <= x <= W + 2 and -2 <= y <= H + 2):
            raise ValueError("polygon is outside the wall")
    holes = []
    for loop in payload.get("holes") or []:
        cleaned = [[float(p[0]), float(p[1])] for p in loop]
        if len(cleaned) >= 3:
            holes.append(cleaned)

    plus, minus = _split_strokes(payload.get("strokes"))

    data = read_data()
    hold = _find_hold(data, hid)
    d = _refine_path(poly, holes)
    area, cx, cy, r = _area_centroid(poly)
    hold["d"] = d
    hold["cx"], hold["cy"], hold["r"] = round(cx, 2), round(cy, 2), round(r, 2)
    hold["label"] = [round(cx, 1), round(cy, 1)]
    hold["locked"] = True                       # same semantics as a redrawn hold
    hold["shape"] = "drawn"
    stamp = {
        "ts": round(__import__("time").time(), 3),
        "verdict": "refined",
        "strokes": len(plus) + len(minus),
    }
    hold["review"] = stamp

    rec = {"hold_id": hid, "polygon": poly, "plus": plus, "minus": minus,
           "ts": stamp["ts"]}
    if holes:
        rec["holes"] = holes
    records = _read_ground_truth()
    records.append(rec)

    with LOCK:
        GROUND_TRUTH.write_text(json.dumps(records, separators=(",", ":")))
        HOLDS.write_text(json.dumps(data, separators=(",", ":")))
        write_wall_svg(data)

    return data, hid, area


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(HERE), **kw)

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else ""):
            sys.stderr.write("api  %s\n" % (fmt % args))
        else:
            super().log_message(fmt, *args)

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/api/version"):
            st = SVG.stat()
            return self._json({"version": f"{int(st.st_mtime)}-{st.st_size}"})
        if self.path.startswith("/api/requests"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            since = float(q.get("since", ["0"])[0] or 0)
            recs = [r for r in _read_requests() if float(r.get("ts", 0)) >= since]
            return self._json({"requests": recs})
        if self.path.startswith("/api/review/status"):
            data = read_data()
            approved = [h["id"] for h in data["holds"] if h.get("locked")]
            wrong = [h["id"] for h in data["holds"]
                     if (h.get("review") or {}).get("verdict") == "wrong"]
            return self._json({"total": len(data["holds"]),
                               "approved": len(approved),
                               "wrong": len(wrong),
                               "approved_ids": approved,
                               "wrong_ids": wrong})
        if self.path.startswith("/api/refine/"):
            from urllib.parse import urlparse
            try:
                tail = urlparse(self.path).path.rstrip("/").rsplit("/", 1)[-1]
                return self._json(refine_info(int(tail)))
            except Exception as exc:               # noqa: BLE001
                return self._json({"ok": False,
                                   "error": f"{type(exc).__name__}: {exc}"}, 400)
        if self.path == "/api/health":
            data = read_data()
            return self._json({"holds": len(data["holds"]),
                               "viewBox": data["viewBox"],
                               "backup": BACKUP.exists()})
        return super().do_GET()

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            with LOCK:
                if self.path == "/api/rebuild":
                    if not BACKUP.exists():
                        shutil.copyfile(HOLDS, BACKUP)
                        shutil.copyfile(SVG, BACKUP_SVG)
                    data, hid = rebuild_hold(payload)
                    hold = next(h for h in data["holds"] if h["id"] == hid)
                    group = self._group_markup(hold)
                    return self._json({"ok": True, "id": hid, "hold": hold,
                                       "group": group})
                if self.path == "/api/refine":
                    return self._json(refine_edit(payload))
                if self.path == "/api/refine/accept":
                    data, hid, area = refine_accept(payload)
                    hold = next(h for h in data["holds"] if h["id"] == hid)
                    return self._json({"ok": True, "id": hid, "hold": hold,
                                       "area": area,
                                       "group": self._group_markup(hold)})
                if self.path == "/api/review":
                    data, hid = review_hold(payload)
                    hold = next(h for h in data["holds"] if h["id"] == hid)
                    return self._json({"ok": True, "id": hid, "hold": hold,
                                       "group": self._group_markup(hold)})
                if self.path == "/api/request":
                    rec = {
                        "ts": __import__("time").time(),
                        "id": int(payload.get("id") or 0),
                        "message": str(payload.get("message") or "")[:2000],
                        "points": payload.get("points") or None,
                        "status": "open",
                        "reply": None,
                    }
                    _append_request(rec)
                    return self._json({"ok": True, "queued": True,
                                       "ts": rec["ts"], "id": rec["id"]})
                if self.path == "/api/reply":
                    rid = float(payload.get("id") or 0)
                    recs = _read_requests()
                    hit = 0
                    for r in recs:
                        if abs(float(r.get("ts", 0)) - rid) < 1e-6:
                            r["status"] = "done"
                            r["reply"] = str(payload.get("text") or "")
                            r["changed"] = bool(payload.get("changed"))
                            hit += 1
                    if hit:
                        _rewrite_requests(recs)
                    return self._json({"ok": bool(hit), "updated": hit})
                if self.path == "/api/restore":
                    if BACKUP.exists():
                        shutil.copyfile(BACKUP, HOLDS)
                        shutil.copyfile(BACKUP_SVG, SVG)
                    return self._json({"ok": True, "restored": True})
            return self._json({"ok": False, "error": "unknown endpoint"}, 404)
        except Exception as exc:                       # noqa: BLE001
            return self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)

    @staticmethod
    def _group_markup(hold):
        fills = [hold["fill"]] + [p["fill"] for p in hold.get("patches", [])]
        bits = [f'<g class="hold" data-hold-id="{hold["id"]}" data-hex="{hold["fill"]}" '
                f'data-colours="{",".join(dict.fromkeys(fills))}" '
                f'data-shape="{hold.get("shape", "custom")}">',
                f'<path class="hold-shape" d="{hold["d"]}" fill="{hold["fill"]}" '
                f'stroke="{hold.get("stroke", rc.darken(hold["fill"]))}" stroke-width="0.7"/>']
        for patch in hold.get("patches", []):
            bits.append(f'<path class="hold-tone" d="{patch["d"]}" fill="{patch["fill"]}"/>')
        for i, bolt in enumerate(hold.get("bolts") or []):
            bx, by, br = bolt
            colour = (hold.get("bolt_colours") or [])[i] if hold.get("bolt_colours") else "#3a3a3a"
            bits.append(f'<circle class="bolt-outer" cx="{bx:.1f}" cy="{by:.1f}" '
                        f'r="{br + 2.4:.2f}" fill="#1d2128"/>')
            bits.append(f'<circle class="bolt-silver" cx="{bx:.1f}" cy="{by:.1f}" '
                        f'r="{br + 1.3:.2f}" fill="#c9ccd1"/>')
            bits.append(f'<circle class="bolt-core" cx="{bx:.1f}" cy="{by:.1f}" '
                        f'r="{br:.2f}" fill="{colour}"/>')
        bits.append("</g>")
        return "\n".join(bits)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8100
    if not BACKUP.exists() and HOLDS.exists():
        shutil.copyfile(HOLDS, BACKUP)
        shutil.copyfile(SVG, BACKUP_SVG)
        print(f"backup written: {BACKUP.name}")
    print(f"serving {HERE} on 0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
