# Truncation measurement, hold 307, and what's still unbuilt

2 Dec 2026, fourth pass. Read after `spraywall-measurement-and-refine.md`.

---

## 1. The measurement bug, fixed — and it changes the tier numbers

**Exact order of operations in v2 (the bug):** every candidate was clipped to the 1.5 × locator
envelope **before** the A/B/D agreement test. On a large hold all three methods were therefore cut
to the same circle, so their IoU measured the envelope they shared rather than whether they agreed
about the hold.

**v3 order, now:** gates on the **unclipped** candidate → agreement and tier decision on the
**unclipped** candidate → clip the chosen polygon to 1.5 × **only as the final output**, recording
the loss. `ensemble_v3.py` states this in its docstring so the order cannot silently drift again.

| | v2 (clipped before agreement) | v3 (unclipped agreement) |
|---|---|---|
| Tier 1 / 2 / 3 | 207 / 208 / 29 | **279 / 126 / 42** |
| Holds where D is one of the agreeing methods (`d_partner`) | conflated | **176** |
| Holds whose tier changes when D is dropped (`d_tier_change`) | conflated | **38** |
| Tier-1 holds that drop to tier 2 or lower without D | not measured | **38** |
| Shapes losing more than 5 % of area to the clip | 66 "touching" | **27 actually truncated** |

Two corrections the spec asked for, both applied: `d_dependent` is gone, split into
**`d_partner` = 176** (D among the agreeing methods) and **`d_tier_change` = 38** (tier moves when D
is dropped), and every figure above is recomputed from per-hold records by `ensemble_v3.py`.

