"""Tests for tools/perf_ab_summary.py: result storage and report statistics."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from perf_ab_common import PerfAbError  # noqa: E402
from perf_ab_summary import (  # noqa: E402
    Results, build_report, load_results, render_markdown, render_text, sign_test_p_value,
)

def _run(rnd, variant, metrics, series='', valid=True, problems=None):
    return {'round': rnd, 'slot': 1, 'variant': variant, 'series': series,
            'valid': valid, 'metrics': metrics, 'problems': problems or []}

def _results(runs, variants=None, **meta):
    if variants is None:
        variants = list(dict.fromkeys(r['variant'] for r in runs))
    m = {'kind': 'micro', 'variants': [{'name': n} for n in variants]}
    m.update(meta)
    return Results(directory=Path('/fake'), meta=m, runs=list(runs))


class SignTestExactness(unittest.TestCase):
    """sign_test_p_value must match hand-computed exact binomial values."""

    def test_all_same_direction_six_trials(self):
        # P(X<=0|n=6,p=0.5)=1/64; two-sided=2/64
        self.assertAlmostEqual(sign_test_p_value(6, 0), 2 / 64)

    def test_five_one_split(self):
        # P(X<=1|n=6)=(1+6)/64=7/64; two-sided=14/64
        self.assertAlmostEqual(sign_test_p_value(5, 1), 14 / 64)

    def test_tie(self):
        # 3-3: min(1, 2*42/64) = 1.0
        self.assertAlmostEqual(sign_test_p_value(3, 3), 1.0)

    def test_no_trials(self):
        self.assertIsNone(sign_test_p_value(0, 0))

    def test_one_trial(self):
        self.assertAlmostEqual(sign_test_p_value(1, 0), 1.0)


class PairedVsMedianChange(unittest.TestCase):
    """paired Δ% and Δ% median can diverge when per-round distributions are asymmetric."""

    def test_differ(self):
        # baseline: [100, 200] → median 150; candidate: [120, 190] → median 155
        # Δ% median: (155-150)/150*100 ≈ 3.33
        # per-round Δ%: 20%, −5% → paired = median = 7.5%
        runs = [_run(1, 'baseline', {'seconds': 100}), _run(1, 'cand', {'seconds': 120}),
                _run(2, 'baseline', {'seconds': 200}), _run(2, 'cand', {'seconds': 190})]
        c = build_report(_results(runs)).comparisons['cand'][0]
        self.assertAlmostEqual(c.delta_percent, 100 * (155 - 150) / 150, places=3)
        self.assertAlmostEqual(c.paired_delta_percent, 7.5, places=3)
        self.assertNotAlmostEqual(c.delta_percent, c.paired_delta_percent, places=1)


class InvalidRunsNeverCounted(unittest.TestCase):
    """Invalid runs must not appear in any median or comparison."""

    def test_excluded_from_pairs(self):
        runs = [_run(1, 'baseline', {'seconds': 10.0}),
                _run(1, 'cand', {'seconds': 12.0}),
                _run(2, 'baseline', {'seconds': 10.0}, valid=False, problems=['busy-core']),
                _run(2, 'cand', {'seconds': 11.0})]
        report = build_report(_results(runs))
        self.assertEqual(report.comparisons['cand'][0].pairs, 1)
        self.assertEqual(report.valid_runs['baseline'], 1)
        self.assertEqual(len(report.invalid), 1)

    def test_listed_in_text(self):
        runs = [_run(1, 'baseline', {'seconds': 10.0}),
                _run(1, 'cand', {'seconds': 12.0}, valid=False, problems=['wrong-result'])]
        text = render_text(build_report(_results(runs)))
        self.assertIn('wrong-result', text)
        self.assertIn('Excluded', text)


class DirectionOfBetter(unittest.TestCase):
    """Lower-is-better and higher-is-better both count the right direction."""

    def _cmp(self, metric, bv, cv):
        runs = [_run(1, 'baseline', {metric: bv}), _run(1, 'cand', {metric: cv})]
        return build_report(_results(runs)).comparisons['cand'][0]

    def test_lower_is_better_wins(self):
        self.assertEqual(self._cmp('load_s', 100.0, 80.0).better_rounds, 1)

    def test_lower_is_better_loses(self):
        self.assertEqual(self._cmp('load_s', 80.0, 100.0).better_rounds, 0)

    def test_higher_is_better_wins(self):
        self.assertEqual(self._cmp('frames_per_s', 60.0, 90.0).better_rounds, 1)

    def test_no_direction_no_count(self):
        c = self._cmp('game_cores_busy', 2.0, 3.0)
        self.assertIsNone(c.better_rounds)
        self.assertIsNone(c.p_value)


class OneVariantOnly(unittest.TestCase):
    """A result with only the baseline still renders without crashing."""

    def test_baseline_only(self):
        runs = [_run(1, 'baseline', {'seconds': 5.0}),
                _run(2, 'baseline', {'seconds': 6.0})]
        report = build_report(_results(runs))
        self.assertEqual(report.comparisons, {})
        self.assertIn('baseline', render_text(report))
        self.assertNotIn(' vs ', render_text(report))
        self.assertIn('**baseline**', render_markdown(report))


class BaselineWithoutValidRuns(unittest.TestCase):
    """When the baseline has only invalid runs the report does not crash."""

    def test_no_crash(self):
        runs = [_run(1, 'baseline', {'seconds': 5.0}, valid=False, problems=['busy-core']),
                _run(1, 'cand', {'seconds': 6.0})]
        report = build_report(_results(runs))
        self.assertEqual(report.valid_runs['baseline'], 0)
        self.assertIn('Excluded', render_text(report))
        self.assertIn('Excluded', render_markdown(report))


class DamagedRunsJsonl(unittest.TestCase):
    """A broken line in runs.jsonl raises PerfAbError naming the file."""

    def test_bad_line(self):
        d = Path(tempfile.mkdtemp(dir=os.environ.get('TMPDIR', '/tmp'))) / 'r'
        d.mkdir(parents=True)
        (d / 'meta.json').write_text('{"kind":"micro"}')
        (d / 'runs.jsonl').write_text('{"round":1}\n{BROKEN\n')
        with self.assertRaises(PerfAbError) as ctx:
            load_results(d)
        self.assertIn('runs.jsonl', str(ctx.exception))
        self.assertIn('damaged', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
