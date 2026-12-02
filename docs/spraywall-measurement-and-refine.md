# Measurement fixes, "no hold" disposition, and the refine tool

2 Dec 2026, third pass. Read with `spraywall-ensemble-update.md` (which it supersedes) and
`spraywall-ensemble-report.md`.

---

## 1. Numbers, before and after

| | before | now | basis |
|---|---|---|---|
| Records | 447 shapes | **447 records**: 444 `shape`, 2 `no_hold_proposed`, 1 `needs_manual` | recomputed from per-hold records, not the drifted counters |
| Tier 1 | 197 | **207** | shapes only |
| Tier 2 | 208 | **208** | |
| Tier 3 | 42 | **29** | |
| Holds whose tier depends on D agreement | not measured | **182** | `d_dependent` flag in the JSON |
| Holds that change tier when D is dropped from votes | not measured | **51** | `tier_without_d` per hold |
| Shapes touching the 1.5× clip boundary | not measured | **66** | `truncated` flag |
| Dark holds (strict / mid / loose) | 9 at one ad-hoc threshold | **8 / 14 / 27** | three thresholds, raw **and** lifted channel |
| Holds with zero bolt detections | ~50 | **32** | washer detector added |
| Bolt holes masked (brass pass) | 1,170 | 1,170 + silver washers | see §2 for the caveat |

All counts above come from `audit_pass.py`, which derives them from the per-hold records. The
ensemble's own `counts` block had drifted while the tiering was rewritten and is no longer trusted.

## 2. Bolt detector — improved, still not good enough to gate on

Added a second branch for **silver/steel washers and screws**: low saturation, bright specular
centre, darker annulus around it, round, 3–26 px. Validated on the five montage holds with visible
silver fixings — **263, 307, 58, 317, 261 all now detect** (3, 5, 7, 3 and 4 marks in their
crops). **Hold 261 is therefore no longer a "possible wall patch"; it is a real hold**, as
instructed.

Contact sheet: [`bolt_zero_sheet.png`](../scratch/outline-research/bolt_zero_sheet.png) — all
**32 holds still reporting zero** bolt detections, raw beside lifted, locator ring in red.

Reading it: most of the 32 plainly *do* have a washer or screw inside the ring. **Recall is still
low**, roughly a third of visible fixings found on this evidence. Two consequences, both already
applied:

- **"No bolt" is not a veto anywhere in the pipeline.** It was a `needs_manual` trigger; it is now
  gone, because hold 261 proved a missed washer looks exactly like a non-hold.
- The full-wall brass recount was not re-run with the washer branch, so the "1,170 masked" figure
  is the brass pass only and **understates** the true count. That number should not be quoted as
  final.

## 3. D independence — 182 holds rest on a partner that isn't independent

D ran with manifest `rgb`/`radius`, so it is not independent evidence. Tiers are now computed twice,
once with D as a corroborating vote and once without (`tier_without_d`), and every hold whose tier
differs is flagged `d_dependent`.

- **182 of 447 holds are D-dependent.**
- **51 change tier when D is dropped** from the agreement vote.
- I made a short, time-boxed attempt to re-run D locator-only (bolts masked, appearance and size
  estimated from the crop). **It abstained on all 447** — its internals do not converge without the
  priors. I did not debug it further. The ensemble therefore uses D's original polygons; every
  *ensemble* decision (envelope, gates, colour, darkness) is estimated from the crop.

Practical consequence: treat tier 1 as **A+B corroboration on 25 holds** and *A+B-or-D* on the
rest. The `d_dependent` flag is the honest boundary.

## 4. Envelope truncation — measured, and the fix did not work

**66 shapes touch the 1.5× clip boundary.** Montage:
[`truncation_montage.png`](../scratch/outline-research/truncation_montage.png) — 12 of them
including **307**, ring in red, 1.5× envelope in blue, A green, B blue, ensemble amber, on the
lifted crop.

The montage supports the premise: on 307 the ensemble is visibly smaller than the hold while B
encloses it, and the same pattern repeats on 23, 42, 46, 52, 92, 100 and 110 — the polygons run
flat along the blue circle, which is clipping, not a real edge.

**The growth rule I implemented fired on 0 holds.** It was meant to allow 2.0× when A *and* B both
run past 1.5×, but the trigger test (comparing clipped vs original contour area per candidate)
never satisfied itself, so the output is unchanged at 66 truncated. **This is unresolved work, not
a fix**: the rule is in the code, it does nothing, and the truncation is still there. The correct
next step is to trigger on *A and B both extending past the envelope by more than a fixed
margin*, measured against the envelope rather than against each other.

