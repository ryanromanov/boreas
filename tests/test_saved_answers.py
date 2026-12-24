"""The rule for comparing a program's output with what was saved from the interpreter (tests/saved.py)."""
import unittest
from saved import same_output


class SavedOutputTests(unittest.TestCase):
    def test_only_maths_functions_on_another_system_may_differ_in_the_last_digits(self):
        for source, got, want, system, same in (
                ("println(sin(x))", "0.8414709848078965", "0.8414709848078964", "linux", True),
                ("println(sin(x))", "0.8414709848078965", "0.8414709848078964", "darwin", False),
                ("println(sin(x))", "0.8414709848", "0.8414709848078964", "linux", False),
                ("println(sin(x))", "[0.1, 0.2]", "[0.1]", "linux", False),
                ("println(sin(x), n)", "0.5 3", "0.5 4", "linux", False),
                ("println(x / 3.0)", "0.33333333333333337", "0.3333333333333333", "linux", False),
                ("println(x / 3.0)", "0.3333333333333333", "0.3333333333333333", "linux", True)):
            with self.subTest(source, got=got, system=system):
                self.assertEqual(same_output(source, got, want, system), same)


if __name__ == "__main__":
    unittest.main()
