import math
import os
import shutil
import tempfile
import unittest
from pareto import hypervolume, igd, nondominated, normalize
import indicators


class ParetoChecks(unittest.TestCase):
    def test_known_union(self):
        self.assertAlmostEqual(hypervolume([(0.2, 0.8), (0.8, 0.2)], (1, 1)), .28)
        self.assertAlmostEqual(hypervolume([(0.2, 0.8, 0, 0), (0.8, 0.2, 0, 0)], (1, 1, 1, 1)), .28)

    def test_dominated_duplicates_and_boundaries(self):
        self.assertEqual(nondominated([(0, 0), (0, 0), (1, 1)]), [(0, 0)])
        self.assertEqual(hypervolume([(2, 2)], (1, 1)), 0)
        self.assertEqual(hypervolume([(0, 0, 0, 0)], (1, 1, 1, 1)), 1)

    def test_igd(self):
        self.assertEqual(igd([(0, 0)], [(0, 0), (3, 4)]), 2.5)
        self.assertEqual(igd([(0, 0), (1, 1)], [(0, 0), (1, 1)]), 0)

    def test_shared_scaling(self):
        fronts, _, _ = normalize([[(1, 10, 1, 0)], [(2, 20, 1, 0)]])
        self.assertEqual(fronts, [[(0, 0, 0, 0)], [(1, 1, 0, 0)]])


class IndicatorChecks(unittest.TestCase):
    """Normalized HV as used for the paper (indicators.py): reference point 1.1 per objective, divided by 1.1^4."""

    def test_ideal_point_gives_one(self):
        self.assertAlmostEqual(indicators.hv([(0.0, 0.0, 0.0, 0.0)]), 1.0, places=12)

    def test_nadir_point_gives_corner_box(self):
        self.assertAlmostEqual(indicators.hv([(1.0, 1.0, 1.0, 1.0)]), (0.1 / 1.1) ** 4, places=15)
        self.assertAlmostEqual(indicators.hv([(1.0, 1.0, 1.0, 1.0)]), 6.83013455e-05, places=12)

    def test_beyond_reference_and_constant_axis(self):
        self.assertEqual(indicators.hv([(1.2, 0, 0, 0)]), 0.0)
        lo, hi, rng = indicators.bounds([(5, 1, 2, 0), (7, 3, 2, 0)])
        self.assertEqual((lo, hi, rng), ([5, 1, 2, 0], [7, 3, 2, 0], [2, 2, 1.0, 1.0]))
        self.assertEqual(indicators.norm([(7, 1, 2, 0)], lo, rng), [(1.0, 0.0, 0.0, 0.0)])

    def test_batch_reference_front_and_upper_bound(self):
        """Bounds come from the union of every algorithm and seed in a setting, settings stay separate,
        no run exceeds the reference-front HV, and snapshots use the same bounds as final archives."""
        header = 'cost,latency_ms,energy_kwh,sla_violation\n'
        runs = {('S', 'A', 1): [(1, 4, 1, 0)], ('S', 'A', 2): [(2, 3, 1, 0)],
                ('S', 'B', 1): [(1, 4, 1, 0), (4, 1, 1, 0)], ('S', 'B', 2): [(3, 2, 1, 0)],
                ('T', 'A', 1): [(10, 10, 10, 0.5)], ('T', 'B', 1): [(20, 20, 20, 0.0)]}
        batch = tempfile.mkdtemp()
        try:
            for (setting, alg, seed), points in runs.items():
                folder = os.path.join(batch, 'archives', setting, alg)
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, f'seed_{seed}.csv'), 'w') as f:
                    f.write(header + ''.join(','.join(map(str, p)) + '\n' for p in points))
            snap = os.path.join(batch, 'snapshots', 'S', 'A')  # old header (latency_ms, no constraint) still loads
            os.makedirs(snap)
            with open(os.path.join(snap, 'seed_1_it0.csv'), 'w') as f:
                f.write(header + '4,4,1,0\n')  # nadir of setting S -> corner box only
            rows, conv, bounds = indicators.main(batch, 'setting', workers=1)
            # Primary scope: one front per setting and seed; the per-setting result above is the diagnostic.
            _, _, per_instance = indicators.main(batch, 'instance', workers=1)
            self.assertEqual(sorted(per_instance), ['S/seed_1', 'S/seed_2', 'T/seed_1'])
            self.assertEqual(per_instance['S/seed_2']['ideal'], [2, 2, 1, 0])  # seed 2 alone: (2,3,1,0), (3,2,1,0)
            self.assertTrue(os.path.exists(os.path.join(batch, 'bounds.json')))
            self.assertTrue(os.path.exists(os.path.join(batch, 'bounds_setting.json')))
            self.assertEqual(bounds['S']['ideal'], [1, 1, 1, 0])
            self.assertEqual(bounds['S']['nadir'], [4, 4, 1, 0])
            self.assertEqual(bounds['S']['front_size'], 4)
            values = {(r[0], r[1], r[2]): (float(r[3]), float(r[4])) for r in rows}
            for key, (h, _) in values.items():
                self.assertLessEqual(h, bounds[key[0]]['reference_front_hv'] + 1e-12)
            # Setting T: (10,10,10,0.5) and (20,20,20,0) trade off on sla; both are on the front.
            self.assertEqual(bounds['T']['front_size'], 2)
            # Snapshot (4,4,1,0) normalizes to (1,1,0,0) under S's bounds: box 0.1*0.1*1.1*1.1 / 1.1^4.
            self.assertAlmostEqual(float(conv[0][4]), (0.1 / 1.1) ** 2, places=12)
        finally:
            shutil.rmtree(batch)

    def test_critical_misses_have_priority(self):
        """Constraint rule: the reference front uses only points at the instance's minimum critical-miss count;
        a run with more misses gets HV 0 and no IGD even if its objectives are better."""
        header = 'cost,norm_latency,energy_kwh,sla_violation,critical_misses\n'
        runs = {'A': [(5, 5, 5, 0, 0), (6, 4, 5, 0, 0)],   # feasible-best (0 misses)
                'B': [(1, 1, 1, 0, 2)]}                     # better objectives, 2 critical misses
        batch = tempfile.mkdtemp()
        try:
            for alg, points in runs.items():
                folder = os.path.join(batch, 'archives', 'S', alg)
                os.makedirs(folder)
                with open(os.path.join(folder, 'seed_1.csv'), 'w') as f:
                    f.write(header + ''.join(','.join(map(str, p)) + '\n' for p in points))
            rows, _, bounds = indicators.main(batch, 'instance', workers=1)
            b = bounds['S/seed_1']
            self.assertEqual((b['min_critical_misses'], b['front_size'], b['ideal'][:2]), (0, 2, [5, 4]))
            result = {r[1]: r for r in rows}
            self.assertEqual((float(result['B'][3]), result['B'][4], result['B'][6], result['B'][7]), (0.0, '', 2, 0))
            self.assertGreater(float(result['A'][3]), 0)
            self.assertEqual((float(result['A'][4]), result['A'][7]), (0.0, 1))  # A is the whole front: IGD 0
        finally:
            shutil.rmtree(batch)


if __name__ == '__main__':
    unittest.main()
