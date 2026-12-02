# eval/ — independent outline measurement + visual audit

This directory grades hold-outline sets. It is deliberately independent of the lasso solver:
it imports nothing from `core/`, `guides/` or `out/`, and measures every set against the photo
with one fixed code path and one fixed set of thresholds. A solver author cannot grade themselves
with it.

> **Reference image correction (2026-12-02).** `scratch/spraywall-v3/rectified_hi.png` and
> `projects/spraywall-dev/rectified.jpg` are **not the photograph**: a later colour pass
> overwrote hold interiors with flat colour patches. Every report measured on them is invalid and
> is marked SUPERSEDED. The reference of record is now
> `scratch/lasso-v4/out/clean/clean_hi.png` (3168×4000, rebuilt from
> `scratch/spraywall-research/img/wall.jpg` with the stored homography, no recolour, sha256
> `73296d56…`). `measure.py` uses it by default and warns loudly if handed the colour-passed file.
> Old calibration is kept as `calibration_colourpass.json` for the record.

## Point it at any polygon set

```bash
cd /data/home/Homelab
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
  scratch/lasso-v4/eval/measure.py \
    --polys <file> --photo scratch/lasso-v4/out/clean/clean_hi.png \
    --out scratch/lasso-v4/eval/report_<name>
```

`<file>` may be:

| input | example |
|---|---|
| the current build (`d` SVG path) | `projects/spraywall-dev/holds.json` |
| agent output (`results[].predicted_polygon`) | `scratch/outline-research/agentD/results_full.json` |
| generic list | `[{"hold_id": 1, "polygon": [[x,y], ...]}, ...]` |
| dict with `holds` + `polygon` | `/tmp/magnet/clean_lasso_all.json`, `out/lasso_polygons.json` |
| id → polygon map | `{"1": [[x,y], ...], ...}` |
| pinned snapshot of a previous run | `report_current/polys_snapshot.json` |

Coordinates are canonical 1584×2000. Empty/abstained holds and missing ids are reported as
coverage gaps, never invented. `--current none` drops the third sheet panel; `--no-sheets` skips
the images; `--note "…"` puts a banner at the top of REPORT.md.

Everything is written under `--out`:

* `REPORT.md` — headline numbers, distributions, failure counts, failure-score definition,
  worst-40 table, threshold argument and clean-image caveats, limitations, reproduce commands.
* `metrics.json` / `metrics.csv` — every per-hold metric.
* `polys_snapshot.json` — the exact polygons measured (so a report reproduces after the source moves).
* `sheet_worst.png` — worst N by failure score: photo | this set (red) | current build (green).
  Cropped at 2.5× locator radius, 3 display px per canonical px clamped to 130–300 px tiles.
* `sheet_random.png` — stratified random 30 (size tercile × locator source), same three panels.
* `overview.png` — whole wall, this set red, current green.

## Metrics (canonical px)

| metric | good | meaning |
|---|---|---|
| `edge_support` | → 1 | fraction of boundary samples (one per 2 canonical px) with a strong multi-scale Lab gradient within ±1.5 px |
| `grad_peak_mean_norm` | ↑ | mean boundary gradient / 90th-percentile gradient in the hold's ROI |
| `offset_median` | → 0 | median signed normal distance to the nearest strong edge, + = outline outside the edge |
| `offset_iqr` | ↓ | p75−p25 spread of the signed offset: one edge or several |
| `offset_valid_frac` | → 1 | fraction of samples with a strong edge inside the ±3 px offset window |
| `contrast_dE_median` | ↑ | CIELAB ΔE76 between 2 px inside and 2 px outside the boundary |
| `roughness_ratio` | — | outside/inside local L std. The expected >1 direction is contradicted: the clean wall is smoother (ratio ~0.34). Reported, not gated |
| `area_ratio_locator` | ~1 | outline area / (π r_locator²) |
| `area_ratio_guide` | ~1 | outline area / ring-guide area (`guides.json`) |
| `centroid_offset_over_r` | ↓ | outline centroid offset from the locator centre / locator radius |
| `edge_peak_ratio_median` | → 1 | strongest gradient within ±1.5 px / strongest within ±3 px; diagnostic |

