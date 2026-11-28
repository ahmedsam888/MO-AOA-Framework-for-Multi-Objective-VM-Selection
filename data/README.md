# Result summaries

Small, human-readable outputs of the three batches reported in the paper. The raw per-run archives, per-iteration fronts, and replayable mappings (about 4.4 GB in total) are not stored in git; they are meant to be archived separately (e.g. Zenodo) and linked here once a DOI exists.

| Folder | Batch | Runs |
|---|---|---|
| `full-grid/` | 5 algorithms x 30 seeds (42-71) x {5k, 10k, 20k} tasks x rho in {0.30, 0.60, 0.85, 0.95} | 1,800 |
| `ablation/` | `MO_AOA` and variants `MO_AOA_V1`-`V5`, 30 seeds, 5k tasks, rho = 0.85 | 180 |

## Files in each folder

| File | Contents |
|---|---|
| `runs.csv` | one row per run (algorithm, tasks, seed, rho, objectives, HV, IGD, search runtime, critical-miss rate, per-class latency) |
| `summary.csv` | per algorithm and setting: means and sample standard deviations |
| `diagnostics.csv` | archive size, repair counts, evaluations, search wall/CPU time, analytic vs simulated values |
| `indicators.csv`, `convergence-summary.csv`, `hv-stabilization.csv` | post-batch HV/IGD and convergence logs |
| `heuristics.csv`, `evaluator-agreement.txt` | reference heuristics simulated in CloudSim; analytic-vs-CloudSim agreement |
| `stats-<tasks>_rho<rho>.csv` | paired Wilcoxon / Holm / rank-biserial / Friedman results for one setting |
| `manifest.json` | exact settings, source-file SHA-256 hashes, Java version |

Units: latency in ms, energy in kWh, cost in USD, SLA in percent of soft-class tasks meeting their deadline, `opt_runtime_s` in seconds (search wall-clock only).
