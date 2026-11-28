"""Paired statistical comparison of MO-AOA against each baseline, and a Friedman test
across all algorithms, for one batch and one setting (task count + load level).

Pure standard library (no SciPy): the paired test is the Wilcoxon signed-rank test with an
exact null distribution for small samples and a normal approximation (with continuity
correction and tie correction) otherwise; a paired t-test and Cohen's d_z are also reported
for reference. The Shapiro-Wilk normality screen in the manuscript protocol needs SciPy and
is not computed here, so the nonparametric Wilcoxon result is treated as primary. Holm-
Bonferroni correction is applied within each (metric, setting) family of three comparisons.

Usage:  python analysis/stats.py results/<batch> [--tasks 5000] [--rho 0.85]
Writes <batch>/stats-<setting>.csv and prints a summary.
"""
import argparse
import csv
import itertools
import math
import statistics
from pathlib import Path

BASELINES = ['NSGA_II', 'PSO', 'ACO']
ALGORITHMS = ['MO_AOA'] + BASELINES
# Direction: for these metrics a smaller value is better; 'sla' and 'hv' are larger-better.
SMALLER_BETTER = {'latency_ms', 'energy_kwh', 'cost', 'igd', 'opt_runtime_s', 'norm_latency',
                  'critical_miss_rate'}
METRICS = ['latency_ms', 'energy_kwh', 'cost', 'sla', 'hv', 'igd', 'opt_runtime_s']


def normal_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def wilcoxon(diffs):
    """Two-sided Wilcoxon signed-rank test on paired differences (zeros dropped).
    Returns (statistic W, p-value, rank-biserial effect size)."""
    nz = [d for d in diffs if d != 0]
    n = len(nz)
    if n == 0:
        return float('nan'), 1.0, 0.0
    order = sorted(range(n), key=lambda i: abs(nz[i]))
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(nz[order[j + 1]]) == abs(nz[order[i]]):
            j += 1
        avg = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    w_pos = sum(r for d, r in zip(nz, ranks) if d > 0)
    w_neg = sum(r for d, r in zip(nz, ranks) if d < 0)
    w = min(w_pos, w_neg)
    total = n * (n + 1) / 2.0
    rbc = (w_pos - w_neg) / total  # matched-pairs rank-biserial correlation
    if n <= 18:                    # exact null distribution by sign enumeration (2^n <= 262144)
        count = 0
        le = 0
        for signs in itertools.product((0, 1), repeat=n):
            s = sum(r for bit, r in zip(signs, ranks) if bit)
            count += 1
            if s <= w:
                le += 1
        p = min(1.0, 2.0 * le / count)
    else:                          # normal approximation with tie + continuity correction
        mean = n * (n + 1) / 4.0
        ties = {}
        for r in ranks:
            ties[r] = ties.get(r, 0) + 1
        tie_term = sum(t**3 - t for t in ties.values())
        var = (n * (n + 1) * (2 * n + 1) - tie_term / 2.0) / 24.0
        z = (w - mean + 0.5) / math.sqrt(var) if var > 0 else 0.0
        p = min(1.0, 2.0 * normal_cdf(-abs(z)))
    return w, p, rbc


def paired_t(diffs):
    """Paired t-test p-value (normal approx to the t distribution) and Cohen's d_z."""
    n = len(diffs)
    m = statistics.mean(diffs)
    sd = statistics.stdev(diffs) if n > 1 else 0.0
    if sd == 0:
        return (1.0 if m == 0 else 0.0), float('inf') if m else 0.0
    dz = m / sd
    t = dz * math.sqrt(n)
    p = min(1.0, 2.0 * normal_cdf(-abs(t)))   # large-sample approximation
    return p, dz


def holm(pairs):
    """Holm-Bonferroni within a family. pairs: list of (label, p). Returns {label: p_adj}."""
    ordered = sorted(pairs, key=lambda kv: kv[1])
    m = len(ordered)
    adj = {}
    running = 0.0
    for i, (label, p) in enumerate(ordered):
        running = max(running, (m - i) * p)
        adj[label] = min(1.0, running)
    return adj


def friedman(by_alg):
    """Friedman test across algorithms on paired instances. by_alg: {alg: [values per seed]}
    with smaller-better already oriented so rank 1 = best. Returns (chi2, p, mean ranks)."""
    algs = list(by_alg)
    k = len(algs)
    n = len(next(iter(by_alg.values())))
    rank_sums = {a: 0.0 for a in algs}
    for i in range(n):
        row = sorted(((by_alg[a][i], a) for a in algs), key=lambda kv: kv[0])
        j = 0
        while j < k:
            t = j
            while t + 1 < k and row[t + 1][0] == row[j][0]:
                t += 1
            avg = (j + 1 + t + 1) / 2.0
            for u in range(j, t + 1):
                rank_sums[row[u][1]] += avg
            j = t + 1
    mean_ranks = {a: rank_sums[a] / n for a in algs}
    chi2 = (12.0 / (n * k * (k + 1))) * sum(r**2 for r in rank_sums.values()) - 3 * n * (k + 1)
    # p-value from chi-square with k-1 df via the regularized gamma (series/continued fraction).
    p = 1.0 - _chi2_cdf(chi2, k - 1)
    return chi2, p, mean_ranks