A failure score (0–100, weighted ramps + hard penalties for invalid geometry) ranks severity;
weights and the argument are in each REPORT.md and in `COMPONENT_WEIGHTS` in `measure.py`.

## Thresholds (unchanged across the image correction) and what the clean image says

| test | rule | status on clean reference |
|---|---|---|
| edge support | ≥ 0.75 | still valid but **coarse**: a 2 px displacement leaves 0.90, 3 px leaves 0.69, so it catches ~2.5–3 px errors only |
| offset bias | abs(median) ≤ 1.2 px | valid: a known displacement is recovered to 0.62 px spread (p10–p90) at zero; 1 px recovers as 0.96 |
| offset spread | IQR ≤ 1.5 px | **FLAGGED**: clean reference IQR is p50 1.29 / p90 2.00 px (was 0.50 on the colour-passed image). Suggested clean value 2.0 px; every report shows the sensitivity table and flags this |
| contrast | ≥ 3.0 dE | valid (guard only; clean median 34 dE, none fail) |
| area | ratio in [0.35, 2.5] | valid (gross errors only) |
| centroid | ≤ 0.35 r | weak prior, unchanged |

`calibrate.py` regenerates `calibration.json` on the clean image, including the bare-wall gradient
noise floor (p95 median 2.53 dE/px — the 5.0 dE/px edge floor is still ~2× that), the displacement
transfer function and the roughness check. `calibration_colourpass.json` is the old calibration,
kept only to show what changed.

## Cross-set comparison

```bash
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
  scratch/lasso-v4/eval/compare.py --photo scratch/lasso-v4/out/clean/clean_hi.png \
  --out scratch/lasso-v4/eval/compare_clean
```

Writes `compare.json` + `COMPARE.md`: coverage, per-set numbers, and a **paired** comparison
against the pinned current build (mean/median score delta, better/worse counts, exact sign test).

## Current results on the clean reference

Baseline build (the pinned 444-polygon snapshot `d463f4fc279f715e`; three locator ids 445–447 have
no polygon in that state — see `report_current_clean/REPORT.md`):

| metric | mean | p50 | p95 |
|---|---|---|---|
| `edge_support` | 0.858 | 0.904 | 1.000 |
| `offset_median` | +0.06 | +0.13 | +1.50 |
| `offset_iqr` | 2.14 | 2.09 | 3.67 |
| `contrast_dE_median` | 34.4 | 33.9 | 56.6 |
| `area_ratio_guide` | 0.78 | 0.80 | 1.10 |
| `area_ratio_locator` | 1.19 | 1.00 | 1.66 |
| `centroid_offset_over_r` | 0.141 | 0.075 | 0.488 |
| `fail_score` | 14.7 | 12.1 | 45.7 |

Clean-image cross-set (all re-measured with the same code; `compare_clean/COMPARE.md`):

| set | holds | support p50 | abs(offset) p50 | IQR p50 | score p50 |
|---|---|---|---|---|---|
| current (pinned) | 444 | 0.904 | 0.63 | 2.09 | 12.1 |
| ring lasso | 447 | 0.815 | 0.83 | 2.24 | 16.2 |
| agent A | 339 | 0.987 | 0.20 | 1.38 | 1.6 |
| agent B | 447 | 0.759 | 1.17 | 2.28 | 19.7 |
| agent C | 216 | 0.890 | 1.21 | 1.75 | 16.9 |
| agent D | 447 | 0.943 | 0.25 | 1.33 | 2.6 |

The ring lasso is **not** better than the current build overall on the clean image: paired
better/worse 164/278. It does win where its own `conf_edge` is high: on the 86 holds with
`conf_edge ≥ 0.7` it is better on 52 and worse on 33; on the 213 holds with `conf_edge < 0.5` it is
better on 42 and worse on 171. Agent D is the strongest full-coverage set; agent A is strongest but
abstains on 108 holds.