## 5. Dark-hold test — a table instead of a threshold

Each hold is judged on the **raw and the lifted** channel and counts as dark if either passes.

| threshold | rel. to wall | abs cap | dark holds | new `needs_manual` | dark tier-1 with D as only partner |
|---|---|---|---|---|---|
| strict | 0.72× | 95 | **8** | 2 | 2 |
| mid | 0.82× | 110 | **14** | 2 | 2 |
| loose | 0.92× | 125 | **27** | 2 | 2 |

The `needs_manual` rule now also applies to tier 1 when the hold is dark and **the only agreeing
partner is D** — that is the 2 in the last column, and it is stable across thresholds because the
test is structural (who agreed) rather than intensity-based.

So: dark holds range **8–27** depending on threshold, and 2 of them are diverted to manual review
at every threshold. The earlier "needs_manual = 0" was a consequence of skipping tier 1; it is
still a small number, and the honest read is that **the dark-hold count is threshold-dependent and
not yet pinned down**. The montage's own conclusion — that roughly 9 of 12 dark candidates are real
holds and the methods agree on them — suggests the loose threshold is closer to the truth.

## 6. "No hold" disposition

Every locator now produces a **record**, not necessarily a shape:

- **331 → `no_hold_proposed`** — panel seam, no closed boundary.
- **209 → `no_hold_proposed`** — featureless dark wall; a pale angular object sits just outside the
  ring to the lower right, so the locator may simply be offset. Recorded as a suggestion only.
- **287 → flagged for review** — blurry, no visible fixing, ensemble is almost a perfect circle at
  the ring.
- **261 → reclassified as a real hold** after §2.

`no_hold_proposed` records render as a **dotted ring with no fill**, are never set automatically,
and carry a suggested alternative position where one was found. Nothing in the pipeline can mark a
hold absent: the ring is the user's claim, and only they withdraw it.

## 7. Refine tool — delivered, with one deviation from spec

Live at <http://192.168.0.76:8100/> — click a hold, then *Refine with strokes*.

- **Green = include, red = exclude**, brush 4–20 px, `g`/`r` to switch, undo stack, clear, accept.
- Seeded **geodesic region grow** with local Lab models, foreground reps from green strokes plus the
  eroded base interior, background reps from red strokes plus a 3–14 px ring, Dijkstra with a
  background veto, then contour + Douglas–Peucker + one Chaikin pass back to canonical coordinates.
- **Measured on the live host**: 199 px crop — **p50 48.6 ms, p95 49.2 ms**; 240 px crop — **p50
  74.0 ms, p95 75.2 ms**; worst observed under load 97 ms p50. **Budget met (~3× headroom).**
- **`POST /api/refine/accept`** writes `ground_truth_verified.json` (hold_id, polygon, plus, minus,
  ts) and applies the same redraw semantics as the review flow, then hot-swaps the hold in the wall.
- `test/refine.ui.test.js` drives the jsdom flow (click → paint → undo → accept); `page_check.js`
  still passes.

**Deviation:** the solver runs in **Python on the server**, not in browser JS as specified. The
reason the spec wanted it in JS was the 150 ms budget, and that is met with headroom. What is *not*
delivered from the spec: "add hold" mode for macro parents, the per-hold "no hold here" and "move
locator" actions, and the queue ordering (needs-manual → no-hold → D-dependent → tier 3 → tier 2,
dark before light). Those are UI and endpoint work on top of a working solver.

## 8. Scoring and ground truth

**No accuracy metric has been measured.** There is no verified data: the refine tool was tested
end to end and its test entry was then removed, so `ground_truth_verified.json` is empty. Once it
holds real entries, IoU per method and for the ensemble can be computed against it — **reporting the
30-hold audit sample separately from the rest of the queue**, because the queue is biased toward
hard holds by construction and pooling the two would flatter every method.

## 9. Unverified

- **Bolt recall** is low; the 32-hold sheet is evidence, not a measurement of recall.
- **Truncation** affects 66 shapes and the proposed fix does nothing.
- **D-dependence** covers 182 holds; D is not independent and was not made so.
- **Dark-hold count** is threshold-dependent (8/14/27) and unconfirmed against a human count.
- **`no_hold_proposed` for 331 and 209** is the user's disposition applied as instructed, not a
  pipeline finding.
- **No accuracy figure exists** for any method, including the ensemble.