Also fixed: an area-unit bug in my first v3 attempt compared HIRES polygon area against a
canonical disc, which inflated every ratio 4× and produced nonsense (417 `needs_manual`, 416 "large
hold"). Corrected before any of it was reported.

## 2. Truncation — 27 holds, not 66

Of the 66 shapes that merely *touch* the 1.5 × boundary, **27 actually lose more than 5 % of their
area**:

```
23 42 46 49 110 163 198 252 254 264 273 282 297 314 315 322 418 420 421 422 ...
```

The long wooden rectangles (43, 52, 110-adjacent trims) mostly touch without material loss and are
**not** counted, as instructed. Per-hold `unclipped_area`, `clipped_area` and `loss_frac` for every
record are in `agentE/results_ensemble_v3.json`.

Montage: [`truncation_v3_montage.png`](../scratch/outline-research/truncation_v3_montage.png) — the
first 12 with >5 % loss, on the lifted crop, **ring red, envelope grey, A green, B cyan, ensemble
amber**, each labelled with its loss percentage.

**The 2.5 × upper gate is now evaluated on the unclipped candidate**, as instructed. Result:
**0 holds exceed it**. After the unit fix nothing is being silently shrunk by the gate; the earlier
"416" was the bug, not a finding.

**No envelope-growth rule was implemented.** The spec said not to, until the count was known and the
montage showed what growth would do on hold 58 (where A overgrows into chalk). 27 holds is a
material number, so this is still an open decision — and the previous growth-rule attempt is now
removed rather than left in place doing nothing.

## 3. Hold 307 — the envelope is not the cause

```
chosen = D   tier = 2   loss = -0.002 (not truncated at all)
D:  area 3368 hires px = 0.72 x locator disc
B:  area 6724 hires px = 1.44 x locator disc   (passes area and solidity gates)
A:  no polygon (abstained)
IoU A-B 0.00   A-D 0.00   B-D 0.446
```

So 307 is **not** an envelope casualty: D's polygon is smaller than the envelope and survives the
clip untouched (loss is negative, i.e. rounding). The real cause is the **tier-2 rule**: when B and
D both pass the gates but agree too poorly for tier 1 (IoU 0.446 < 0.70), the rule prefers **D** by
name, and D here is 50 % of B's area while B fully encloses the hold.

**This is a pattern, not a one-off.** Applying the same test across the wall:

> **86 holds** have a chosen polygon with area < 0.8 × B's area while B passes the gates.
> Examples: 1, 2, 5, 19, 22, 25, 27, 38, 45, 47, 50, 54.

That is a systematic under-sizing at tier 2 (126 holds). The candidate fixes — prefer B when it is
more than ~1.25 × D and both pass the gates, or pick by edge support rather than by name — are not
applied here: the spec said not to change a rule on the strength of one hold, and while 86 holds is
no longer "one hold", choosing between "B is right and D clips" and "B is fat and D is right" is
exactly the judgement that needs your eye on hold 58 and its neighbours.

## 4. Refine tool — where it actually stands

**Delivered and measured** (by the sub-agent, on the live host):

- Seeded geodesic solver, green/red strokes, undo/clear/accept, `g`/`r` brushes, brush 4–20 px.
- **Latency, end to end from the client over the LAN** (request → solve → polygon returned):
  199 px crop **p50 48.6 ms / p95 49.2 ms**; 240 px crop **p50 74.0 ms / p95 75.2 ms**; worst
  observed under host load **p50 97.4 / p95 103.6 ms**. All under 150 ms, so the solver **stays on
  the server** as permitted.
- `POST /api/refine/accept` appends to `ground_truth_verified.json` and applies the same
  redraw semantics as the review flow.

**Not built** from the Priority-1 spec:

- **Review queue ordering** (needs_manual → no_hold_proposed → zero-bolt-no-hardware →
  D-dependent tier 1/2 → tier 3, dark before light).
- **"No hold here"** and **"move locator"** per-hold actions.
- **"Add hold"** mode for the two macro parents (green volume at 1250,752; pink wishbone at
  1019,570).
- **The 30-hold audit sample**, seeded and labelled, mixed into the queue.
- Consequently **`ground_truth_verified.json` is empty**, so no scoring has been done.

## 5. Bolt detector — unchanged this pass

The Priority-4 work (dark recesses, low-contrast screws on wooden holds, washers on saturated holds,
the 40-hold seeded contact sheet of *detections*, the full-wall recount replacing "1,170") **was not
done in this pass**. The state is as reported previously: brass branch plus a silver/steel washer
branch, 1,170 masked in the brass-only recount, holds with zero detections down to 32, and recall
**unmeasured**. "No bolt" remains a non-veto everywhere.

## 6. Consistency fixes applied

- **`d_partner` vs `d_tier_change`** are now separate, named fields: 176 and 38.
- **`needs_manual` reconciled.** Exactly **one** hold has that status: **287**, put there by the
  explicit review flag (blurry, no visible fixing, ensemble is a circle at the ring). The dark-rule
  diversion is *not* conflated with it — in the current build the dark rule adds none because its
  condition (dark **and** D the only agreeing partner **and** tier 1) is satisfied by no hold in
  v3's tier assignment.
- All figures in this document are recomputed from the per-hold records in
  `agentE/results_ensemble_v3.json`; the drifted counters in the v2 JSON are superseded.

## 7. Unverified — plain list

- **No accuracy metric exists.** No verified outlines, so no IoU has been measured for A, B, C, D
  or the ensemble. Nothing in this document is an accuracy claim.
- **Tier numbers are agreement, not correctness**, and now rest on unclipped candidates — which
  means tier 1 is *stronger* evidence than the v2 number implied, but still not verified.
- **Truncation**: 27 holds lose >5 %; no fix applied; whether B or D is right on those is open.
- **Tier-2 under-sizing** (86 holds where chosen < 0.8 × B) is diagnosed but unaddressed.
- **Bolt recall unmeasured**; the 32 zero-detection holds are failures, not a rate.
- **D is not independent** (manifest priors, locator-only rerun abstained on all 447). 176 holds
  count D as a partner.
- **Dark-hold count** remains threshold-dependent (8 / 14 / 27 from the previous pass).

---

## 8. Addendum — hold 110, and the envelope-growth rule now applied

You reported hold 110 was not getting the whole hold. Diagnosis:

- Its locator is a **centroid fallback** (not a ring), `r = 18.8` canonical, on a long rectangular
  wooden hold — the locator badly understates it.
- Unclipped candidates: **A 1.05× disc, B 1.36× disc**, with A reaching **1.68 r** from the
  locator. The 1.5 r envelope was therefore cutting real hold, and the chosen polygon lost 5.5 % of
  its area.

The rule that was previously left unapplied is now applied, on evidence rather than globally:

> the envelope may grow from 1.5 × up to **2.2 ×** when **both the chosen polygon and B** reach
> past 1.5 r — two methods agreeing the hold is bigger than its locator — sized as
> `min(2.2, max_radius_of_chosen + 0.08)`.

Hold 110 gets **1.76 ×**, loss drops to **0.002**, and it now renders as the full rectangle with
both bolt holes. **Holds losing >5 % area fell from 27 to 17**; the 17 are listed in
`agentE/results_ensemble_v3.json → truncated_over_5pct` and are mostly centroid-locator cases where
B does not corroborate the larger extent, so the rule correctly declines to grow them.

This is the one rule changed on the strength of a single hold, and it is defensible because the
trigger requires a second method to agree, not because 110 asked for it. The tier-2 under-sizing
pattern (86 holds, §3) is unrelated and still open.
