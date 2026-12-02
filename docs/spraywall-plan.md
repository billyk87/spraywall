# Spray wall in Summit Map — research and implementation plan

Status: proposal, nothing built. 1 Dec 2026.

Research backed by three studies in `scratch/spraywall-research/`:
[market brief](scratch/spraywall-research/apps.md) ·
[detection + serving](scratch/spraywall-research/detection.md) ·
[detection spike on the real photo](scratch/spraywall-research/spike.md).

---

## 1. What the market does

The app that died in this window is the **Kilter Board app** (backend shut 26 March 2026, twelve
years of user logs lost when Aurora and Kilter fell out over trademarks). Stōkt, Crux, Sprai,
Retro Flash, Lasso and The Lab are all still trading, so if a wall went dark at the gym the more
likely cause is **Stōkt's 12-month wall access expiring**, which looks exactly like a dead app.

Every serious app now has the same spine:

| | Stōkt | Crux | Sprai | The Lab |
|---|---|---|---|---|
| Hold map | auto-scan + paid hand-mapping | auto-scan + hand-fix | AI outlines, editable | manual tap |
| Set flow | tap holds, feet rules, grade, draft→publish | tap holds, start/finish, angle, drafts | tap holds, drafts | tap holds, start/finish |
| Community | feed, follows, comments, invites | per-gym feed, comments, beta video | lists, ratings | comments, share links |
| Logging | sends/flashes/attempts, charts | attempts, sends, repeats | sends | sends, attempts |

Table stakes to replace a dead app: a photo wall whose hold map survives resets, tap-to-set with
start/finish, name + grade, a feed filterable by grade and sent, send/flash/attempt logging, per-climb
stats, share links, free for climbers.

The two complaints that matter most: **losing data**, and **re-mapping the whole wall after a reset**.
Both are data-model problems, not UI problems. The plan below is shaped around them.

## 2. The one decision that differs from the pack

Summit Map already does "every problem on the wall, mapped, logged and ranked" for the setter's
tape circuit. The spray wall is the same idea with the roles flipped: the **climbers** set the
problems and the holds are the fixed thing.

So: **a new Django app, `spraywall`, not new fields on `Climb`.** `Climb` is one marker at one
x/y inside a `ClimbSet`, and it feeds points, anticheat and the leaderboard. A spray problem is a
set of holds with no tape colour and no meaningful score. Forcing the two into one model means
nullable fields and branching in every view. A separate app reuses `accounts.User`, `base.html`,
`climbs/static/climbs/wall-view.js` and the JSON-API house style, and leaves `climbs` untouched.

Also: **spray problems do not score points and do not enter the circuit leaderboard.** You can't
rank a problem that the climber set themselves — self-set sends would wreck the ranking and trip
the anticheat heuristics. Spray logging is personal stats and social, like the real thing.

## 3. Data model

```python
class SprayWall(models.Model):
    name          = CharField(max_length=100)          # "Spray Wall"
    photo         = FileField(upload_to="spray/")      # rectified + graded, 1560 wide
    width, height = PositiveIntegerField()             # stored photo size, for coordinates
    region        = JSONField(default=list)            # normalised polygon, [[x,y], ...]
    is_visible    = BooleanField(default=True)
    created_at    = DateTimeField(auto_now_add=True)

class Hold(models.Model):
    wall       = ForeignKey(SprayWall, related_name="holds")
    x, y       = FloatField()          # 0-1 against the photo
    r          = FloatField()          # radius as a fraction of width, so it stays round
    kind       = CharField(choices=[("hand","Hand"),("foot","Foot")], default="hand")
    retired_at = DateTimeField(null=True)   # never delete a hold
```

`SprayProblem`: `wall`, `name`, `grade` (reuse `GRADE_CHOICES`), `setter` FK, `status`
(`draft`/`published`/`retired`), `created_at`. Holds attach through `ProblemHold(problem, hold,
role)` with `role` in `start`/`hand`/`foot`/`finish` — a through table from day one so start/finish
can land later without migrating data.

`SprayAscent`: `problem`, `user`, `style` (`attempt`/`send`/`flash`/`repeat`), `logged_at`.
Grades and ratings get the same vote models the circuit already uses.

### Resets

This is the part worth getting right, because it is the number one complaint.

- **Never delete a hold.** `retired_at` marks it gone. Problems referencing a retired hold flip to
  `retired` on save and stay readable as history.
- **Partial reset** (swap twenty holds, the normal case): retire those holds, add new ones to the
  *same photo*. Ninety percent of problems keep working untouched.
- **Full re-shoot** (new panels, new lighting): create a **new `SprayWall` row** with a new photo.
  The old wall keeps its problems and logs forever as an archive. A re-shoot is the only thing that
  costs a re-map, and it should be rare — the photo is the long-lived thing, holds come and go on it.

## 4. The hold map (Phase 0, done once)

### Bake the photo

