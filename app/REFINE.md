# Refine a hold with include / exclude strokes

A Samsung-Gallery-style cutout editor for one hold: paint green over what to
keep, red over what to drop, and the outline is recomputed on the server in
about 50 ms. It is a single-hold tool bolted onto the existing review modal,
not a second viewer.

    http://192.168.0.76:8100/

## The interaction

1. **Click a hold** in the vector wall. Its 3×-padded native crop opens in the
   review modal: the photo with the current outline stroked over it, and the
   vector pane beside it. (Shift/ctrl-click still only multi-selects; a pan
   that ends over a hold does not open it.)
2. Press **Refine with strokes**. The editor replaces the two panes with the
   crop at native resolution, scaled to fit (a 199 px crop is shown at ~3×).
3. **Green = include**, **red = exclude**. Switch with the two buttons or the
   `g` / `r` keys. The brush slider is 4–20 screen pixels.
4. Every stroke ends with a `POST /api/refine`, and the yellow outline
   repaints. The line under the canvas shows the server solve time, the
   round-trip time, and the median over the session. Strokes made while a
   solve is in flight are queued and sent with the next full state.
5. **Undo stroke** pops the last stroke and re-solves; **Clear strokes**
   empties the set and re-solves. Undo is client-side because the endpoint is
   stateless: the whole stroke set is sent each time, so the result is always
   deterministic from the base outline plus the visible strokes.
6. **Accept** writes the polygon, locks the hold, regenerates `wall.svg` and
   hot-swaps that hold's `<g>` in the live wall without a reload. **Cancel**
   goes back to the review view and writes nothing. `Esc` also cancels.

The toolbar also has a **Refine hold** button for the hold currently selected
on the wall, for when the click-to-open gesture is in the way.

## Endpoints

All three use the existing `LOCK` / `_json` helpers. Errors are the same shape
as the rest of the server: HTTP 400 with `{"ok": false, "error": "ValueError: …"}`.

### `GET /api/refine/<id>`

Returns the hold's current canonical polygon and the crop the browser should
send. The crop is the locator centre ± 3× radius, clamped to the wall, with a
36 px minimum side (tiny holds still need room to paint) and a 240 px maximum
side (keeps the solve inside the timing budget). Coordinates are canonical
pixels (`1584 × 2000`, the same space as `holds.json` / `wall.svg`).

```console
$ curl -s http://192.168.0.76:8100/api/refine/26 | python3 -m json.tool | head -12
{
    "ok": true,
    "id": 26,
    "polygon": [
        [1227.3, 168.4],
        [1219.8, 168.1],
        ...
    ],
    "holes": [],
    "d": "M 1260.1 22.4 L ... Z",
    "crop": [1125, 36, 199, 199],
    "viewBox": [1584.0, 2000.0],
    "cx": 1224.8,
    "cy": 135.3,
    "r": 33.2,
    "fill": "#fb6962",
    "locked": false
}
```

### `POST /api/refine`

```json
{
  "id": 26,
  "crop": [1125, 36, 199, 199],
  "pixels": "<base64 of w*h*3 raw RGB bytes>",
  "base": [[1227.3, 168.4], "... the canonical polygon from GET ..."],
  "plus": [[[1204.6, 130.3], [1213.2, 136.9], [1221.5, 135.3]]],
  "minus": [[[1254.7, 127.3], [1259.6, 139.2]]],
  "radius": 1
}
```

`plus` / `minus` accept either one flat polyline (`[[x,y], ...]`, the shape in
the task brief) or a list of polylines (`[[[x,y], ...], ...]`), which is what
the UI sends after it expands the brush width. `base` is optional — if it is
missing the server reads the hold's current `d` — but sending it keeps the
solve independent of any other edit. `radius` is an optional extension (1–12
canonical px); the documented default is the ~1 px seed dilation.

Response:

```json
{
  "ok": true,
  "id": 26,
  "polygon": [[1226.0, 102.0], "... outer loop in canonical coords ..."],
  "holes": [],
  "d": "M 1226.0 102.0 L ... Z",
  "area": 3578.6,
  "elapsed_ms": 48.6,
  "colours": 349,
  "max_cost": 27,
  "crop": [1125, 36, 199, 199]
}
```

