"""Run paired clinical-workload experiments; compute HV/IGD only after the whole batch (indicators.py).

A setting is (task count, utilization rho), named <tasks>_rho<rho>, e.g. 5000_rho0.85. Every algorithm runs on
the same seeds of every setting. Per-run files go to runs/<setting>/; raw archives and snapshots for the
indicators go to archives/<setting>/<ALG>/ and snapshots/<setting>/<ALG>/.
"""
import argparse
import csv
import datetime
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pareto import nondominated

ALGORITHMS = ['ROUND_ROBIN', 'MO_AOA', 'NSGA_II', 'PSO', 'ACO',
              # Ablation variants (R3.1): selectable via --algorithms, not part of the default batch.
              'MO_AOA_V1', 'MO_AOA_V2', 'MO_AOA_V3', 'MO_AOA_V4', 'MO_AOA_V5']
CLASSES = ['alarm', 'monitoring', 'analytics']
UTILIZATIONS = [0.30, 0.60, 0.85, 0.95]
# runs.csv: the original ten columns, then the load level and the clinical reporting columns.
FIELDS = ['algorithm', 'tasks', 'seed', 'cost', 'latency_ms', 'energy_kwh', 'sla', 'hv', 'igd', 'opt_runtime_s',
          'rho', 'norm_latency', 'critical_miss_rate'] + [f'latency_ms_{c}' for c in CLASSES]
SUMMARY_METRICS = FIELDS[3:10] + FIELDS[11:] + ['hv_setting', 'igd_setting']
# HV/IGD are never computed during runs: analysis/indicators.py computes them once every run of the batch has finished.
OBJECTIVES = ['cost', 'norm_latency', 'energy_kwh', 'sla_violation']
CONSTRAINT = 'critical_misses'
HV_EPS = 1e-3    # relative HV change threshold for "evaluations to HV stabilization" (reported, not a stop rule)
HV_WINDOW = 3    # consecutive logged checkpoints below HV_EPS


