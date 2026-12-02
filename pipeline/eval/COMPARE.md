> **SUPERSEDED — DO NOT USE.** This report was measured on `scratch/spraywall-v3/rectified_hi.png`, which is **not the photograph**: a later colour pass overwrote hold interiors with flat colour patches, so every edge measured on it is fake. The valid re-measure on the clean reference (`scratch/lasso-v4/out/clean/clean_hi.png`) is in `report_current_clean/` (build) and `report_lasso_clean/` + `report_agent*_clean/` (candidates). See `README.md`.

# Cross-set comparison

Same measurement code, photo and thresholds as `measure.py`. Values in canonical px.

## Each set on its own

| set | measured | of 447 | edge_sup p50 | |offset| p50 | offset_iqr p50 | dE p50 | area/r² p50 | score p50 | score p90 | failing |
|---|---|---|---|---|---|---|---|---|---|---|
| current | 444 | 99% | 0.794 | 0.62 | 2.12 | 24.0 | 1.00 | 14.3 | 37.0 | 406 |
| agentA | 339 | 76% | 0.962 | 0.12 | 0.54 | 34.9 | 1.04 | 0.3 | 5.9 | 69 |
| agentB | 447 | 100% | 0.646 | 1.25 | 2.11 | 16.1 | 1.16 | 22.3 | 45.0 | 420 |
| agentC | 216 | 48% | 0.795 | 1.20 | 1.53 | 25.0 | 0.89 | 14.9 | 35.6 | 183 |
| agentD | 447 | 100% | 0.886 | 0.25 | 0.80 | 32.5 | 1.01 | 1.3 | 25.4 | 176 |

Coverage matters: a set that abstains on its hard holds looks better here than a set that
attempts all of them. Read this table together with the paired table below.

## Paired against the current build

Only holds covered by both sets. `better`/`worse` count holds whose failure score dropped
or rose; the sign test is exact and two-sided.

| set | n common | score Δ mean | score Δ p50 | better | worse | tied | sign-test p | support Δ mean | |offset| Δ p50 | iqr Δ p50 |
|---|---|---|---|---|---|---|---|---|---|---|
| agentA | 337 | -13.0 | -11.0 | 310 | 20 | 7 | 5.2e-68 | +0.138 | -0.46 | -1.47 |
| agentB | 444 | +7.5 | +6.4 | 148 | 296 | 0 | 1.9e-12 | -0.132 | +0.56 | -0.09 |
| agentC | 215 | +4.2 | +2.7 | 88 | 127 | 0 | 0.0094 | -0.058 | +0.56 | -0.44 |
| agentD | 444 | -10.0 | -9.6 | 368 | 65 | 11 | 2e-52 | +0.077 | -0.43 | -1.21 |

A negative score delta / positive support delta means the candidate is closer to the
photo's edges than the current build on the same holds.

## Reproduce

```bash
cd /data/home/Homelab
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
  scratch/lasso-v4/eval/compare.py --out scratch/lasso-v4/eval
```
