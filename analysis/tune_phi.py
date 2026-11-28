"""Tune phi (move_fraction) for MO_AOA and PSO on tuning seeds only.

For each phi in --phis, runs each algorithm on --tasks tasks at utilization --rho for seeds base..base+runs-1,
with the experiment configuration (only utilization and move_fraction changed). For every algorithm and seed,
the archives of all phi values are scored together with the paper's per-instance rule (indicators.py):
reference front = nondominated points at the minimum critical-miss count, shared min-max bounds, exact HV
(ref 1.1^4) and IGD; archives with more critical misses get HV 0. The chosen phi per algorithm maximizes mean HV;
ties go to the smaller phi. Benchmark seeds (42-71) are refused.
"""
import argparse, datetime, json, os, re, statistics, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from benchmark import read_csv, write_csv, runtime_classpath, keep_awake, config_for, java, OBJECTIVES, CONSTRAINT
import indicators


def main():
    keep_awake()
    parser = argparse.ArgumentParser()
    parser.add_argument('--phis', type=float, nargs='+', default=[0.001, 0.005, 0.01, 0.02])
    parser.add_argument('--algorithms', nargs='+', default=['MO_AOA', 'PSO'])
    parser.add_argument('--tasks', type=int, default=5000)
    parser.add_argument('--rho', type=float, default=0.85)
    parser.add_argument('--base-seed', type=int, default=1000)
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--config', default='experiment.properties')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    seeds = list(range(args.base_seed, args.base_seed + args.runs))
    if set(seeds) & set(range(42, 72)):
        parser.error('Tuning seeds must not overlap benchmark seeds 42-71')
    base = config_for(Path(args.config).read_text(), args.rho)
    out = Path('results') / ('tuning-phi-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    out.mkdir(parents=True)
    classpath = runtime_classpath(root)
    jobs = []
    for phi in args.phis:
        folder = out / f'phi-{phi:g}'
        folder.mkdir()
        text = re.sub(r'(?m)^move_fraction(\.[A-Z_]+)?=.*\n?', '', base) + f'move_fraction={phi:g}\n'
        (folder / 'experiment.properties').write_text(text)
        jobs += [(phi, folder, s) for s in seeds]

    def run(job):
        # Algorithms of one phi/seed run sequentially: they share the per-seed workload/heuristics files in the folder.
        phi, folder, seed = job
        for algorithm in args.algorithms:
            p = subprocess.run(java(root, classpath, 'HealthcareSimulation', args.tasks, 100, seed, folder, algorithm, folder / 'experiment.properties'),
                               capture_output=True, text=True, timeout=7200)
            (folder / f'{algorithm}-s{seed}.log').write_text(p.stdout + p.stderr)
            if p.returncode:
                raise RuntimeError(f'{algorithm} seed {seed} phi {phi} failed; see {folder}')
            print(f'done phi={phi:g} {algorithm} seed={seed}', flush=True)
    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(run, jobs))

    rows = []
    for algorithm in args.algorithms:
        for seed in seeds:
            prefix = f'{algorithm}-t{args.tasks}-v100-s{seed}'
            sets = [indicators.load(out / f'phi-{phi:g}' / f'{prefix}-archive.csv') for phi in args.phis]
            m_star, front, lo, hi, rng, ref_n = indicators.reference(sets)
            for phi, (points, crits) in zip(args.phis, sets):
                h, g, c, at_min = indicators.score(points, crits, m_star, lo, rng, ref_n)
                raw = read_csv(out / f'phi-{phi:g}' / f'{prefix}-raw.csv')[0]
                rows.append(dict(algorithm=algorithm, phi=phi, seed=seed, hv=h, igd='' if g is None else g, at_min_critical=int(at_min),
                                 archive_critical_misses=c, archive_size=raw['archive_size'], norm_latency=raw['norm_latency'],
                                 energy_kwh=raw['energy_kwh'], cost=raw['cost'], sla=raw['sla'], critical_misses=raw['critical_misses'],
                                 opt_runtime_s=raw['opt_runtime_s']))
    write_csv(out / 'tuning-runs.csv', rows)
    summary, chosen = [], {}
    for algorithm in args.algorithms:
        best = None
        for phi in args.phis:
            g = [r for r in rows if r['algorithm'] == algorithm and r['phi'] == phi]
            entry = dict(algorithm=algorithm, phi=phi, runs=len(g), runs_at_min_critical=sum(r['at_min_critical'] for r in g))
            for k in ['hv', 'igd', 'archive_size', 'norm_latency', 'energy_kwh', 'cost', 'sla', 'critical_misses', 'opt_runtime_s']:
                v = [float(r[k]) for r in g if r[k] != '']
                entry[k + '_mean'] = statistics.mean(v) if v else ''
                entry[k + '_sample_sd'] = statistics.stdev(v) if len(v) > 1 else ''
            summary.append(entry)
            if best is None or entry['hv_mean'] > best['hv_mean'] + 1e-12:
                best = entry
        chosen[algorithm] = best['phi']
    write_csv(out / 'tuning-summary.csv', summary)
    (out / 'chosen.json').write_text(json.dumps(dict(
        chosen_phi=chosen, seeds=seeds, tasks=args.tasks, rho=args.rho, phis=args.phis,
        criterion='max mean HV over tuning seeds; per algorithm and seed, archives of all phi values scored together '
                  '(reference front at the minimum critical-miss count, shared bounds); ties to the smaller phi'), indent=2))
    for e in summary:
        sd = e['hv_sample_sd']
        print(f"{e['algorithm']:7} phi={e['phi']:<6g} HV={e['hv_mean']:.4f}" + (f"+-{sd:.3f}" if sd != '' else '') +
              f" IGD={e['igd_mean'] if e['igd_mean'] == '' else round(e['igd_mean'], 4)} at_min={e['runs_at_min_critical']}/{e['runs']}"
              f" archive={e['archive_size_mean']:.1f} critical={e['critical_misses_mean']:.1f} opt_s={e['opt_runtime_s_mean']:.1f}")
    print('CHOSEN', json.dumps(chosen), out.resolve())


if __name__ == '__main__':
    main()
