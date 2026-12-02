#!/usr/bin/env python3
"""Paired cross-set comparison of hold outline sets.

Runs the exact same measurement code and thresholds as measure.py (it imports
it) over several polygon sets and reports, for each candidate, the wall-level
numbers plus a *paired* comparison against the current build on the holds both
sets cover. Pairing is what makes the comparison fair when a set abstains on
its hard cases: it compares only holds both sets claim to have solved.

Run:
    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
        scratch/lasso-v4/eval/compare.py --out scratch/lasso-v4/eval
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure as M  # noqa: E402


def sign_test_p(worse: int, better: int) -> float:
    """Exact two-sided sign test p-value (ties excluded before calling)."""
    n = worse + better
    if n == 0:
        return 1.0
    k = min(worse, better)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def run_one(photo, locs, path, label, cur=None):
    polys, skipped = M.load_polys(M._resolve_in(path))
    ids = sorted(i for i in polys if i in locs)
    metrics = []
    for hid in ids:
        m = M.measure_hold(photo, hid, polys[hid], locs[hid])
        m["fail_score"], comps, reasons = M.failure_score(m)
        m["components"] = comps
        m["fail_tests"] = M.hard_fail_tests(m)
        metrics.append(m)
    by = {m["hold_id"]: m for m in metrics}
    fails = sum(1 for m in metrics if m["fail_tests"])
    return {
        "label": label,
        "path": str(path),
        "coverage": {"measured": len(metrics), "skipped": len(skipped),
                     "expected": len(locs), "skipped_ids": skipped},
        "metrics": by,
        "summary": {
            "n": len(metrics),
            "edge_support_p50": float(np.median([m["edge_support"] for m in metrics])),
            "edge_support_mean": float(np.mean([m["edge_support"] for m in metrics])),
            "offset_median_p50": float(np.median([m["offset_median"] for m in metrics
                                                  if np.isfinite(m.get("offset_median", np.nan))])),
            "abs_offset_p50": float(np.median([abs(m["offset_median"]) for m in metrics
                                               if np.isfinite(m.get("offset_median", np.nan))])),
            "offset_iqr_p50": float(np.median([m["offset_iqr"] for m in metrics
                                               if np.isfinite(m.get("offset_iqr", np.nan))])),
            "contrast_p50": float(np.median([m["contrast_dE_median"] for m in metrics])),
            "area_ratio_p50": float(np.median([m["area_ratio_locator"] for m in metrics])),
            "score_mean": float(np.mean([m["fail_score"] for m in metrics])),
            "score_p50": float(np.median([m["fail_score"] for m in metrics])),
            "score_p90": float(np.percentile([m["fail_score"] for m in metrics], 90)),
            "holds_failing": fails,
            "edge_support_fail": sum(1 for m in metrics if not (m["edge_support"] >= M.EDGE_SUPPORT_GOOD)),
            "offset_bias_fail": sum(1 for m in metrics if np.isfinite(m.get("offset_median", np.nan))
                                    and abs(m["offset_median"]) > M.OFFSET_MEDIAN_TOL),
            "offset_spread_fail": sum(1 for m in metrics if np.isfinite(m.get("offset_iqr", np.nan))
                                      and m["offset_iqr"] > M.OFFSET_IQR_TOL),
        },
    }


def paired(a, b, cur):
    """Compare candidate a against current on holds both cover."""
    common = sorted(set(a["metrics"]) & set(cur["metrics"]))
    if not common:
        return None
    da = np.array([a["metrics"][i]["fail_score"] - cur["metrics"][i]["fail_score"] for i in common])
    sa = np.array([a["metrics"][i]["edge_support"] - cur["metrics"][i]["edge_support"] for i in common])
    oa = np.array([abs(a["metrics"][i]["offset_median"]) - abs(cur["metrics"][i]["offset_median"])
                   for i in common if np.isfinite(a["metrics"][i].get("offset_median", np.nan))
                   and np.isfinite(cur["metrics"][i].get("offset_median", np.nan))])
    ia = np.array([a["metrics"][i]["offset_iqr"] - cur["metrics"][i]["offset_iqr"] for i in common
                   if np.isfinite(a["metrics"][i].get("offset_iqr", np.nan))
                   and np.isfinite(cur["metrics"][i].get("offset_iqr", np.nan))])
    better = int((da < -1e-9).sum())
    worse = int((da > 1e-9).sum())
    return {
        "n_common": len(common),
        "score_delta_mean": float(da.mean()),
        "score_delta_p50": float(np.median(da)),
        "holds_better": better,
        "holds_worse": worse,
        "holds_tied": len(common) - better - worse,
        "sign_test_p": sign_test_p(worse, better),
        "support_delta_mean": float(sa.mean()),
        "abs_offset_delta_p50": float(np.median(oa)) if oa.size else float("nan"),
        "iqr_delta_p50": float(np.median(ia)) if ia.size else float("nan"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="scratch/lasso-v4/eval")
    ap.add_argument("--current", default=M.DEFAULT_PATHS["current"])
    ap.add_argument("--sets", default=None,
                    help="label=path,... ; default current + agents A,B,C,D + guides if present")
    ap.add_argument("--photo", default=M.DEFAULT_PATHS["photo"])
    ap.add_argument("--locators", default=M.DEFAULT_PATHS["locators"])
    args = ap.parse_args(argv)
    outdir = M._out_path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    if args.sets:
        specs = []
        for item in args.sets.split(","):
            label, path = item.split("=", 1)
            specs.append((label.strip(), path.strip()))
    else:
        specs = [("current", args.current)]
        for k, p in M.DEFAULT_PATHS["agents"].items():
            if M._rel(p).exists():
                specs.append((f"agent{k}", p))
        if M._rel(M.DEFAULT_PATHS["guides"]).exists():
            specs.append(("guides", M.DEFAULT_PATHS["guides"]))

    t0 = time.time()
    photo = M.Photo(M._resolve_in(args.photo))
    locs = M.load_locators(M._resolve_in(args.locators))
    results = {}
    for label, path in specs:
        t = time.time()
        results[label] = run_one(photo, locs, path, label)
        s = results[label]["summary"]
        print(f"{label:10s} n={s['n']:3d}  support p50={s['edge_support_p50']:.3f}  "
              f"|off| p50={s['abs_offset_p50']:.2f}  iqr p50={s['offset_iqr_p50']:.2f}  "
              f"score p50={s['score_p50']:5.1f}  failing={s['holds_failing']:3d}  "
              f"({time.time()-t:.1f}s)")
    cur = results.get("current")
    paired_out = {}
    if cur:
        for label, res in results.items():
            if label == "current":
                continue
            pr = paired(res, cur, cur)
            if pr:
                paired_out[label] = pr
    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "thresholds": {
            "EDGE_SUPPORT_GOOD": M.EDGE_SUPPORT_GOOD,
            "OFFSET_MEDIAN_TOL": M.OFFSET_MEDIAN_TOL,
            "OFFSET_IQR_TOL": M.OFFSET_IQR_TOL,
            "CONTRAST_MIN_DE": M.CONTRAST_MIN_DE,
        },
        "sets": {k: {"summary": v["summary"], "coverage": v["coverage"]} for k, v in results.items()},
        "paired_vs_current": paired_out,
    }
    (outdir / "compare.json").write_text(json.dumps(out, indent=1))

    # markdown
    L = []
    L.append("# Cross-set comparison")
    L.append("")
    L.append("Same measurement code, photo and thresholds as `measure.py`. Values in canonical px.")
    L.append("")
    L.append("## Each set on its own")
    L.append("")
    L.append("| set | measured | of 447 | edge_sup p50 | |offset| p50 | offset_iqr p50 | dE p50 | area/r² p50 | score p50 | score p90 | failing |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for label, res in results.items():
        s = res["summary"]
        L.append(f"| {label} | {s['n']} | {s['n']/447*100:.0f}% | {s['edge_support_p50']:.3f} | "
                 f"{s['abs_offset_p50']:.2f} | {s['offset_iqr_p50']:.2f} | {s['contrast_p50']:.1f} | "
                 f"{s['area_ratio_p50']:.2f} | {s['score_p50']:.1f} | {s['score_p90']:.1f} | "
                 f"{s['holds_failing']} |")
    L.append("")
    L.append("Coverage matters: a set that abstains on its hard holds looks better here than a set that")
    L.append("attempts all of them. Read this table together with the paired table below.")
    L.append("")
    if paired_out:
        L.append("## Paired against the current build")
        L.append("")
        L.append("Only holds covered by both sets. `better`/`worse` count holds whose failure score dropped")
        L.append("or rose; the sign test is exact and two-sided.")
        L.append("")
        L.append("| set | n common | score Δ mean | score Δ p50 | better | worse | tied | sign-test p | support Δ mean | |offset| Δ p50 | iqr Δ p50 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for label, p in paired_out.items():
            L.append(f"| {label} | {p['n_common']} | {p['score_delta_mean']:+.1f} | {p['score_delta_p50']:+.1f} | "
                     f"{p['holds_better']} | {p['holds_worse']} | {p['holds_tied']} | {p['sign_test_p']:.2g} | "
                     f"{p['support_delta_mean']:+.3f} | {p['abs_offset_delta_p50']:+.2f} | {p['iqr_delta_p50']:+.2f} |")
        L.append("")
        L.append("A negative score delta / positive support delta means the candidate is closer to the")
        L.append("photo's edges than the current build on the same holds.")
    L.append("")
    L.append("## Reproduce")
    L.append("")
    L.append("```bash")
    L.append("cd /data/home/Homelab")
    L.append("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \\")
    L.append("  scratch/lasso-v4/eval/compare.py --out scratch/lasso-v4/eval")
    L.append("```")
    (outdir / "COMPARE.md").write_text("\n".join(L) + "\n")
    print(f"wrote {outdir/'compare.json'} and COMPARE.md in {time.time()-t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
