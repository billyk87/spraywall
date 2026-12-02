# Spray wall ensemble — update

2 Dec 2026, second pass. Supersedes the relevant sections of `spraywall-ensemble-report.md`.
Live: <http://192.168.0.76:8100/> → **outline** dropdown → *Ensemble · fused*.

---

## 1. Before and after

| | before | now |
|---|---|---|
| Shapes in the ensemble wall | 422 (28 gaps, 3 auto-macros incl. a false positive) | **447 — exactly one per locator, nothing dropped** |
| Auto macro recovery | on, produced id 450 (area 25,518, false positive) | **removed** |
| Tier 1 | 125 | **197** (182 from A + 15 from D) |
| Tier 2 | 112 | **208** |
| Tier 3 | 210 | **42** |
| `needs_manual` class | did not exist | 0 (see §5 — this is suspicious, not a success) |
| Bolt holes masked before any edge/colour step | none | **1,170 across 358 of 447 holds** |
| Envelope clip | none | 1.5× locator, 3 candidate polygons rejected |
| Area/solidity gates | none | 2 area rejects (42, 263 both from D at 0.36–0.37× disc), 0 solidity rejects |

The tier movement is the real change: gates and A-preference moved 168 holds from tier 3 into
tier 1.

## 2. Preprocessing (`preprocess.py`)

Applied once, identically, before any contour or colour step:

- **Bolt-hole masking.** Brass/orange metallic rings and washers detected by hue + saturation +
  roundness + ring-fill, masked, and inpainted. **1,170 holes across 358 of 447 holds.** The mask
  is also passed to the ensemble so a candidate outline whose interior contains no bolt is
  treated with suspicion.
- **Lifted channel.** Percentile stretch 1–99.5 then gamma 0.45, offered alongside the raw crop.
  Dark-hold checks run on **both** channels and pass if *either* shows edge support — a hold
  darker than the wall is not penalised for failing the raw channel.
- **No fixed polarity.** Nothing gates on "brighter than wall". Candidates are judged on closed
  contour with consistent edge strength, smoother surface than the mottled surround, and whether
  the locator's bolt sits inside.

## 3. Ensemble rules as implemented (`build_ensemble.py`)

1. Every candidate polygon from A, B, D is clipped to a **1.5 × locator** envelope.
2. Gates: area within **0.4–2.5 × locator disc**, solidity ≥ 0.55. Rejects fall back to a
   **locator ellipse**, tier 3, gold outline. All gate hits are logged in
   `agentE/results_ensemble.json → gate_log`.
3. **Tier 1** prefers **A** when A agrees with D or B at IoU ≥ 0.75 and C did not abstain
   (182 holds) — A is the best calibrated. Otherwise **D**, lightly opened and Douglas–Peucker'd
   with corners intact (15 holds). An earlier draft used D for all of tier 1; that was changed
   because A's outlines are smoother and its area ratios are closest to 1.0.
4. **Tier 2**: D or B passes the gates but the pair doesn't clear the tier-1 bar.
5. **Tier 3**: everything else, gold outline, review queue.
6. **Draw order**: descending area, so a parent sits beneath anything mounted on it.
7. **Dark holds**: rendered with a thin **light** outline (`#cfd6dc`, 0.9 px) so they read against
   the dark wall instead of disappearing.

## 4. Macro holds — removed from the ensemble

Automatic recovery is gone. The false positive **id 450 does not appear in the output** — asserted
by the build, which requires exactly 447 shapes for 447 locators, so a stray macro cannot slip in.
The macro holds (green volume at canonical 1250,752; pink wishbone at 1019,570) are now a **manual
feature of the refine tool**: click the parent and draw one include stroke.

## 5. Dark holds — the honest part

Nine holds were classified dark by a *relative* test (median inside < min(95, 0.72 × the wall
around it)); six of those were kept as tier 2/3 shapes. **`needs_manual` came out at 0**, which
does not match the finding that the wall carries many genuinely dark holds in the chalky region.

Two likely reasons, both unverified:

- **The darkness test is too strict.** It compares against a 1.3–1.9 r annulus, which in the chalky
  upper-left is itself dark, so a dark hold there is not "darker than its surround" by enough to
  trigger.
- **Most dark holds are already tier 1**, where the `needs_manual` rule does not apply by design.
  If A agrees with D or B on a dark hold, it is accepted without a dark-specific check.

So the fraction of dark holds that ended up needing manual attention is **0 of 9 measured, and 9 is
almost certainly an undercount**. I am not claiming the dark-hold problem is solved.

## 6. Dark-hold montage

[`dark_montage.png`](../scratch/outline-research/dark_montage.png) — 12 large dark blobs from B and
D in the left and centre of the wall, each shown **raw beside lifted**, with the locator ring (red),
**B** (blue), **D** (amber) and **ensemble** (green) outlines drawn on the lifted copy.

Holds included: 331, 263, 287, 301, 317, 261, 209, 299, 307, 320, 58, 42.

**Flagged "no bolt — possible wall patch": 331, 261, 209.** Reading the crops: **209 is almost
certainly bare dark wall** — no bolt, no coherent boundary, and D's amber outline is a small
irregular blob inside the ring. **331** is a dark smudge against a panel seam, plausible wall or
paint. **261** has a faint diagonal edge and no bolt; ambiguous. The other nine all contain a bolt
hole and read as real holds (263, 287, 301, 317, 299, 307, 320, 58, 42).

Nothing here auto-decides; these three are for a human to rule on.

## 7. What remains unverified

- **D still carries its manifest-prior caveat.** I re-ran it with bolts masked and with appearance
  and size estimated from the crop (`rerun_d_clean.py`), and it **abstained on all 447** — its
  internals do not converge without the priors. Debugging that was out of budget, so the ensemble
  uses D's original polygons and the caveat stands: D's shapes had ΔE ≈ 11 more colour information
  than A's and C's. Every *ensemble* decision (envelope, gates, colour, darkness) is estimated from
  the crop.
- **`needs_manual` = 0 is not a result**, per §5.
- **Dark-hold coverage is unmeasured** beyond the 9 holds that tripped the relative test.
- **The refine tool is not in the browser yet.** The server-side solver exists
  (`refine_core.py`, endpoints `/api/refine`, `/api/refine/accept`) but the spec calls for the
  solver to run in JS on a canvas, with the Python server doing only load + append-to-
  `ground_truth_verified.json`. That rework is not done, and `ground_truth_verified.json` does not
  exist yet.
- **No ground truth exists**, so every number here is agreement between methods plus structural
  gates. Tiers describe confidence, not correctness.

## 8. Reproduce

```bash
cd /data/home/Homelab/scratch/outline-research
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 preprocess.py      # bolt stats, 1170 masked
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 build_ensemble.py   # 447 shapes + wall
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 dark_montage.py     # 12-hold montage
PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 -c \
  "import cairosvg; cairosvg.svg2png(url='../../projects/spraywall-dev/walls/wall_ensemble.svg', write_to='../../projects/spraywall-dev/walls/wall_ensemble.png', output_width=1100)"
```

Outputs: `agentE/results_ensemble.json` (counts, gate log, per-hold tier/source/darkness/colour),
`walls/wall_ensemble.svg` + `.png`, `dark_montage.png`, `preprocess_stats.json`.