The spike ran the real photo through a pipeline that works with PIL + numpy only:

1. Crop/rectify to just the black wall plus kickboard (source quad ≈ `(0,120) (1755,205) (1560,2180) (0,2180)`
   — the delivery sample stopped at `2085` and clipped the bottom of the kickboard, so extend it).
2. `MedianFilter(3)` for grain, grey-world white balance, luma stretch p0.5–p99.5,
   **selective** saturation (`S' = S + 0.55·S²/255`) so holds lift and the grey wall stays grey,
   contrast 1.10.
3. Emit 1560 / 1280 / 900 / 400 px **WebP** — 1280 measures 216 KB against 987 KB for the original,
   a 78% saving. No tiles: 3 MP does not need a pyramid.
4. Hand-draw the wall region polygon (6–10 points). Thresholding the dark region failed badly — it
   covered 82% of the frame including floor and the blue wall.

Perspective correction is worth it: the black wall is a trapezoid, and squaring it up equalises hold
spacing and clips the orange and blue side walls out of frame. It is a one-off 0.16 s transform.
**Visual check required after the bake** — the kickboard must come out horizontal.

**The grade is for humans, not for the detector.** Detection measurably got no better on the graded
image — gentle flat-fielding and a contrast stretch only added texture noise and took the candidate
count from 468 to 599. Run the detector on the original (white balance at most), and use the graded
derivative only for display.

### Detect the holds

A second, harder pass with OpenCV plus a supervised filter reached **496 holds — 469 on the black
wall, 27 on the kickboard — at ~82% precision and ~78–85% recall**. True count is ~470–500 once
small chips are included, so the map is close to complete in volume but not in accuracy.

The first heuristic pass (PIL + numpy only) got 447 at 87%/87 and is what the numbers above improve
on: the dark lower band went from **69% to roughly 93% recall**, the kickboard from 80% to complete,
double detections collapse at 0.52·(r₁+r₂), the blue side wall is clipped by the region polygon, and
the chip channel now demands ≥95 px² plus rim-edge energy so chalk specks stop firing.

What it took: a 5×5 median pre-filter to kill splatter speckle, multi-scale local contrast, black-hat
at 9/15/25 px for dark holds, top-hat for highlights, chroma instead of HSV saturation (unstable on
the navy wall), seven candidate channels, distance-transform splitting of merged blobs, and a
52-feature logistic-regression filter trained on 468 hand-labelled candidates. A trained classifier
beats hand-tuned thresholds once you're past the easy holds — that is the main lesson of this pass.

Where it still fails, and these are the permanent gaps:
- **Black holds with no bolt, highlight or brand mark** (~10–15 of them) are unreachable by
  photometry. The neutral-dark channel needs something to key on.
- **Cream-on-haze in the upper third** is still the ghost source, ~15% of detections there, because
  a flat paint patch and a cream hold are near-identical numerically.
- **A few dozen rings** sit on a hold's shadow or edge rather than dead centre.

That trades out at **30–45 minutes** of deleting ~90 ghosts and adding ~60 misses, against 3–4 hours
from scratch. Unattended is still not on the table, and the ghosts cluster in the upper haze exactly
where they're most visible, so it must be corrected before anyone sees it. Going further means the
trained segmentation model (Crux claims 99.5% from a server GPU; the open
`andples/climbing-hold-segmentation` YOLO26+SAM2 does 3.4 s on a 5090 and 30–100 s on CPU here) —
a later upgrade, not a v1 dependency.

Reproduce with `detect_all.py` in `scratch/spraywall-research/v2/`; it emits the rectified photo,
`holds.json` (normalised `{x,y,r}` against the rectified image — the actual import format), the
homography, and annotated proofs.

**Run the bake offline**, as `scripts/bake_spraywall.py` committed to the repo: it needs numpy and
PIL, the app deliberately has neither (it uses a plain `FileField` and shrinks avatars in the browser
so `requirements.txt` stays Django + gunicorn + whitenoise). The script writes `holds.json`; a small
`manage.py import_holds` loads it as `status=suggested`. The human then fixes it in the mapper below.
Cheap, reproducible, no server-side CV, no GPU, no new runtime dependency.

## 4b. The vector wall (built)

The wall is now a flat projection rather than a photograph: the annotated photo was rectified to
an even rectangle (1584x2000, aspect 0.792) and every hold was segmented from the image, then
cartoonised to three flat tones with its bolt holes drawn as small dark circles. Each hold is a
`<g class="hold" data-hold-id>` whose silhouette path is the collider — that is the button.

**444 holds**, and the count is trustworthy because it is a census rather than a detector: the
user circled every hold in yellow, and the ring count and the hold count agree at 444. 430 holds
were segmented with GrabCut seeded from the ring; 14 on the bottom mat row fall back to the ring
shape because the mat hides the hold, which is exactly where the user said the rings are drawn
more clearly.