def read_csv(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def group_by(items, key):
    groups = {}
    for item in items:
        groups.setdefault(key(item), []).append(item)
    return groups


def write_csv(path, rows, fields=None):
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields or list(rows[0]), extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def runtime_classpath(root):
    """Compiled classes plus runtime jars. Uses target/classpath.txt, written by
    `mvn dependency:build-classpath -Dmdep.outputFile=target/classpath.txt` (the run scripts do this);
    falls back to a project-local Maven repository in .tools/m2."""
    listed = root / 'target/classpath.txt'
    if listed.exists():
        jars = [p for p in listed.read_text().strip().split(os.pathsep) if p]
        for jar in jars:
            if not Path(jar).exists():
                raise FileNotFoundError(jar)
        return os.pathsep.join([str(root / 'target/classes'), *jars])
    coordinates = [('org/cloudsimplus', 'cloudsimplus', '8.5.7'), ('org/apache/commons', 'commons-math3', '3.6.1'),
                   ('org/apache/commons', 'commons-lang3', '3.17.0'), ('org/apache/commons', 'commons-collections4', '4.4'),
                   ('com/google/code/gson', 'gson', '2.12.1'), ('ch/qos/logback', 'logback-core', '1.5.18'),
                   ('ch/qos/logback', 'logback-classic', '1.5.18'), ('org/slf4j', 'slf4j-api', '2.0.17'),
                   ('org/jetbrains', 'annotations', '26.0.2')]
    jars = [root / '.tools/m2' / g / n / v / f'{n}-{v}.jar' for g, n, v in coordinates]
    for jar in jars:
        if not jar.exists():
            raise FileNotFoundError(jar)
    return os.pathsep.join(map(str, [root / 'target/classes', *jars]))


def keep_awake():
    """Windows: ask the OS not to idle-sleep while this process runs (released automatically on exit).
    Wall-clock timings are invalid if the machine sleeps; Modern Standby via lid/power button can still override this."""
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def setting_name(tasks, rho):
    return f'{int(tasks)}_rho{float(rho):.2f}'


def config_for(base_text, rho):
    """Base configuration with the utilization replaced (one file per load level)."""
    text, count = re.subn(r'(?m)^utilization=.*$', f'utilization={rho:.2f}', base_text)
    if count != 1:
        raise ValueError('Base configuration needs exactly one utilization= line')
    return text


def java(root, classpath, main_class, *args):
    return ['java', '-Xmx2g', f'-Dlogback.configurationFile={root / "src/main/resources/logback.xml"}', '-cp', classpath,
            f'research.healthcare.{main_class}', *map(str, args)]


def validate(run_dir, prefix, row):
    """Independent re-check of one run: per-task timings, deadlines, class metrics, per-VM cost/energy, archive,
    selection rule and analytic-vs-CloudSim agreement of the selected mapping."""
    detail = read_csv(run_dir / f'{prefix}-tasks.csv')
    vms = read_csv(run_dir / f'{prefix}-vms.csv')
    f = lambda r, k: float(r[k])
    n = int(row['tasks'])
    assert len(detail) == int(row['completed']) == n and len({r['task_id'] for r in detail}) == n
    for r in detail:
        assert f(r, 'finish_s') >= f(r, 'start_s') >= f(r, 'arrival_s') - 1e-8
        assert math.isclose(f(r, 'arrival_s'), f(r, 'gen_s') + f(r, 'delay_s'), abs_tol=1e-9)
        assert 0.06 - 1e-9 <= f(r, 'delay_s') <= 0.1 + 1e-9
        assert (r['deadline_met'] == 'true') == (f(r, 'finish_s') <= f(r, 'deadline_s'))
    latency = [(f(r, 'finish_s') - f(r, 'gen_s')) * 1000 for r in detail]
    assert math.isclose(statistics.mean(latency), f(row, 'latency_ms'), rel_tol=1e-9, abs_tol=1e-6)
    normalized = [(f(r, 'finish_s') - f(r, 'gen_s')) / (f(r, 'deadline_s') - f(r, 'gen_s')) for r in detail]
    assert math.isclose(statistics.mean(normalized), f(row, 'norm_latency'), rel_tol=1e-8, abs_tol=1e-9)
    soft = [r for r in detail if r['class'] != 'alarm']
    alarms = [r for r in detail if r['class'] == 'alarm']
    if soft:
        assert math.isclose(100 * sum(r['deadline_met'] == 'true' for r in soft) / len(soft), f(row, 'sla'), abs_tol=1e-7)
    assert int(row['alarms']) == len(alarms)
    assert int(row['critical_misses']) == sum(r['deadline_met'] != 'true' for r in alarms)
    for c in CLASSES:
        values = [(f(r, 'finish_s') - f(r, 'gen_s')) * 1000 for r in detail if r['class'] == c]
        if values:
            assert math.isclose(statistics.mean(values), f(row, f'latency_ms_{c}'), rel_tol=1e-8, abs_tol=1e-6)
    for metric in ['cost', 'energy_kwh']:
        assert math.isclose(sum(float(r[metric]) for r in vms), f(row, metric), rel_tol=1e-8, abs_tol=1e-12)
    by_vm = group_by(detail, lambda r: int(r['vm_id']))
    for vm in vms:
        timeline = sorted((f(r, 'start_s'), f(r, 'finish_s')) for r in by_vm.get(int(vm['vm_id']), []))
        assert all(a[1] <= b[0] + 1e-8 for a, b in zip(timeline, timeline[1:]))
        busy = sum(b - a for a, b in timeline)
        assert math.isclose(busy, f(vm, 'busy_s'), abs_tol=1e-7)
        # Each used VM is leased from t=0 to its last task finish; unused VMs cost nothing.
        lease = max((b for _, b in timeline), default=0.0)
        assert math.isclose(lease, f(vm, 'lease_s'), abs_tol=1e-9)
        expected = (f(vm, 'idle_watts') * lease + (f(vm, 'max_watts') - f(vm, 'idle_watts')) * busy) / 3_600_000
        assert math.isclose(expected, f(vm, 'energy_kwh'), rel_tol=1e-8, abs_tol=1e-12)
        assert math.isclose(f(vm, 'price_hour') * lease / 3600, f(vm, 'cost'), rel_tol=1e-8, abs_tol=1e-12)
    archive = read_csv(run_dir / f'{prefix}-archive.csv')
    front = [tuple(float(r[k]) for k in OBJECTIVES) for r in archive]
    crits = [int(r[CONSTRAINT]) for r in archive]
    # Constrained dominance: all archive members share the minimum critical-miss count and are Pareto-nondominated.
    assert len(set(crits)) == 1 and len(front) == len(nondominated(front)) == int(row['archive_size'])
    selected = [r for r in archive if r['selected'] == 'true']
    assert len(selected) == 1
    selected = selected[0]
    # Selection rule (paper 3.7): fewest critical misses, highest soft SLA, then lower latency, energy, cost.
    key = lambda r: (int(r[CONSTRAINT]), float(r['sla_violation']), float(r['norm_latency']), float(r['energy_kwh']), float(r['cost']))
    assert key(selected) == min(map(key, archive))
    # Archive objectives are analytic; the reported row is the CloudSim run of the selected mapping.
    for k in ['cost', 'norm_latency', 'energy_kwh']:
        assert math.isclose(f(selected, k), f(row, 'analytic_' + k), rel_tol=1e-9)
        assert math.isclose(f(row, 'analytic_' + k), f(row, k), rel_tol=1e-3)
    assert math.isclose(100 * (1 - f(selected, 'sla_violation')), f(row, 'analytic_sla'), abs_tol=1e-7)
    assert abs(f(row, 'analytic_sla') - f(row, 'sla')) <= 0.1
    assert int(selected[CONSTRAINT]) == int(row['analytic_critical_misses'])
    assert abs(int(row['analytic_critical_misses']) - int(row['critical_misses'])) <= max(1, 0.001 * len(alarms))
    with gzip.open(run_dir / f'{prefix}-mappings.csv.gz', 'rt') as fh:
        mappings = list(csv.DictReader(fh))
    assert len(mappings) == n * len(front)
    assert all(0 <= int(r['vm_id']) < int(row['vms']) for r in mappings)
    chosen = {int(r['task_id']): int(r['vm_id']) for r in mappings if r['candidate'] == selected['candidate']}
    assert all(chosen[int(r['task_id'])] == int(r['vm_id']) for r in detail)


def export_run(out, run_dir, setting, algorithm, seed, prefix):
    """Raw objective values for the post-batch indicators (no HV/IGD here):
    archives/<setting>/<ALG>/seed_<k>.csv and snapshots/<setting>/<ALG>/seed_<k>_it<t>.csv."""
    fields = OBJECTIVES + [CONSTRAINT]
    archive = out / 'archives' / setting / algorithm / f'seed_{seed}.csv'
    archive.parent.mkdir(parents=True, exist_ok=True)
    write_csv(archive, read_csv(run_dir / f'{prefix}-archive.csv'), fields)
    progress = run_dir / f'{prefix}-progress-fronts.csv.gz'
    if progress.exists():
        with gzip.open(progress, 'rt') as fh:
            by_iteration = group_by(list(csv.DictReader(fh)), lambda r: int(r['iteration']))
        folder = out / 'snapshots' / setting / algorithm
        folder.mkdir(parents=True, exist_ok=True)
        for it, points in by_iteration.items():
            write_csv(folder / f'seed_{seed}_it{it}.csv', points, fields)


def _mean_sd(values):
    values = [float(v) for v in values if v not in ('', None, 'nan', 'NaN')]
    return (statistics.mean(values) if values else '', statistics.stdev(values) if len(values) > 1 else '', len(values))


def finalize(out, rows, workers=None):
    """After the whole batch: HV/IGD on per-instance reference fronts (primary: runs.csv, convergence,
    stabilization), the pooled per-setting diagnostic, then the summaries."""
    import indicators
    by_scope = {}
    for scope in ('instance', 'setting'):
        final, conv, _ = indicators.main(str(out), scope, workers)
        by_scope[scope] = ({(r[0], r[1], int(r[2])): r for r in final}, {(c[0], c[1], int(c[2]), int(c[3])): c for c in conv})
    final, conv = by_scope['instance']
    final_setting, _ = by_scope['setting']
    result = []
    for row in rows:
        row = dict(row)
        key = (setting_name(row['tasks'], row['rho']), row['algorithm'], int(row['seed']))
        row['setting'] = key[0]
        row['hv'], row['igd'], row['at_min_critical'] = final[key][3], final[key][4], final[key][7]
        row['hv_setting'], row['igd_setting'] = final_setting[key][3], final_setting[key][4]
        row['r_bar'] = (int(row['repair_reassignments']) + int(row['alarm_repairs'])) / int(row['evaluations'])
        result.append(row)
    write_csv(out / 'runs.csv', result, FIELDS)
    write_csv(out / 'diagnostics.csv', result)
    curves, stable = [], []
    for row in result:
        run_dir = out / 'runs' / row['setting']
        prefix = f'{row["algorithm"]}-t{row["tasks"]}-v100-s{row["seed"]}'
        if not (run_dir / f'{prefix}-progress.csv').exists():
            continue
        series = []
        for p in read_csv(run_dir / f'{prefix}-progress.csv'):
            it = int(p['iteration'])
            c = conv[(row['setting'], row['algorithm'], int(row['seed']), it)]
            series.append((it, int(p['evaluations']), float(c[4])))
            curves.append(dict(setting=row['setting'], algorithm=row['algorithm'], tasks=row['tasks'], rho=row['rho'], seed=row['seed'],
                               iteration=it, evaluations=p['evaluations'], archive_size=p['archive_size'],
                               mean_crowding=p['mean_crowding'], hv=c[4], igd=c[5], critical_misses=c[6], at_min_critical=c[7]))
        # First checkpoint after which HV changes by <= HV_EPS (relative) for HV_WINDOW consecutive checkpoints.
        hit = None
        for i in range(len(series) - HV_WINDOW):
            if all(abs(series[j + 1][2] - series[j][2]) <= HV_EPS * max(series[j][2], 1e-12) for j in range(i, i + HV_WINDOW)):
                hit = series[i]
                break
        stable.append(dict(setting=row['setting'], algorithm=row['algorithm'], tasks=row['tasks'], rho=row['rho'], seed=row['seed'],
                           stabilization_iteration=hit[0] if hit else '', stabilization_evaluations=hit[1] if hit else '',
                           final_hv=series[-1][2]))
    if curves:
        write_csv(out / 'convergence.csv', curves)
        write_csv(out / 'hv-stabilization.csv', stable)
        table = []
        for (algorithm, setting, iteration), g in sorted(group_by(curves, lambda c: (c['algorithm'], c['setting'], int(c['iteration']))).items()):
            entry = dict(algorithm=algorithm, setting=setting, tasks=g[0]['tasks'], rho=g[0]['rho'], iteration=iteration,
                         evaluations=g[0]['evaluations'], runs=len(g))
            for metric in ['hv', 'igd', 'archive_size', 'mean_crowding']:
                entry[metric + '_mean'], entry[metric + '_sample_sd'], _ = _mean_sd(c[metric] for c in g)
            table.append(entry)
        write_csv(out / 'convergence-summary.csv', table)
    summary = []
    for (setting, algorithm), group in sorted(group_by(result, lambda r: (r['setting'], r['algorithm'])).items()):
        entry = dict(algorithm=algorithm, setting=setting, tasks=group[0]['tasks'], rho=group[0]['rho'], runs=len(group),
                     runs_at_min_critical=sum(int(r['at_min_critical']) for r in group),
                     r_bar=sum(int(r['repair_reassignments']) + int(r['alarm_repairs']) for r in group) / sum(int(r['evaluations']) for r in group),
                     r_bar_capped=sum(int(r['repair_reassignments']) for r in group) / sum(int(r['evaluations']) for r in group),
                     r_bar_alarm=sum(int(r['alarm_repairs']) for r in group) / sum(int(r['evaluations']) for r in group))
        for metric in SUMMARY_METRICS:
            entry[metric + '_mean'], entry[metric + '_sample_sd'], _ = _mean_sd(r[metric] for r in group)
        summary.append(entry)
    write_csv(out / 'summary.csv', summary)
    return result


def write_heuristics(out):
    rows = [r for p in sorted((out / 'runs').glob('*/heuristics-t*-s*.csv')) for r in read_csv(p)]
    rows.sort(key=lambda r: (int(r['tasks']), float(r['rho']), int(r['seed']), r['heuristic']))
    if rows:
        write_csv(out / 'heuristics.csv', rows)


def reindicate(out, workers):
    """Rebuild archives/ and snapshots/ from an existing batch's per-run files, then recompute HV/IGD and summaries."""
    out = Path(out)
    for stale in ['archives', 'snapshots']:
        if (out / stale).exists():
            shutil.rmtree(out / stale)
    rows = []
    for raw in sorted((out / 'runs').glob('*/*-raw.csv')):
        row = read_csv(raw)[0]
        prefix = raw.name[:-len('-raw.csv')]
        validate(raw.parent, prefix, row)
        export_run(out, raw.parent, raw.parent.name, row['algorithm'], row['seed'], prefix)
        rows.append(row)
    rows.sort(key=lambda r: (float(r['rho']), int(r['tasks']), int(r['seed']), ALGORITHMS.index(r['algorithm'])))
    finalize(out, rows, workers)
    write_heuristics(out)
    print(f'REINDICATED {len(rows)} runs: {out.resolve()}', flush=True)


def main():
    keep_awake()
    parser = argparse.ArgumentParser()
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--tasks', type=int, nargs='+', default=[5000, 10000, 20000])
    parser.add_argument('--utilizations', type=float, nargs='+', default=UTILIZATIONS)
    parser.add_argument('--base-seed', type=int, default=42)
    parser.add_argument('--algorithms', nargs='+', choices=ALGORITHMS, default=ALGORITHMS)
    parser.add_argument('--config', default='experiment.properties')
    parser.add_argument('--label', default='clinical', help='Batch folder prefix')
    parser.add_argument('--resume', type=Path)
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=2)
    parser.add_argument('--timeout', type=int, default=7200, help='Seconds per Java run')
    parser.add_argument('--no-agreement', action='store_true', help='Skip the analytic-vs-CloudSim agreement check')
    parser.add_argument('--reindicate', type=Path, help='Existing batch folder: re-export raw archives/snapshots and recompute HV/IGD and summaries; runs no Java')
    args = parser.parse_args()
    if (args.runs < 1 or any(t < 1 for t in args.tasks) or len(set(args.tasks)) != len(args.tasks)
            or len(set(args.algorithms)) != len(args.algorithms) or any(not 0 < u < 1 for u in args.utilizations)
            or len(set(args.utilizations)) != len(args.utilizations)):
        parser.error('Positive run/task counts, unique tasks/algorithms/utilizations, and 0 < utilization < 1 required')
    root = Path(__file__).resolve().parents[1]
    if args.reindicate:
        reindicate(args.reindicate.resolve(), args.workers)
        return
    os.chdir(root)
    config = Path(args.config).resolve()
    base = config.read_text()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = args.resume or Path('results') / f'{args.label}-{stamp}'
    out.mkdir(parents=True, exist_ok=bool(args.resume))
    sources = sorted((root / 'src/main').rglob('*')) + [Path(__file__), root / 'analysis/pareto.py', root / 'analysis/indicators.py', root / 'pom.xml', config]
    hashes = {str(p.relative_to(root)) if p.is_relative_to(root) else str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources if p.is_file()}
    git = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    manifest = dict(
        algorithms=args.algorithms, simulator_version='8.5.7', vms=100, task_counts=args.tasks, utilizations=args.utilizations,
        runs_per_setting=args.runs, seeds=list(range(args.base_seed, args.base_seed + args.runs)), source_hashes=hashes,
        git_commit=git.stdout.strip() if git.returncode == 0 else None,
        assumptions=base, objectives=OBJECTIVES, constraint=CONSTRAINT,
        workload='Clinical classes (alarm 10% MMPP, monitoring 60% periodic streams, analytics 30% Poisson); lambda = rho * total MIPS / E[L]; '
                 'uplink delay U[60,100] ms per task, independent of the VM; end-to-end deadlines; tasks indexed in cloud-arrival order.',
        objectives_definition='cost USD; norm_latency = mean over all tasks of (finish - generation) / relative deadline; energy kWh; '
                              'sla_violation = fraction of monitoring and analytics tasks missing their deadline.',
        constraint_definition='critical_misses = alarms missing their deadline; constrained dominance: fewer critical misses always wins, '
                              'otherwise Pareto dominance on the four objectives.',
        indicators='Computed once after the whole batch by analysis/indicators.py. Reference front per problem instance (setting and seed): '
                   'nondominated union of the final analytic archives of all algorithms on that workload, restricted to the instance minimum '
                   'critical-miss count m*; bounds = its ideal and nadir (bounds.json). Exact 4D HV, reference point 1.1 per objective, divided '
                   'by 1.1^4. Archives with more than m* critical misses get HV 0 and no IGD. Diagnostic only: one front per setting pooled over '
                   'seeds (hv_setting, igd_setting, *_setting files).',
        cost='USD: sum over used VMs of class hourly price x lease/3600, lease = [0, last task finish on that VM]; per-second billing; unused VMs cost 0.',
        energy='Per-VM class CloudSim PowerModelHostSimple(max_W, idle_W) over each used VM lease (u=1 busy, u=0 idle); kWh.',
        optimizer='Discrete research adaptations (MO_AOA/PSO steps reassign up to move_fraction*n tasks). Analytic FCFS evaluator for search '
                  'and for the archive (HV/IGD). Only the selected mapping is run in CloudSim; runs.csv metrics are its CloudSim values, '
                  'checked against analytic (1e-3 relative; SLA 0.1 pp; critical misses max(1, 0.1% of alarms)).',
        selection='Paper 3.7: fewest critical misses, then highest soft SLA, then lower normalized latency, energy, cost.',
        repair='Optimizers only: a task that would miss its deadline moves to its earliest-finish VM if strictly earlier. Late alarms always; '
               'other classes at most round(repair_fraction*n) per solution. r_bar = (capped + alarm repairs) / evaluations.',
        convergence=f'Archive snapshot at iteration 0, every hv_log_every iterations and at T, saved raw; HV/IGD under the same per-instance '
                    f'm*, bounds and front as the final archives. Stabilization: first checkpoint after which relative HV change <= {HV_EPS} '
                    f'for {HV_WINDOW} consecutive checkpoints. Reported only; no early stop.',
        timing='opt_runtime_s = search wall-clock; opt_cpu_s = search thread CPU; sim_wall_s = CloudSim run of the selected mapping.',
        initial_population='Shared seeded start: init_heuristics (default RR, SWRR, EFT) in that order, then uniform random mappings.',
        evaluator_agreement='Analytic vs CloudSim on 20 random mappings per setting (base seed), lambda-mixed uniform/MIPS-weighted sampling.',
        java_version=subprocess.run(['java', '-version'], capture_output=True, text=True).stderr)
    configs = {rho: out / f'config-rho{rho:.2f}.properties' for rho in args.utilizations}
    if args.resume:
        previous = json.loads((out / 'manifest.json').read_text())
        if previous != manifest:
            raise ValueError('Resume configuration/source mismatch; use original settings or a new batch')
    else:
        (out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        (out / 'experiment.properties').write_text(base)
        for rho, path in configs.items():
            path.write_text(config_for(base, rho))
        # One zip instead of a nested folder tree: keeps result paths short (Windows MAX_PATH) and tidy.
        with zipfile.ZipFile(out / 'source-snapshot.zip', 'w', zipfile.ZIP_DEFLATED) as snapshot:
            for p in sources:
                if p.is_file():
                    snapshot.write(p, (p.relative_to(root) if p.is_relative_to(root) else Path('external-config') / p.name).as_posix())
    rows, classpath = [], runtime_classpath(root)
    lock, completed = threading.Lock(), [0]
    total = len(args.utilizations) * len(args.tasks) * args.runs * len(args.algorithms)
    with (out / 'run-log.txt').open('a', encoding='utf-8') as log:
        log.write(f'Execution workers: {args.workers} (paired algorithm groups per setting/seed)\n')
        agreement = out / 'evaluator-agreement.txt'
        if not args.no_agreement and not agreement.exists():
            (out / 'agreement').mkdir(exist_ok=True)
            def agree(job):
                rho, tasks = job
                setting = setting_name(tasks, rho)
                p = subprocess.run(java(root, classpath, 'EvaluatorAgreement', tasks, 100, args.base_seed, out / 'agreement' / f'{setting}.csv', configs[rho], 20),
                                   capture_output=True, text=True, timeout=args.timeout)
                with lock:
                    log.write(f'\nevaluator-agreement {setting}\n' + p.stdout + p.stderr)
                    log.flush()
                if p.returncode:
                    raise RuntimeError(f'Evaluator agreement failed for {setting}. See {out / "run-log.txt"}')
                return [l for l in p.stdout.splitlines() if l.startswith('AGREEMENT')]
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                lines = [l for chunk in pool.map(agree, [(r, t) for r in args.utilizations for t in args.tasks]) for l in chunk]
            agreement.write_text('\n'.join(lines) + '\n')
            print(agreement.read_text(), end='', flush=True)

        def run_group(rho, tasks, seed):
            setting = setting_name(tasks, rho)
            run_dir = out / 'runs' / setting
            run_dir.mkdir(parents=True, exist_ok=True)
            collected = []
            for algorithm in args.algorithms:
                prefix = f'{algorithm}-t{tasks}-v100-s{seed}'
                raw = run_dir / f'{prefix}-raw.csv'
                if not args.resume or not raw.exists():
                    p = subprocess.run(java(root, classpath, 'HealthcareSimulation', tasks, 100, seed, run_dir, algorithm, configs[rho]),
                                       capture_output=True, text=True, timeout=args.timeout)
                    with lock:
                        log.write(f'\n{setting}/{prefix}\n' + p.stdout + p.stderr)
                        log.flush()
                    if p.returncode:
                        raise RuntimeError(f'Run failed: {setting}/{prefix}. See {out / "run-log.txt"}')
                row = read_csv(raw)[0]
                validate(run_dir, prefix, row)
                export_run(out, run_dir, setting, algorithm, seed, prefix)
                collected.append(row)
                with lock:
                    completed[0] += 1
                    print(f'PASS {completed[0]}/{total} {setting}/{prefix} norm_latency={float(row["norm_latency"]):.4f} '
                          f'soft_sla={float(row["sla"]):.2f} critical={row["critical_misses"]}/{row["alarms"]} archive={row["archive_size"]}', flush=True)
            return collected

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = [pool.submit(run_group, rho, tasks, seed) for rho in args.utilizations for tasks in args.tasks for seed in manifest['seeds']]
            for future in as_completed(jobs):
                rows += future.result()
        rows.sort(key=lambda r: (float(r['rho']), int(r['tasks']), int(r['seed']), args.algorithms.index(r['algorithm'])))
        finalize(out, rows, args.workers)
        write_heuristics(out)
        log.write(f'\nVERIFIED: {len(rows)} runs. Selected mappings simulated in CloudSim and checked (task/VM totals, mappings, deadlines, '
                  f'class metrics, energy, cost, timings); HV/IGD computed after the batch on per-instance reference fronts.\n')
    print(f'COMPLETE: {out.resolve()}', flush=True)


if __name__ == '__main__':
    main()