def _chi2_cdf(x, df):
    if x <= 0:
        return 0.0
    return _lower_gamma(df / 2.0, x / 2.0) / math.gamma(df / 2.0)


def _lower_gamma(s, x):
    """Lower incomplete gamma via series expansion (adequate for the df used here)."""
    term = 1.0 / s
    total = term
    n = 1
    while n < 1000:
        term *= x / (s + n)
        total += term
        if term < total * 1e-12:
            break
        n += 1
    return total * math.exp(-x + s * math.log(x))


def load(batch, tasks, rho):
    rows = list(csv.DictReader((batch / 'runs.csv').open()))
    sel = [r for r in rows if int(r['tasks']) == tasks and abs(float(r['rho']) - rho) < 1e-9]
    by = {a: {} for a in ALGORITHMS}
    for r in sel:
        if r['algorithm'] in by:
            by[r['algorithm']][int(r['seed'])] = r
    return by


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('batch', type=Path)
    ap.add_argument('--tasks', type=int, default=5000)
    ap.add_argument('--rho', type=float, default=0.85)
    args = ap.parse_args()
    by = load(args.batch, args.tasks, args.rho)
    seeds = sorted(set(by['MO_AOA']) & set.intersection(*[set(by[b]) for b in BASELINES]))
    if not seeds:
        raise SystemExit('No shared seeds for that setting in runs.csv')
    print(f'setting tasks={args.tasks} rho={args.rho} paired seeds={len(seeds)}')

    out_rows = []
    for metric in METRICS:
        fam = []
        details = {}
        for b in BASELINES:
            # paired difference MO-AOA minus baseline on the same seed; skip seeds with a
            # missing value for this metric (e.g. a blank HV/IGD on a degenerate run).
            diffs = []
            for s in seeds:
                a1, a2 = by['MO_AOA'][s][metric], by[b][s][metric]
                if a1 in ('', None) or a2 in ('', None):
                    continue
                diffs.append(float(a1) - float(a2))
            w, pw, rbc = wilcoxon(diffs)
            pt, dz = paired_t(diffs)
            fam.append((b, pw))
            details[b] = (statistics.mean(diffs), pw, rbc, pt, dz)
        adj = holm(fam)
        for b in BASELINES:
            md, pw, rbc, pt, dz = details[b]
            out_rows.append(dict(metric=metric, comparison=f'MO_AOA_vs_{b}', mean_diff=md,
                                 wilcoxon_p=pw, holm_p=adj[b], rank_biserial=rbc,
                                 ttest_p=pt, cohen_dz=dz))
        # Friedman across all four, oriented so smaller rank = better; restrict to seeds
        # where every algorithm has a value for this metric.
        orient = (lambda v: v) if metric in SMALLER_BETTER else (lambda v: -v)
        fseeds = [s for s in seeds if all(by[a][s][metric] not in ('', None) for a in ALGORITHMS)]
        chi2, pf, mr = friedman({a: [orient(float(by[a][s][metric])) for s in fseeds]
                                 for a in ALGORITHMS})
        out_rows.append(dict(metric=metric, comparison='Friedman', mean_diff='',
                             wilcoxon_p=pf, holm_p='', rank_biserial='',
                             ttest_p=f'chi2={chi2:.3g}',
                             cohen_dz='; '.join(f'{a}={mr[a]:.2f}' for a in ALGORITHMS)))
        print(f'\n{metric}: Friedman chi2={chi2:.3g} p={pf:.3g} '
              f'mean-ranks ' + ', '.join(f'{a}={mr[a]:.2f}' for a in ALGORITHMS))
        for b in BASELINES:
            md, pw, rbc, pt, dz = details[b]
            print(f'  MO-AOA vs {b:8s} mean_diff={md:+.4g} Wilcoxon p={pw:.3g} '
                  f'Holm p={adj[b]:.3g} rank-biserial={rbc:+.2f} (t p={pt:.3g}, dz={dz:+.2f})')

    name = f'{args.tasks}_rho{args.rho:.2f}'
    out = args.batch / f'stats-{name}.csv'
    with out.open('w', newline='') as f:
        wri = csv.DictWriter(f, fieldnames=['metric', 'comparison', 'mean_diff', 'wilcoxon_p',
                                            'holm_p', 'rank_biserial', 'ttest_p', 'cohen_dz'])
        wri.writeheader()
        wri.writerows(out_rows)
    print(f'\nwrote {out}')


if __name__ == '__main__':
    main()
