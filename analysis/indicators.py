"""HV/IGD on a reference front, computed once per batch after every run has finished (paper Sec. 4.3).

Usage:  python analysis/indicators.py results/<batch> [--scope instance|setting] [--workers N]

Input layout (written by benchmark.py during the runs; raw objective values, all minimized):
  <batch>/archives/<setting>/<ALGORITHM>/seed_<k>.csv
  <batch>/snapshots/<setting>/<ALGORITHM>/seed_<k>_it<t>.csv
  header: cost,norm_latency,energy_kwh,sla_violation,critical_misses

--scope instance (default, the paper definition): one reference front per problem instance = setting and seed,
                 i.e. built from the final archives of all algorithms on that same workload.
--scope setting  (diagnostic only): one reference front per setting pooled over all seeds. Seeds are different
                 workloads, so this mostly measures workload difficulty; it is kept for transparency.

Critical deadlines (constraint with priority over all objectives): for each front, m* = the minimum number of
critical misses over all points of all its runs. The reference front is the nondominated set of the points with
exactly m* misses; its ideal/nadir give the min-max bounds. A run (or snapshot) whose archive has more than m*
misses gets HV = 0 and no IGD (blank), and is flagged at_min_critical = 0.

HV: exact (pareto.hypervolume), on min-max normalized objectives, reference point 1.1 per objective, divided by
1.1^4 so 1 means the whole reference box is dominated. Points beyond the reference point contribute nothing.
A constant objective (nadir == ideal) is mapped to 0. IGD: mean Euclidean distance from each normalized
reference-front point to the nearest normalized point of the evaluated set.

Writes (suffix "_setting" for --scope setting):
  indicators.csv              setting,algorithm,seed,hv,igd,archive_size,critical_misses,at_min_critical
  convergence_indicators.csv  setting,algorithm,seed,iteration,hv,igd,critical_misses,at_min_critical
  bounds.json                 ideal, nadir, m*, reference-front size and HV, reference point per front
"""
import argparse, csv, glob, json, math, os, sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pareto import hypervolume, nondominated

OBJ = ["cost", "norm_latency", "energy_kwh", "sla_violation"]
CON = "critical_misses"
ALIASES = {"norm_latency": "latency_ms"}  # files written before normalized latency was introduced
REF = [1.1] * len(OBJ)
BOX = math.prod(REF)  # 1.1^4


