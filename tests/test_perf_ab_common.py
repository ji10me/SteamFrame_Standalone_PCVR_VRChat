"""Tests for tools/perf_ab_common.py: the two rules the benches rely on."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from perf_ab_common import BenchLock, Refused, rotation


class CommonTest(unittest.TestCase):
    def test_every_item_takes_every_position_over_as_many_rounds_as_items(self):
        items = ['baseline', 'a', 'b']
        positions = {item: set() for item in items}
        for round_index in range(len(items)):
            for position, item in enumerate(rotation(items, round_index)):
                positions[item].add(position)
        self.assertTrue(all(places == {0, 1, 2} for places in positions.values()))

    def test_a_second_bench_is_refused_while_one_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / 'bench.lock'
            with BenchLock(lock):
                with self.assertRaises(Refused):
                    with BenchLock(lock):
                        pass
            with BenchLock(lock):  # free again once the first bench ended
                pass


if __name__ == '__main__':
    unittest.main()
