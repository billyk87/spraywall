# Spray Wall Outliner

A climbing wall turned into flat vector art. Every hold on a spray wall photo is detected,
outlined, coloured and rendered as a clickable shape on a pan/zoom wall that sits beside the
reference photograph.

![The rendered wall](app/walls/wall_lasso.png)

The interesting part is not the drawing — it is **how the outlines are found**. Holds are
routed on a wall by hand-drawn yellow rings in a photo annotation. Those rings are rough: they
circle the hold but do not follow its edge. The pipeline uses them as **guidance only**, in the
same way a magnetic lasso is guided by a few clicks, and finds the real silhouette from the
photograph.

## What is in here

| Path | What it is |
|---|---|
| `app/` | The site: pan/zoom panes, hold selection, reference switch, review/refine UI, the cartoon builder (`rebuild_core.py`, `build_v4.py`) and the generated wall (`holds_lasso.json`, `walls/wall_lasso.svg`). |
| `pipeline/` | The offline extraction: clean reference, ring recovery, magnetic-lasso solver, per-hold selection, shape polish, bolt detection, audit harness. |
| `docs/` | The design notes, including the reference-image bug and every measured result. |

## The two hard parts

**1. The reference image was not the photograph.** Early on, the reference the pipeline read had
been flattened by a "colour pass": hold interiors were replaced by flat cartoon patches. Every
edge detector was therefore fitting fake internal edges. The fix was to rebuild a clean reference
from the original photo and the stored homography (`pipeline/core/clean_source.py`) and re-run
everything on it. The old and new references are both in `app/` (`rectified.jpg`,
`rectified_clean.jpg`).

**2. The rings are locators, not shapes.** The hand-drawn rings enclose roughly 25% more area than
the holds. Treating a ring as the shape makes every hold fat, so instead:

1. recover each ring as a 192-point centreline (`pipeline/guides/`, 438 of 447 from actual strokes);
2. sample anchor points along it, snap each to the strongest local edge, and run **livewire**
   (Dijkstra over a multi-scale Lab gradient) between them (`pipeline/core/magnet.py`);
3. choose per hold between the livewire solve and earlier edge-following methods using an
   **independent audit** on the clean photo (`pipeline/eval/measure.py`);
4. polish each boundary sample onto its local edge, gated by the same audit
   (`pipeline/core/refine_shapes.py`, `refine_gate.py`).
5. re-segment every hold with **SAM 2**, prompted by that outline (box + interior point,
   neighbours as negative points), and pick per hold by eye against the photo
   (`pipeline/core/sam_outline.py`, `sam_assemble.py`; see `docs/spraywall-sam2.md`).

## Results

**Current build (SAM 2, 2 Dec):** every hold re-segmented with SAM 2.1, prompted by the lasso
outline, and every changed hold reviewed by eye against the photo
([`docs/spraywall-sam2.md`](docs/spraywall-sam2.md)). On the same clean photo and the same audit:
edge support mean 0.929 → 0.953 (p50 0.972 → 1.000), boundary spread mean 1.00 → 0.75 px, signed
offset p50 −0.12 → 0.00 px, zero self-intersections. Hold 117 had been outlined on bare wall and
is now the S-shaped hold it belongs to; two holds nobody had outlined were found and added (448,
449), so the wall has 446 holds. Sprite colours now come straight from the photo (colour error
ΔE mean 9.2 → 7.1); the muted palette is still selectable.

**Previous build (Lasso v4):** on 444 holds, measured against the clean photo: edge support p50 0.972, boundary spread mean
0.99 px, failure score mean 2.2 (the previous build scored 4.7 mean on the same reference), zero
invalid polygons. Colours are sampled from the photograph and their saturation is histogram-matched
to the earlier build's palette, so the wall keeps the old shading without the vivid cast. Bolt
holes are detected separately (282 bolts on 276 holds); holds with no visible fixing get none.

## Running it

The app is plain static files plus a small Python server (standard library only):

```bash
cd app
python3 -m http.server 8100          # or: python3 serve.py 8100
# open http://localhost:8100/
```

Tests (Node, jsdom for the page check):

```bash
cd app
npm install
node --test test/viewmath.test.js
node scripts/page_check.js
```

The pipeline needs Python 3 with numpy and OpenCV (a venv is fine):

```bash
cd pipeline
python3 core/clean_source.py                 # rebuild the clean reference
python3 guides/01_build_closeness.py         # ring recovery, four scripts
# ... guide pipeline continues in 02_, 03_, 04_, 05_
python3 core/magnet.py --all --out out/magnet_polygons.json
python3 core/fuse.py --photo out/clean/clean_hi.png \
    --cand magnet=out/magnet_polygons.json --cand current=../app/holds.json \
    --out out/fused_polygons.json
python3 core/refine_shapes.py --all
python3 core/refine_gate.py
python3 eval/measure.py --polys out/refined2_polygons.json \
    --photo out/clean/clean_hi.png --out eval/report_refined_clean
```

`pipeline/out/` carries the key intermediate results (ring guides, candidate polygons, selected
and polished polygons, bolt map) so the decisions can be inspected without re-running everything.

## Data and limits

- The source is a single spray-wall photograph (`pipeline/data/wall.jpg`). The hand-drawn
  annotation (92 MB) is not included; the recovered ring centrelines are (`pipeline/out/guides.json`).
- No ground truth exists for shape accuracy: every number is agreement with the photo's edges,
  measured by an independent harness, not against a human. The audit reports say so explicitly.
- Hard cases remain: very dark holds, macro holds split into fragments, and fixings hidden by
  shadow or wear.
- `app/ground_truth_verified.json` holds polygons traced by hand in the app's review flow.

Design notes and the full measurement history are in [`docs/spraywall-lasso-v4.md`](docs/spraywall-lasso-v4.md)
and the other `docs/spraywall-*.md` files.