def load(path):
    """(objective tuples, critical-miss counts); a missing constraint column counts as 0 misses."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    get = lambda r, k: r[k] if k in r else r[ALIASES[k]]
    return [tuple(float(get(r, k)) for k in OBJ) for r in rows], [int(float(r.get(CON) or 0)) for r in rows]


def bounds(front):
    lo = [min(p[i] for p in front) for i in range(len(OBJ))]  # ideal
    hi = [max(p[i] for p in front) for i in range(len(OBJ))]  # nadir
    rng = [h - l if h > l else 1.0 for l, h in zip(lo, hi)]   # constant objective -> 0
    return lo, hi, rng


def norm(points, lo, rng):
    return [tuple((v - l) / r for v, l, r in zip(p, lo, rng)) for p in points]


def hv(points_n):
    inside = [p for p in points_n if all(v < r for v, r in zip(p, REF))]  # beyond the reference point adds 0
    return hypervolume(inside, REF) / BOX if inside else 0.0


def igd(ref_n, pts_n):
    return sum(min(math.dist(r, p) for p in pts_n) for r in ref_n) / len(ref_n)


def reference(sets):
    """sets: iterable of (points, crits). Returns m*, front, lo, hi, rng, normalized front."""
    sets = list(sets)
    m_star = min(c for _, crits in sets for c in crits)
    front = nondominated(p for points, crits in sets for p, c in zip(points, crits) if c == m_star)
    lo, hi, rng = bounds(front)
    return m_star, front, lo, hi, rng, norm(front, lo, rng)


def score(points, crits, m_star, lo, rng, ref_n):
    """(hv, igd or None, archive critical misses, at_min_critical) for one evaluated set."""
    c = min(crits) if crits else m_star
    if not points or c > m_star:
        return 0.0, None, c, False
    pn = norm([p for p, k in zip(points, crits) if k == m_star], lo, rng)
    return hv(pn), igd(ref_n, pn), c, True


def _score(job):
    key, path, m_star, lo, rng, ref_n = job
    points, crits = load(path)
    return (key, len(points)) + score(points, crits, m_star, lo, rng, ref_n)


def _parse(path):
    """archives/<setting>/<ALG>/seed_<k>.csv or snapshots/.../seed_<k>_it<t>.csv -> (setting, alg, seed, iteration)."""
    parts = os.path.normpath(path).split(os.sep)
    setting, alg, name = parts[-3], parts[-2], parts[-1][:-4]
    if "_it" in name:
        seed, it = name[5:].split("_it")
        return setting, alg, int(seed), int(it)
    return setting, alg, int(name[5:]), None


def _fmt(x):
    return "" if x is None else f"{x:.12g}"


def main(batch, scope="instance", workers=None):
    suffix = "" if scope == "instance" else "_" + scope
    finals = defaultdict(dict)  # front key -> {(alg, seed): path}
    for f in glob.glob(os.path.join(batch, "archives", "*", "*", "seed_*.csv")):
        setting, alg, seed, _ = _parse(f)
        finals[setting if scope == "setting" else f"{setting}/seed_{seed}"][(alg, seed)] = f
    if not finals:
        raise SystemExit(f"No archives under {os.path.join(batch, 'archives')}")
    snaps = defaultdict(list)
    for f in glob.glob(os.path.join(batch, "snapshots", "*", "*", "seed_*_it*.csv")):
        setting, alg, seed, it = _parse(f)
        snaps[setting if scope == "setting" else f"{setting}/seed_{seed}"].append((alg, seed, it, f))

    all_bounds, final_jobs, snap_jobs, hv_ref = {}, [], [], {}
    for key, runs in sorted(finals.items()):
        m_star, front, lo, hi, rng, ref_n = reference(load(path) for path in runs.values())
        hv_ref[key] = hv(ref_n)
        all_bounds[key] = {"scope": scope, "objectives": OBJ, "ideal": lo, "nadir": hi,
                           "reference_point_normalized": REF, "min_critical_misses": m_star,
                           "front_size": len(front), "reference_front_hv": hv_ref[key],
                           "runs": len(runs), "algorithms": sorted({a for a, _ in runs})}
        final_jobs += [((key, alg, seed), path, m_star, lo, rng, ref_n) for (alg, seed), path in sorted(runs.items())]
        # Convergence snapshots use the same m*, bounds and reference front as the final archives.
        snap_jobs += [((key, alg, seed, it), path, m_star, lo, rng, ref_n) for alg, seed, it, path in snaps.get(key, [])]

    with ProcessPoolExecutor(max_workers=workers) as pool:
        final_scores = list(pool.map(_score, final_jobs, chunksize=4))
        snap_scores = list(pool.map(_score, snap_jobs, chunksize=16))

    rows = []
    for (key, alg, seed), size, h, g, c, at_min in final_scores:
        # A run's archive is part of the union whose (m*-filtered) nondominated set is the reference front.
        assert h <= hv_ref[key] + 1e-12, f"HV above reference front: {key} {alg} {seed}"
        rows.append([key.split("/")[0], alg, seed, f"{h:.12g}", _fmt(g), size, c, int(at_min)])
    conv = sorted([key.split("/")[0], alg, seed, it, f"{h:.12g}", _fmt(g), c, int(at_min)]
                  for (key, alg, seed, it), size, h, g, c, at_min in snap_scores)

    with open(os.path.join(batch, f"indicators{suffix}.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["setting", "algorithm", "seed", "hv", "igd", "archive_size", "critical_misses", "at_min_critical"])
        w.writerows(sorted(rows))
    with open(os.path.join(batch, f"convergence_indicators{suffix}.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["setting", "algorithm", "seed", "iteration", "hv", "igd", "critical_misses", "at_min_critical"])
        w.writerows(conv)
    with open(os.path.join(batch, f"bounds{suffix}.json"), "w") as f:
        json.dump(all_bounds, f, indent=2)
    return rows, conv, all_bounds


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("batch")
    parser.add_argument("--scope", choices=["instance", "setting"], default="instance")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()
    rows, conv, b = main(args.batch, args.scope, args.workers)
    print(f"{len(rows)} final archives, {len(conv)} snapshots, {len(b)} reference fronts "
          f"(sizes {sorted(v['front_size'] for v in b.values())}) -> {args.batch}")
