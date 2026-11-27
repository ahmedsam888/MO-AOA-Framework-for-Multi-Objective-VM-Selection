# MO-AOA Framework for Multi-Objective VM Selection in Healthcare Hybrid Cloud-IoT

Code, configuration, and result summaries for a simulation study of a discrete **Multi-Objective Archimedes Optimization Algorithm (MO-AOA)** for task-to-VM assignment under a clinically motivated synthetic workload. MO-AOA is compared with **NSGA-II**, **PSO**, **ACO**, and a **round-robin** baseline in [CloudSim Plus 8.5.7](https://cloudsimplus.org/).

Every optimizer minimizes four objectives at once: **cost, normalized latency, energy, and soft-SLA violations**. Critical-alarm deadline misses are handled as a constraint (see [Constraint handling](#constraint-handling)). The output is a Pareto archive scored with exact hypervolume (HV) and IGD.

## What the study found

Over a grid of 3 task sizes (5,000 / 10,000 / 20,000) x 4 load levels (rho = 0.30 / 0.60 / 0.85 / 0.95) x 30 paired seeds (1,800 runs):

- **Speed:** MO-AOA has the lowest search time of the four optimizers in all 12 settings (2.2-4.5x faster than NSGA-II, 1.6-3.2x faster than PSO, 18-53x faster than ACO).
- **Quality:** MO-AOA does **not** match NSGA-II or PSO once load rises. At 5,000 tasks and rho = 0.85, mean latency is 7,320 ms (MO-AOA) vs 4,257 ms (NSGA-II); HV is about 0.004 vs 0.331. MO-AOA's archive stays small (roughly 4-10 members).
- **Critical alarms:** MO-AOA misses no critical deadline at any 5k or 10k setting up to rho = 0.85. Misses appear at rho = 0.95 and at 20,000 tasks (about 0.002%-1.5% of alarms for MO-AOA), and the other optimizers show similar small rates at some settings. Round-robin misses 34%-82% throughout. Protection is **not guaranteed** by the method.
- **Ablation:** the deadline repair is what protects critical tasks. Without it, critical deadlines are missed in 27 of 30 seeds. Index rounding is about 3x slower and worse; random initialization worsens IGD and latency after correction, but not HV. V3's better mean HV/IGD is not significant after correction.

The comparison tables are in `data/`; the per-run CSVs behind every number are included.

## Prerequisites

- **JDK 17 or newer** (pom targets release 17; the reported runs used Java(TM) 21.0.8 (HotSpot)). Check with `java -version`.
- **Maven 3.9 or newer.** Downloads CloudSim Plus and the other Java dependencies.
- **Python 3.9 or newer.** The analysis scripts use **only the standard library**; nothing to `pip install`.

## Setup

Download or clone this repository, then open a terminal in its root directory. The publication URL will be recorded after the remote repository is created.

```bash
mvn -q compile dependency:build-classpath -Dmdep.outputFile=target/classpath.txt -Dmdep.includeScope=runtime
```

### Check the install

```bash
# Hand-calculated timing, energy, repair, workload-generator and reproducibility checks
java -cp "target/classes:$(cat target/classpath.txt)" research.healthcare.ValidationChecks   # use ; instead of : on Windows
python -m unittest discover -s analysis -p "test_*.py"
```

## Reproducing the results

All commands write to a new `results/<label>-<timestamp>/` folder (git-ignored). Each Java process uses up to 2 GiB of heap.

**One run of one algorithm**

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\run.ps1 -Tasks 5000 -Vms 100 -Seed 42 -Algorithm MO_AOA
```
```bash
# Mac / Linux
./run.sh 5000 100 42 MO_AOA
```

**Full comparative grid** (5 algorithms x 30 seeds x 3 task sizes x 4 load levels = 1,800 runs). This takes many hours; ACO at 20,000 tasks dominates. The batch is resumable with `--resume results/<folder>` and the same options.

```bash
python analysis/benchmark.py --runs 30 --tasks 5000 10000 20000 \
    --utilizations 0.30 0.60 0.85 0.95 --base-seed 42 --workers 2 --label full-grid
```

`run-benchmark.ps1` / `run-benchmark.sh` run the same defaults after building.

**Ablation** (full MO-AOA vs variants V1-V5; 180 runs at 5,000 tasks, rho = 0.85)

```bash
python analysis/benchmark.py --runs 30 --tasks 5000 --utilizations 0.85 --base-seed 42 --workers 2 \
    --algorithms MO_AOA MO_AOA_V1 MO_AOA_V2 MO_AOA_V3 MO_AOA_V4 MO_AOA_V5 --label ablation
```

**Paired statistics** for one setting of a finished batch

```bash
python analysis/stats.py results/<batch> --tasks 5000 --rho 0.85   # writes <batch>/stats-5000_rho0.85.csv
```

**Re-tune the move fraction phi** on the tuning seeds only (1000-1004, disjoint from the benchmark seeds 42-71)

```bash
python analysis/tune_phi.py --phis 0.001 0.005 0.01 0.02 --tasks 5000 --rho 0.85 --base-seed 1000 --runs 5
```

**Recompute HV/IGD** on any batch: `python analysis/indicators.py results/<batch>` (add `--scope setting` for the pooled diagnostic).

## Repository layout

```
src/main/java/research/healthcare/
  ExperimentModel.java       clinical workload generator, objectives, analytic FCFS evaluator, deadline repair
  Optimizers.java            MO_AOA (+ ablation variants), NSGA_II, PSO, ACO, ROUND_ROBIN, seeding heuristics, archive
  HealthcareSimulation.java  CloudSim Plus model; runs one optimizer and writes its outputs
  PreciseSpaceShared.java    space-shared scheduler that keeps fractional MI between updates
  PreciseDatacenter.java     datacenter without the stock 10 ms update floor
  EvaluatorAgreement.java    analytic-vs-CloudSim agreement on random mappings
  ValidationChecks.java      hand-calculated timing, energy, repair, workload and reproducibility checks
analysis/
  benchmark.py               batch runner: paired seeds, validation, HV/IGD, summaries, convergence
  indicators.py              post-batch HV/IGD on per-instance reference fronts
  pareto.py                  exact hypervolume, IGD, nondominated filter, normalization
  stats.py                   paired Wilcoxon / Holm / Friedman (standard library only)
  tune_phi.py                phi tuning on tuning seeds
  test_metrics.py            unit tests for HV/IGD
data/                        result summaries for the two reported batches (see data/README.md)
experiment.properties        every workload and algorithm parameter
```

## Workload and simulation model

All values live in `experiment.properties`, and each batch copies them into its `manifest.json`.

| Parameter | Value |
|---|---|
| Task classes (alarm / monitoring / analytics) | shares 10% / 60% / 30%, fixed in every run |
| Task length (MI) | 20-100 / 50-200 / 1,000-10,000 |
| End-to-end deadline | 200-300 ms / 500 ms / 5-30 s, measured from generation, network delay included |
| Arrivals | alarms: Markov-modulated Poisson; monitoring: periodic streams (1 s period, +/-5% jitter, random phase); analytics: Poisson |
| Burst chain | two states, exponential dwells 12 s (normal) / 2 s (burst), burst factor 5, class mean rates held fixed |
| Load | total rate = rho x fleet MIPS / mean task length, rho in {0.30, 0.60, 0.85, 0.95} |
| Network | per-task uplink delay uniform 60-100 ms (no network topology, contention, or routing) |
| VMs | 100, one core each: 1,000 / 2,000 / 4,000 MIPS (34 / 33 / 33), assigned in turn |
| VM price (per hour) | $0.025 / $0.05 / $0.10, billed per second from t = 0 to the VM's last task; unused VMs cost nothing |
| VM power (idle / busy) | 10/30, 15/55, 25/100 W, linear in utilization (CloudSim `PowerModelHostSimple`) |
| Search budget | N = 100, T = 250, i.e. 25,100 evaluations per run, identical for all optimizers; archive capacity 100 |
| Initial population | round-robin, speed-weighted round-robin, earliest-finish-time, then random mappings |
| Move fraction phi | MO-AOA 0.01, PSO 0.001 (selected using preliminary-workload tuning on seeds 1000-1004; not retuned on the final grid) |
| Seeds | benchmark 42-71; tuning 1000-1004 |

The workload parameters are design choices motivated by clinical scenarios, not values recovered from a hospital trace. This is **offline** scheduling: arrival times are known in advance. VMs run tasks one at a time in FCFS order. VM boot time, migration, failures, and RAM/bandwidth contention are not modeled.

## Algorithms

- **MO_AOA** is a discrete adaptation of the Archimedes optimization algorithm (Hashim et al., 2021). Each object carries a scalar density, volume, and acceleration. The raw acceleration is `(density_s + volume_s * acc_s) / max(1e-12, density_i * volume_i)` for a guide object `s` (random during exploration, a nondominated population member during exploitation), min-max normalized to [0.1, 1]. The transfer factor is `TF = exp(t/T - 1)` and the density factor is `d = exp(1 - t/T) - t/T`, with C1 = 2, C2 = 6. The step `C * rand * acc * d / C2` sets **how many tasks are reassigned** (at most phi * n), never a VM index. Exploration copies those tasks' VMs from a random object. Exploitation starts from an archive leader chosen by a binary crowding tournament, then moves the tasks toward the object's own VMs or to random VMs. A proposed move is rejected if the object's current solution dominates it. The generic AOA position and lambda-schedule equations are not used.
- **NSGA_II**: rank and crowding binary tournaments, uniform crossover (p = 0.9), per-gene random-reset mutation (p = 1/n), elitist environmental selection.
- **PSO**: discrete multiobjective PSO. Per-task velocity in [0, 0.2] is the probability of switching to the personal-best or leader VM; inertia falls from 0.9 to 0.4; c1 = c2 = 1.5; a turbulence step reassigns `(1 - t/T) * phi * n` tasks.
- **ACO**: multiobjective ant system; ants choose VMs in proportion to `tau^1 * eta^2` with `eta = 1 / response time` given the ant's own queues; evaporation 0.2, minimum pheromone 0.01.
- **ROUND_ROBIN**: task `i` to VM `i mod m`; one evaluation, no repair.

### Ablation variants

The variants are not all single-component changes relative to the full method. Repair is compared using V1 versus V3 and V2 versus full; scalar/Pareto guidance and acceptance are compared as a bundle using V1 versus V2 and V3 versus full. V4 also changes proposal/guide construction; it is not an isolated VM-label permutation test.

| Name | Change relative to `MO_AOA` |
|---|---|
| `MO_AOA_V1` | equal-weight scalar fitness, no archive guidance, **no deadline repair** |
| `MO_AOA_V2` | Pareto handling with archive, **no deadline repair** |
| `MO_AOA_V3` | equal-weight scalar fitness **with** repair |
| `MO_AOA_V4` | continuous update plus index rounding instead of the reassignment operator |
| `MO_AOA_V5` | random-only initialization (no heuristic seeds) |

In V1 and V3 the search is guided by a scalar fitness, but the reporting archive is still maintained by dominance so HV/IGD can be computed.

### Constraint handling

- **Constrained dominance.** Solutions carry a fifth value, the number of critical-alarm deadline misses. In `Optimizers.dominates`, fewer critical misses always wins; with equal misses, ordinary Pareto dominance on the four objectives applies. This governs the archive, leader selection, and acceptance.
- **Deadline repair** (all optimizers except round-robin, and not in V1/V2). During the analytic evaluation, a task that would miss its deadline is moved to the VM giving its earliest finish if that is strictly earlier. Late **alarms are always repaired (uncapped)**; other classes are repaired at most `round(0.02 * n)` times per solution.
- **Final selection.** From the final archive, take the member with the fewest critical misses, then the highest soft-SLA compliance, then lower normalized latency, then energy, then cost.

Nothing here guarantees that critical deadlines are met: when the fleet is saturated, even the earliest-finish VM can miss.

## Metrics

- `cost`: USD, as above. `latency_ms`: mean of `(finish - generation)`, including network delay and queueing. `energy_kwh`: busy time at P(1) plus idle time at P(0) over each used VM's lease. `sla`: percentage of **monitoring and analytics** tasks (the soft classes) that meet their deadline. `critical_miss_rate`: share of alarms that miss.
- **HV and IGD** are computed once, after the whole batch, by `analysis/indicators.py`. For each problem instance (setting and seed) the reference front is the nondominated union of the final archives of all algorithms on that same workload, restricted to the minimum critical-miss count; objectives are normalized by its ideal and nadir points (saved as `bounds.json`). HV is exact 4-D with reference point 1.1 per objective, divided by 1.1^4; archives with more critical misses than the instance minimum get HV 0 and no IGD. IGD is the mean distance from the reference front to the archive. The reference front is empirical, not a true Pareto front, and depends on which algorithms are in the batch.
- **Statistics** (`analysis/stats.py`): two-sided Wilcoxon signed-rank on per-seed paired differences (MO-AOA vs each baseline), Holm correction within each (metric, setting) family, matched-pairs rank-biserial effect size, and a Friedman test across the four algorithms per setting. The primary inference uses Wilcoxon. No Shapiro-Wilk screen is run. The CSV additionally contains approximate paired-t/Cohen-d diagnostics, which are not the manuscript's primary tests.

## Reproducing the ablation statistics

```bash
python analysis/ablation_stats.py data/ablation
python prepare_figures.py
```

The post-hoc ablation analysis uses six paired contrasts and eight metrics, with one Holm correction over all 48 tests. It reports paired counts, raw/adjusted p-values, rank-biserial effects, mean/median differences, and descriptive variability. IGD comparisons involving V1/V2 have only three usable pairs; missing IGD is not imputed. The generated provenance file records the input hash. Figures are PGFPlots/TikZ sources, intended for LaTeX.

## Outputs

Each batch writes `results/<label>-<timestamp>/`:

| File | Contents |
|---|---|
| `runs.csv` | one row per run: cost, latency, energy, SLA, HV, IGD, search runtime, critical-miss rate, per-class latency |
| `summary.csv` | per algorithm and setting: means and sample SDs |
| `diagnostics.csv` | archive size, repair counts, evaluations, search wall/CPU time, analytic vs simulated values |
| `indicators.csv`, `convergence-summary.csv`, `hv-stabilization.csv` | post-batch HV/IGD, convergence trajectory, HV stabilization (reported only; no early stop) |
| `heuristics.csv` | round-robin, speed-weighted round-robin and EFT simulated in CloudSim |
| `evaluator-agreement.*` | analytic evaluator vs CloudSim on 20 random mappings per setting |
| `archives/`, `snapshots/`, `*-mappings.csv.gz`, `runs/` | raw archives, per-iteration fronts, replayable mappings, per-run files (large; **not** in this repository) |
| `manifest.json` | settings, source hashes, Java version |

## Validation

- `ValidationChecks` covers hand-calculated service and queueing times, deadline misses, energy units, the deadline repair, constrained dominance and the selection rule, the seeding heuristics, the clinical workload generator (rates, shares, burst chain, periodic streams), dense-arrival precision, mapping bounds, nondominated archives, equal search budgets, and seed reproducibility.
- `test_metrics.py` checks HV and IGD against known values, normalization, and that no run exceeds the reference front's HV.
- The batch runner re-verifies every selected mapping's timings, single-core execution, deadlines, cost, and energy before accepting a run.
- The analytic evaluator used during the search agrees with CloudSim on 20 random mappings per setting. Across the 12 grid settings, Pearson r is at least 0.99999 for every objective, and the worst mean relative error is 2.7e-6 for latency and 1.9e-7 for energy (`data/full-grid/evaluator-agreement.txt`).

**Why a custom scheduler:** CloudSim Plus 8.5.7's stock `CloudletSchedulerSpaceShared` discards fractional MI at each update. With millisecond-scale tasks and a 1 microsecond event interval, tasks barely progress (in a 200-task test only 77 finished before the 10^6-event cap). `PreciseSpaceShared` carries fractional MI forward and `PreciseDatacenter` removes the 10 ms update floor. Neither changes task lengths or VM MIPS.

## Scope and limitations

- Simulation on synthetic workloads only; no real hospital trace was used.
- Offline scheduling with known arrivals; optimization times of seconds to minutes make this a periodic-allocation method, not a per-event scheduler.
- Critical-deadline protection comes from the repair and is not guaranteed.
- Under load MO-AOA trails NSGA-II and PSO on latency, soft-SLA, and Pareto-front quality; its advantage is search speed.

## Publication and provenance

This package includes software and small run-level/aggregate results, not private reviewer correspondence or manuscript drafts. Raw archives, iteration fronts, and replayable mappings are not included; full HV/IGD regeneration requires those raw files or a new benchmark run. They have not yet been assigned a public archival DOI. Original hardware specifications were not retained; no current-machine hardware is substituted.

See `PROVENANCE.json` for the SHA-256 inventory of the packaged Java sources and original result CSVs. Experiment manifests preserve the hashes recorded when the runs were produced; this publication package does not claim to be a new experimental run.

The implementation has not been compared against NSGA-III, MOEA/D, SPEA2, or TM-MOAOA and does not enforce guaranteed critical deadlines. Cloud prices and VM power profiles are simulation assumptions; there is no clinical-trace validation or time-varying carbon model.

## Citation

See `CITATION.cff`. A paper describing this study is in preparation; please cite the software entry until it appears.

## License

GNU General Public License v3.0; see `LICENSE`. The project builds on CloudSim Plus (GPLv3), and `PreciseSpaceShared` and `PreciseDatacenter` extend CloudSim Plus classes.