## Final selection (`out/fused_polygons.json`, 447 holds)

Measured as `report_fused_clean/` (clean reference, pinned current build as the comparison).
Composition from the file's own `source` field: A 155, livewire/magnet 122, D 120, existing
build 49, guide 1. Polygon signature `8e1460042df2ebfb` (identical geometry to the earlier
`/tmp/magnet/fused_list.json`).

| metric | mean | p50 | p95 |
|---|---|---|---|
| `edge_support` | 0.917 | 0.965 | 1.000 |
| `offset_median` | −0.12 | −0.12 | +0.72 |
| `offset_iqr` | 1.36 | 1.28 | 2.24 |
| `contrast_dE_median` | 41.7 | 41.6 | 62.9 |
| `area_ratio_locator` | 1.62 | 1.04 | 1.90 |
| `area_ratio_guide` | 0.80 | 0.83 | 1.01 |
| `centroid_offset_over_r` | 0.263 | 0.148 | 0.630 |
| `fail_score` | 4.79 | 1.25 | 22.4 |

168/447 fail at least one test, 165 score exactly 0. Paired against the pinned current build on
444 common holds: better 370, worse 24, tied 50 (score Δ p50 −8.6). The `OFFSET_IQR_TOL` flag
still applies — quote the relative comparison, not the absolute score.

Negative control `report_fused_on_colourpass/` measures the same polygons on the colour-passed
image (marked INVALID REFERENCE): support p50 0.965 → 0.905, support failures 29 → 99, ΔE 41.6 →
32.2, score mean 4.79 → 7.0, and 343/447 holds lose support. IQR *improves* there (1.28 → 0.78)
because the recolour gives crisper edges — the effect that made 1.5 px look defensible and why
that threshold is flagged.

## Reproduce everything

```bash
cd /data/home/Homelab
export PYTHONPATH=/tmp/ocvtest; PY_=/workspace/.venv/bin/python3; E=scratch/lasso-v4/eval
CLEAN=scratch/lasso-v4/out/clean/clean_hi.png

# threshold calibration on the clean reference (agent A as the geometric reference)
$PY_ $E/calibrate.py --photo $CLEAN --trusted scratch/outline-research/agentA/results_full.json \
    --out $E/calibration.json

# the two headline reports
$PY_ $E/measure.py --photo $CLEAN --polys $E/report_current/polys_snapshot.json \
    --out $E/report_current_clean --name current_clean
$PY_ $E/measure.py --photo $CLEAN --polys /tmp/magnet/clean_lasso_all.json \
    --out $E/report_lasso_clean --name lasso_clean

# peers re-measured on the same reference
for a in A B C D; do
  $PY_ $E/measure.py --photo $CLEAN \
      --polys scratch/outline-research/agent$a/results_full.json \
      --out $E/report_agent${a}_clean --name agent${a}_clean
done

$PY_ $E/compare.py --photo $CLEAN --out $E/compare_clean
```

Runs are deterministic: metrics.json/metrics.csv are byte-identical between runs except
`generated` and `elapsed_s`.

## API (imported by `core/fuse.py`)

No breaking change. `fuse.py` uses `M.DEFAULT_PATHS`, `M.Photo(path)`, `M.load_locators(path)`,
`M.measure_hold(photo, hid, poly, loc)` and `M.failure_score(m) -> (score, components, reasons)`;
all unchanged. What did change: `DEFAULT_PATHS["photo"]` now points at the clean reference
(it used to point at the colour-passed image — `fuse.py` therefore automatically scores against
the correct image after this fix). Optional new flags: `--photo`, `--note`, `--calibration`,
`--no-snapshot`.

## What this harness cannot measure

No ground truth exists: every number is agreement-with-the-photo. Partially occluded or shadowed
holds score like failures. Holds with locator r < 8 px (21) have edge metrics comparable to their
own size and are reported separately. `roughness_ratio` is reported but not gated because the
brief's smooth-holds/rough-wall prior is contradicted by the photo. The ring guides are rough
guidance, so `area_ratio_guide` only catches gross size errors.
