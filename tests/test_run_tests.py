"""tools/run_tests.py --part K/N: the parts together are the whole suite, each test once."""
import argparse
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))

import run_tests


class Parts(unittest.TestCase):
    def test_every_test_is_in_one_part(self):
        work = run_tests.units(set())
        every = sorted(t for ids in work for t in ids)
        self.assertGreater(len(every), 2000)
        for count in (1, 2, 3, 5):
            parts = [run_tests.part_of(work, (k, count)) for k in range(1, count + 1)]
            self.assertEqual(sorted(t for p in parts for ids in p for t in ids), every)
            sizes = [len(p) for p in parts]
            self.assertLessEqual(max(sizes) - min(sizes), 1)

    def test_the_order_is_the_same_each_time(self):
        self.assertEqual(run_tests.units(set()), run_tests.units(set()))        # (each machine works out its own part)

    def test_what_a_part_looks_like(self):
        self.assertEqual(run_tests.part("2/3"), (2, 3))
        for text in ("0/3", "4/3", "3", "1/0", "a/b", "-1/3"):
            with self.assertRaises(argparse.ArgumentTypeError):
                run_tests.part(text)


if __name__ == "__main__":
    unittest.main()