This replaces the detector's role in Phase 0: the auto-detection work was useful for proving the
problem was tractable, but a hand-annotated wall beats it outright, and the vector map is ground
truth for any future re-shoot.

Dev site: `projects/spraywall-dev/`, served at `http://192.168.0.76:8100/`. Two panes, synced
pan and zoom — rectified photo beside the vector wall — with hold selection, id/colour readout,
a numbers overlay, and "copy problem ids" that emits the JSON a saved problem will take.

## 5. The two screens

### Hold mapper — staff only, `/spray/admin/<wall_id>/`

The hard part is already in the repo: `wall-view.js` does pointer pan, pinch, wheel, double-tap and
clamped panning, and `climb_admin.html` already has tap-to-place with pointerup debouncing.

- One `<canvas>` layer inside `#map-content`, drawn from the hold array. **Not 440 DOM markers** —
  `rescaleMarkers()` would rewrite four attributes per marker per frame, which is 1,760 writes a
  frame and guaranteed jank.
- Tap empty space = add, tap a hold = select, drag = move, long-press = delete, ~20 steps of undo.
- Bulk tools: import suggestions, "select band and delete" for a bad auto-pass, region polygon tracer.
- Save the whole map as one debounced `PUT` of JSON, with a version field to stop two staff
  clobbering each other.

### Problem creator — any signed-in climber, `/spray/`

- Holds render as small dots; tapping one fills it in. The tap is hit-tested as **nearest hold within
  ~24 screen px**, not as a per-element circle, because holds average 14–23 CSS px apart when the
  wall is fitted to a 390 px phone — well under a touch target.
- So: require 2–3× zoom before setting, and show a **loupe above the finger**. Hit-testing and a
  loupe are what make this feel good rather than fiddly.
- Clustering stays **off**. Holds are physical targets; merging neighbours makes a problem unsettable.
- Then name, grade, start/finish, save as draft or publish. Sheet UI reuses the existing pattern.
- Problem detail shows the photo with that problem's holds lit and the rest dimmed, plus comments,
  grade votes, and "log attempt / send / repeat". Share link and QR — `qrcode.js` is already vendored.

## 6. Integration details

- **Nav:** a fourth link between Map and Leaderboard, reusing the `current` context variable and the
  inline SVG icon convention.
- **Images:** Django already serves `/media/` through `django.views.static.serve` because there is no
  web server in front. A 200 KB wall photo on every visit deserves better: a dedicated view with a
  strong `ETag` and `Cache-Control: public, max-age=31536000, immutable` on content-hashed names.
- **Service worker:** it only caches `/static/` and the manifest today, so the wall photo would
  re-download on every visit. Add the 1280 variant and the thumbnail to the cache list; leave the
  1560 for the mapper and lazy-load it.
- **Theme:** the photo is dark, the app is dark (`--bg: #070c13`). Dim the off-wall area with a
  single even-odd SVG path over the image so the eye isn't dragged to the orange wall.
- **Requirements:** unchanged. No Pillow, no OpenCV, no build step.

## 7. Phases

| Phase | Work | Effort |
|---|---|---|
| 0 | Bake photo + region + assisted hold detection, human correction, import | 1 day, and the correction is only ~40 minutes of it |
| 1 | `spraywall` models, wall view, tap-to-set, create/publish problem | 2 evenings |
| 2 | Problem list and filters, detail view, logging, grade and star votes | 2 evenings |
| 3 | Staff mapper polish: bulk tools, undo, region tracer, retire holds | 1 evening |
| 4 | Personal stats, share QR, problem of the week, beta images, comps | later |

Phase 1 alone already replaces the dead app: a photo wall, holds you can tap, problems you can set,
publish and log.

## 8. Risks

- **The auto-pass is tuned to this photo at this exposure.** A future re-shoot may need retuning; the
  remedy is to keep the mapper good enough that hand-fixing is fine.
- **The map is 496 rings, not 496 holds.** About 90 of them are ghosts and about 60 real holds are
  missing; that has to be corrected once, because climbers should never have to think about the hold
  map.
- **Empty-network cold start**: a wall with no problems is worthless. Seed it with 20–30 problems from
  staff before launch, and consider a "problem of the week".
- **Vendor risk is the whole reason for this** — worth noting that the build is ~4–5 evenings and the
  app becomes something nobody can switch off or put behind a lapsed subscription.

## 9. Open questions

1. Is this photo a **third surface** alongside Main Wall and The Cave, or does it belong to one of them?
2. Do problems need **start and finish** holds, or is a plain set enough? (The wall says "NO FEET ON
   WOOD", which suggests house rules are worth encoding somewhere.)
3. Should **staff curate** the spray wall (hide bad problems), or is it fully open like the forum?
4. Is a better **re-shoot** possible — straight on, phone level, exposure locked, whole kickboard in
   frame? It would fix the holds cut off at the left edge and make the auto-pass cleaner.