`polygon` is the outer loop. `d` is the complete SVG path, including any
enclosed exclusion holes; `holes` is the list of those inner loops. The
required `{ok, id, polygon, area, elapsed_ms}` keys are all present; the rest
are useful extras for the client and for debugging.

The browser sends raw RGB, never a JPEG/PNG — the server's Python has no PIL,
numpy or pip, and a 199×199 crop is 118 KB raw, which is fine on the LAN. The
crop is built with a canvas in the browser:

```js
var off = document.createElement('canvas');
off.width = cw; off.height = ch;
octx.drawImage(photo, x0, y0, cw, ch, 0, 0, cw, ch);
var data = octx.getImageData(0, 0, cw, ch).data;
// drop alpha, then btoa the 3-byte pixels
```

### `POST /api/refine/accept`

```json
{
  "id": 26,
  "polygon": [[1226.0, 102.0], "..."],
  "holes": [],
  "strokes": {
    "plus": [[[1204.6, 130.3], "..."], "..."],
    "minus": [[[1254.7, 127.3], "..."]],
    "radius": 1
  }
}
```

It writes the hold exactly as a redrawn review does: `d` from the same
simplify/smooth path used by `review_hold`, `cx`/`cy`/`r` from the same
`_area_centroid` shoelace maths, `label`, `shape: "drawn"`, `locked: true`, and
a `review` stamp with `verdict: "refined"`. Then it regenerates `wall.svg` via
`write_wall_svg`, and appends a record to `ground_truth_verified.json`:

```json
[{"hold_id": 26,
  "polygon": [[1226.0, 102.0], "..."],
  "plus": [[[1204.6, 130.3], "..."]],
  "minus": [[[1254.7, 127.3], "..."]],
  "ts": 1796221591.545}]
```

`holes` is stored on the record when present. The accept response is
`{ok, id, hold, group, area}`; `group` is the same `<g class="hold">` markup the
rebuild endpoint returns, so the client can swap it into `#wall-svg`.

### End-to-end with curl

The request body is large because it carries raw pixels; build it once from the
GET response:

```console
$ python3 - <<'EOF'
import base64, json, urllib.request
from PIL import Image
ROOT = "/data/home/Homelab/projects/spraywall-dev"
info = json.load(urllib.request.urlopen("http://192.168.0.76:8100/api/refine/26"))
x0, y0, cw, ch = info["crop"]
cx, cy, r = info["cx"], info["cy"], info["r"]
rgb = Image.open(ROOT + "/rectified.jpg").convert("RGB").crop((x0, y0, x0+cw, y0+ch)).tobytes()
plus = [[[cx-0.55*r, cy-0.15*r], [cx-0.35*r, cy+0.05*r], [cx-0.1*r, cy]]]
minus = [[[cx+0.9*r, cy-0.2*r], [cx+1.05*r, cy+0.1*r]]]
json.dump({"id": 26, "crop": info["crop"],
           "pixels": base64.b64encode(rgb).decode(),
           "base": info["polygon"], "plus": plus, "minus": minus,
           "radius": 2}, open("/tmp/refine_req.json", "w"))
EOF
```

Then:

```console
$ curl -s -X POST http://192.168.0.76:8100/api/refine \
    --data-binary @/tmp/refine_req.json -H 'content-type: application/json' \
    -o /tmp/refine_resp.json -w 'HTTP %{http_code} · %{time_total}s\n'
HTTP 200 · 0.050333s

$ python3 -c 'import json;d=json.load(open("/tmp/refine_resp.json"));
print(d["ok"], d["area"], d["elapsed_ms"], len(d["polygon"]))'
True 3578.6 48.6 122
```

For the accept, send the polygon that came back (the test trimmed it here for
space; the real body was 2.4 KB):

