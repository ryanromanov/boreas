"""`and` and `or` work out the right side only when the left does not settle the answer."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_fortran import run_bor
from boreas.cli import check_errors
from boreas.lexer import LangError

SAY = "function say(logical :: x) -> logical\n  println(\"said\", x)\n  return x\nend function\n"


def out(expr, decls=""):
    return run_bor(f"{SAY}program t\n{decls}\n  println({expr})\nend program\n")


class ShortCircuitTests(unittest.TestCase):
    def test_the_right_side_runs_only_when_it_matters(self):
        for expr, printed in (("false and say(true)", ["false"]), ("true or say(false)", ["true"]),
                              ("true and say(false)", ["said false", "false"]), ("false or say(true)", ["said true", "true"]),
                              ("false and say(true) or say(true)", ["said true", "true"])):
            with self.subTest(expr):
                self.assertEqual(out(expr), printed)

    def test_an_error_on_a_skipped_side_does_not_happen(self):
        self.assertEqual(out("n > 0 and 10 / n > 2", "  int :: n"), ["false"])
        self.assertEqual(out("present(k) and k > 2", "  int? :: k"), ["false"])
        with self.assertRaises(LangError):
            out("n == 0 and 10 / n > 2", "  int :: n")

    def test_an_array_on_either_side_is_element_by_element(self):
        mask = "  logical[2] :: m = [true, false]"
        self.assertEqual(out("false and m, true or m, m and false", mask), ["[false, false] [true, true] [false, false]"])
        self.assertEqual(out("m and say(true)", mask), ["said true", "[true, false]"])

    def test_constants_and_field_defaults(self):
        src = ("record r\n  logical :: ok = true or 1 / 0 > 0\nend record\nprogram t\n  const int :: z = 0\n"
               "  const logical :: c = z > 0 and 1 / z > 0\n  const logical[2] :: m = false and [true, 1 > 0]\n  r :: x\n  println(c, m, x.ok)\nend program\n")
        self.assertEqual(run_bor(src), ["false [false, false] true"])

    def test_a_mistake_of_type_on_the_right_is_still_found(self):
        errors = check_errors("program t\n  println(false and 3)\nend program\n")
        self.assertEqual([m for _, _, m, _ in errors], ["condition must be logical, got int"])


if __name__ == "__main__":
    unittest.main()
