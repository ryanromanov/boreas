"""`boreas check FILE [--json]`: parse and link without running."""
import json, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors, check_source

ROOT = os.path.join(os.path.dirname(__file__), "..")
GOOD = 'program t\n  println("hi")\nend program\n'


def check(src, *flags):
    with tempfile.NamedTemporaryFile("w", suffix=".bor", delete=False) as f:
        f.write(src)
    try:
        p = subprocess.run([sys.executable, "-m", "boreas", "check", f.name, *flags],
                           capture_output=True, text=True, cwd=ROOT, stdin=subprocess.DEVNULL)
    finally:
        os.unlink(f.name)
    return p, f.name


class CheckTests(unittest.TestCase):
    def test_clean_file_exits_0_and_is_silent(self):
        p, _ = check(GOOD)
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_does_not_run_the_program(self):
        p, _ = check('program t\n  println("ran")\nend program\n')
        self.assertNotIn("ran", p.stdout)

    def test_parse_error_has_line_and_column(self):
        p, name = check("program t\n  int :: i = 1\n  println(i +)\nend program\n")
        self.assertEqual(p.returncode, 1)
        self.assertTrue(p.stdout.startswith(f"{name}:3:14: expected an expression"), p.stdout)

    def test_lexer_error_has_column(self):
        p, name = check("program t\n  integer :: i = 1 $\nend program\n")
        self.assertTrue(p.stdout.startswith(f"{name}:2:20: unexpected character"), p.stdout)

    def test_link_time_error_is_reported(self):
        p, name = check("record r\n  int :: a\n  int :: a\nend record\n" + GOOD)
        self.assertEqual(p.returncode, 1)
        self.assertIn("has two fields called 'a'", p.stdout)

    def test_error_without_a_column_falls_back_to_column_1(self):
        p, name = check("function f()\nend function\n")
        self.assertEqual(p.returncode, 1)
        self.assertRegex(p.stdout, r":\d+:\d+: ")

    def test_json(self):
        p, name = check("program t\n  println(1 +)\nend program\n", "--json")
        self.assertEqual(p.returncode, 1)
        d = json.loads(p.stdout)
        self.assertEqual(d["file"], name)
        self.assertEqual((d["errors"][0]["line"], d["errors"][0]["col"]), (2, 14))
        p, _ = check(GOOD, "--json")
        self.assertEqual((p.returncode, json.loads(p.stdout)["errors"]), (0, []))

    def test_missing_file_and_bad_usage(self):
        p = subprocess.run([sys.executable, "-m", "boreas", "check", "/nonexistent.bor"],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 1)
        self.assertIn("error:", p.stderr)
        p = subprocess.run([sys.executable, "-m", "boreas", "check"], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 1)
        self.assertIn("usage", p.stderr)

    def test_check_errors(self):
        self.assertEqual(check_errors(GOOD), [])
        ((line, col, _, _),) = check_errors("program t\n  println(1 +)\nend program\n")
        self.assertEqual((line, col), (2, 14))


def unused(body, before=""):
    """The names warned about in a program with this body."""
    errors, warnings = check_source(before + "program t\n" + body + "\nend program\n")
    assert not errors, errors
    return [m.split("'")[1] for _, _, m, _ in warnings]


BOX = "record box\n  int :: n\n  int[3] :: v\nend record\n"
PAIR = "function pair() -> (int, int)\n  return 1, 2\nend function\n"
SET = "subroutine set(out int :: n)\n  @n = 1\nend subroutine\n"


class UnusedVariableTests(unittest.TestCase):
    def test_a_warning_is_printed_and_the_exit_status_stays_0(self):
        p, name = check("program t\n  int :: total = 1\nend program\n")
        self.assertEqual((p.returncode, p.stdout), (0, f"{name}:2:10: warning: 'total' is never used\n"))

    def test_with_an_error_both_are_printed_by_line_and_the_exit_status_is_1(self):
        p, name = check("program t\n  int :: a\n  int :: b = nope\n  int[2] :: c\nend program\n")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout.splitlines(), [
            f"{name}:2:10: warning: 'a' is never used", f"{name}:3:10: warning: 'b' is never used",
            f"{name}:3:14: 'nope' is not declared", f"{name}:4:13: warning: 'c' is never used"])

    def test_json_lists_warnings_apart_from_errors(self):
        p, _ = check("program t\n  map[string, int] :: m\nend program\n", "--json")
        d = json.loads(p.stdout)
        self.assertEqual((p.returncode, d["errors"]), (0, []))
        self.assertEqual(d["warnings"], [{"line": 2, "col": 23, "message": "'m' is never used"}])

    def test_running_does_not_show_it(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.bor")
            with open(path, "w") as f:
                f.write('program t\n  int :: x = 1\n  println("hi")\nend program\n')
            p = subprocess.run([sys.executable, "-m", "boreas", path], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "hi\n", ""))

    def test_storing_is_not_a_use(self):
        for body in ("int :: x\nx = 1", "int[3] :: x\nx[1] = 2", "int[3] :: x\nx[1:2] = 2", "box :: x\nx.n = 1",
                     "box :: x\nx.v[2] = 1", 'map[string, int] :: x\nx["a"] = 1',
                     "allocatable int[] :: x\nallocate x[3]\ndeallocate x",
                     "int[3] :: x\nwhere [true, false, true] then\nx = 1\nend where"):
            with self.subTest(body):
                self.assertEqual(unused(body, BOX), ["x"])
        self.assertEqual(unused("int :: a\nint :: b\n(a, b) = pair()\nprintln(a)", PAIR), ["b"])

    def test_uses(self):
        for body in ("int :: x = 1\nprintln(x)", "int :: x = 1\nx = x + 1", "int[3] :: x = 1\nprintln(x[1])",
                     "int :: x\ndo x = 1, 3\nprintln(1)\nend do", "int :: x\ndo x in {1, 2}\nprintln(1)\nend do",
                     "int :: x = 1\nint[3] :: y\ny[x] = 1\nprintln(y)",
                     "int :: x = 1\nbox :: y\ny.v[x] = 1\nprintln(y.n)",
                     "int :: x\ncall set(@x)", "set[int] :: x\ncall add(@x, 1)",
                     "int :: x = 1\nif false then\nprintln(x)\nend if",
                     "allocatable int[] :: x\nprintln(allocated(x))"):
            with self.subTest(body):
                self.assertEqual(unused(body, BOX + SET), [])

    def test_parameters_constants_and_module_variables_are_left_out(self):
        self.assertEqual(unused("const int :: k = 1\nprintln(f(1))",
                                "module m\n  int :: count = 0\nend module\n"
                                "function f(int :: n) -> int\n  return 1\nend function\n"), [])

    def test_each_procedure_is_looked_at_by_itself(self):
        lib = ("module m\n  public subroutine s()\n    int :: a\n  end subroutine\nend module\n"
               "record r\n  int :: n\n  function g(self) -> int\n    int :: b\n    return self.n\n  end function\nend record\n"
               "subroutine top()\n  int :: c\nend subroutine\n")
        self.assertEqual(unused("int :: a = 1\nint :: b = 1\nint :: c = 1\nprintln(a, b, c)", lib), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