```console
$ python3 -c 'import json;d=json.load(open("/tmp/refine_resp.json"));
r=json.load(open("/tmp/refine_req.json"));
json.dump({"id":26,"polygon":d["polygon"],"holes":d["holes"],
           "strokes":{"plus":r["plus"],"minus":r["minus"],"radius":2}},
          open("/tmp/refine_accept.json","w"))'

$ curl -s -X POST http://192.168.0.76:8100/api/refine/accept \
    --data-binary @/tmp/refine_accept.json -H 'content-type: application/json' \
    -w '\nHTTP %{http_code} · %{time_total}s\n'
{"ok": true, "id": 26, "area": 3578.625, "hold": {"locked": true, ...},
 "group": "<g class=\"hold\" data-hold-id=\"26\" ...>"}
HTTP 200 · 0.011726s
```

Verification (the live test was then restored from a byte-identical backup):

```console
$ python3 - <<'EOF'
import json
h = next(x for x in json.load(open("holds.json"))["holds"] if x["id"] == 26)
gt = json.load(open("ground_truth_verified.json"))
print("locked", h["locked"], "shape", h["shape"], "d", h["d"][:24])
print("ground truth", len(gt), sorted(gt[-1]))
EOF
locked True shape drawn d M 1227.1 102.4 L 1229.4 10
ground truth 1 ['hold_id', 'minus', 'plus', 'polygon', 'ts']
```

Error cases use the same shape as the rest of the server:

```console
$ curl -s -X POST http://192.168.0.76:8100/api/refine \
    -H 'content-type: application/json' \
    -d '{"id":26,"crop":[1125,36,199,199],"pixels":"AAAA"}'
{"ok": false, "error": "ValueError: pixel buffer too short for the crop"}

$ curl -s -X POST http://192.168.0.76:8100/api/refine/accept \
    -H 'content-type: application/json' -d '{"id":26,"polygon":[[1,1],[2,2]]}'
{"ok": false, "error": "ValueError: polygon needs at least 3 points"}
```

## The solver (`refine_core.py`)

Pure standard library, no numpy/PIL. It works on the crop, so a 200×200 wall
hold is 40k pixels, not the 3.1 megapixels of the photo.

1. **Mask.** The base polygon is scanline-filled into a crop-local bytearray.
   The green and red polylines are Bresenham-rasterised and widened by one
   pixel (or the supplied `radius`). Morphology uses integers whose *bytes*
   are 0/1, so a 3×3 dilation is `row | (row<<8) | (row>>8)` plus the rows
   above and below — five big-int operations per row instead of a Python loop
   over every pixel.
2. **Colour.** Pixels are quantised to a 4-bit-per-channel palette (about 350
   distinct colours in a typical crop); each palette entry's Lab is computed
   once with `rebuild_core._srgb_to_lab`, so the conversion cost is per colour,
   not per pixel.
3. **Models.** Foreground representatives are the common Lab colours of the
   green strokes plus the eroded base interior; background representatives are
   the red strokes plus a 3–14 px ring outside the base. The edge cost is
   `max(0, d_fg - tol) + max(0, d_fg - d_bg + 4)`: the geodesic term proper,
   with a background veto so a wall tone that happens to sit near a shadowed
   rim colour does not bleed. `tol` is the 60th percentile of the interior's
   distance-to-model plus 1.5, clamped to 5–13 Lab units.
4. **Grow.** Multi-source Dijkstra from the green seeds and the safe interior
   over the 4-neighbour grid, with a Dial bucket queue (integer costs, no heap
   tuples). Red-seeded pixels are walls. The accumulated budget is
   `2.5 × tol + 10`, clamped 22–60. The allowed region is the old outline
   dilated by 3 px, plus a 14 px bubble around each green stroke — so a small
   correction can happen without a stroke, but a large missing chunk needs a
   green stroke where it is missing.
5. **Finish.** Fill holes, subtract the red mask (so an interior exclusion
   becomes a real hole), take the largest 4-connected component, trace its
   boundary with `rebuild_core.trace_loops`, Douglas–Peucker at 1.2 px, one
   Chaikin pass, and map back to canonical coordinates. The outer loop is
   `polygon`; any inner loops are `holes` and are included in `d`.

The self-test is a synthetic 200×200 grey wall with a shaded blue ellipse;
the starting outline is 7% inside the true edge, a green stroke is inside the
hold, and a second run cuts a red notch.

```console
$ /usr/bin/python3 refine_core.py
refine_core self-test
  crop            200x200, 38 colours
  polygon         32 pts, area 5001 (true 5058), centroid 100.1,99.8
  exclude         area 4698, notch excluded
  elapsed         first 49.9 ms, median 49.1 ms, worst 49.5 ms
  ok
```

## Measured timings

All numbers are the server's own `elapsed_ms` (solve only) from the live host,
Python 3.14.4, 16-core nitro5. Round-trip is the browser-side fetch measured
from the same LAN.

| crop | edits | server p50 | server p95 | server max | round-trip p50 | round-trip p95 |
|---|---|---|---|---|---|---|
| 199 × 199 (hold 26) | 16 | **48.6 ms** | **49.2 ms** | 49.2 ms | 50.4 ms | 51.1 ms |
| 240 × 240 (hold 98, largest) | 12 | **74.0 ms** | **75.2 ms** | 75.3 ms | 76.5 ms | 77.8 ms |

The task's budget is a 200×200 crop under 150 ms; the 199×199 median is 48.6 ms
(about a third of the budget) and the 240×240 cap is still 74 ms. The separate
`refine_core.py` self-test on the same interpreter is 49.1 ms median.

One run of the same 199×199 benchmark while the host was busy with another
job measured p50 97.4 ms / p95 103.6 ms / max 115.6 ms. That is still under
150 ms, but it is the number to expect on a loaded machine — the solve is
single-threaded CPU work.

## Known limits

- **240 px crop cap.** Holds with a radius over 40 px get about 2.2× radius of
  padding instead of 3×; that is what keeps the largest crop at 77 ms.
- **Colour, not texture.** Two holds of the same colour touching each other,
  or a hold the same colour as the wall, can only be separated by the strokes.
  The green bubble is the control: paint it where the truth is.
- **An exclusion fully inside the hold is a hole.** `d` and `holes` carry it;
  `polygon` is the outer loop, and `ground_truth_verified.json` stores the
  outer polygon (plus `holes` when the client sends them). A later refine
  starts from the outer loop, so an enclosed hole has to be painted again if
  the next edit touches the shape; without a new stroke, accept carries the
  existing `holes` through unchanged.
- **The brush width is encoded as parallel seed lines** by the browser. The API
  also accepts an optional `radius` (1–12 canonical px), but the documented
  contract is the ~1 px dilation from the brief.
- **Accept keeps the hold's existing colour patches and bolts.** The new
  outline can be larger than the old one; patches are not re-clipped, and the
  fill is not re-estimated. This is deliberate: strokes edit the silhouette,
  not the paint.
- **The server is the only source of truth for a solve, and solves are
  serialised by `LOCK`.** Two people editing different holds at once will see
  each edit queued behind the other. At 50 ms this is not noticeable for one
  user.
- **No browser on the host**, so the UI is verified with two jsdom suites
  (`test/refine.ui.test.js` drives the whole flow with a stubbed server, and
  `scripts/page_check.js` still covers the existing page). The visual result is
  checked by rendering the solver's polygons over real crops to PNG during
  development; there is no automated screenshot test.

## Files

| File | What it is |
|---|---|
| `refine_core.py` | The pure-stdlib solver, crop-box policy and self-test. |
| `serve.py` | Adds `GET /api/refine/<id>`, `POST /api/refine`, `POST /api/refine/accept`. |
| `review.js` | Adds the click-to-open hold view, the stroke editor, undo/clear, accept and the live `<g>` swap. |
| `style.css` | The editor's layout, brushes and timing line. |
| `index.html` | The **Refine hold** toolbar button. |
| `test/refine.ui.test.js` | jsdom test of the whole client flow (stubbed server). |
| `ground_truth_verified.json` | Created on the first accept; append-only array. |

To restart the live server after a code change:

```console
$ cd /data/home/Homelab/projects/spraywall-dev
$ setsid -f python3 serve.py 8100 >> /tmp/spraywall-dev.log 2>&1 < /dev/null
```
