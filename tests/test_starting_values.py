"""The starting values of module variables that call a function, or ask about the world, are worked out when the program starts:
the compiled program and the interpreter agree, and neither building nor checking runs them."""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import boreas, same_as_interpreter, same_or_missing, same_or_rejected

STATE = '''module st
  public record pt
    int :: x = 1
    string :: n = "n"
  end record
  public interface shp
    function area(self) -> int
  end interface
  public record sq is shp
    int :: s = 2
    function area(self) -> int
      return self.s * self.s
    end function
  end record
  public function f(in int :: n) -> int
    println("in f", n)
    return n * 2
  end function
  public function squares(in int :: n) -> int[]
    return [k * k do k = 1, n]
  end function
  public function make(in int :: n) -> pt
    return pt(n, "made")
  end function
  public function loud(in string :: a) -> string
    return a + "!"
  end function
  public function table() -> map[string, int]
    map[string, int] :: m
    m["a"] = 3
    return m
  end function
  public function maybe(in int :: n) -> int?
    if n > 1 then
      return n
    end if
    return null
  end function
  public function over(in int :: n) -> int
    return 10 / n
  end function
'''
USES_G = '''  public function uses_g() -> int
    return g + 1
  end function
'''


def program(decls, use, *lines):
    return (STATE + (USES_G if "uses_g" in str(decls) else "") + "".join(f"  public {d}\n" for d in decls) + f"end module\nprogram t\n  use st: {use}\n" + "".join(f"  {x}\n" for x in lines) + "end program\n")


class StartingValueTests(unittest.TestCase):
    def out(self, *args):
        r = same_as_interpreter(self, program(*args))
        return r.stdout + r.stderr

    def test_values_of_every_type(self):
        for decls, use, lines, out in (
                (["int :: g = f(2)"], "g", ["println(g)", "@g = 7", "println(g)"], "in f 2\n4\n7\n"),
                (["const int :: g = f(1)"], "g", ["int[g] :: a = 1", "println(g, a)"], "in f 1\n2 [1, 1]\n"),
                (["int :: g = f(2)", "int :: h = g + 1", "const real :: k = h * 0.5"], "h, k", ["println(h, k)"], "in f 2\n5 2.5\n"),
                (["int[3] :: g = squares(3)"], "g", ["@g[2] = 9", "println(g, sum(g))"], "[1, 9, 9] 19\n"),
                (["int[f(1)] :: g = 5"], "g", ["println(g)"], "in f 1\n[5, 5]\n"),
                (["int[2, 2] :: g = reshape(squares(4), [2, 2])"], "g", ["println(g)"], "[[1, 9], [4, 16]]\n"),
                (["int[2] :: g = f(4)"], "g", ["println(g)"], "in f 4\n[8, 8]\n"),
                (["pt :: g = make(3)"], "g, pt", ["@g.x = 4", "println(g)"], "pt(x=4, n=made)\n"),
                (["pt[2] :: g = [make(3), pt(1)]"], "g, pt", ["println(g)"], "[pt(x=3, n=made), pt(x=1, n=n)]\n"),
                (["pt? :: g = make(2)"], "g, pt", ["println(g)"], "pt(x=2, n=made)\n"),
                (["shp :: g = sq(f(1))"], "g, shp, sq", ["println(g.area())", "@g = sq(1)", "println(g.area())"], "in f 1\n4\n1\n"),
                (["shp[2] :: g = [sq(f(1)), sq(1)]"], "g, shp, sq", ["println(g[1].area())"], "in f 1\n4\n"),
                (["sq :: q = sq(3)", "int :: g = q.area()"], "g", ["println(g)"], "9\n"),
                (['string :: g = loud("hey")'], "g", ["@g = g + g", "println(g)"], "hey!hey!\n"),
                (['string[2] :: g = [loud("a"), "b"]'], "g", ["println(g)"], "[a!, b]\n"),
                (["map[string, int] :: g = table()"], "g", ['@g["b"] = 1', "println(g)"], "{a: 3, b: 1}\n"),
                (['map[string, set[int]] :: g = {"a": {f(1)}}'], "g", ["println(g)"], "in f 1\n{a: {2}}\n"),
                (["int? :: g = maybe(1)", "int? :: h = maybe(4)"], "g, h", ["println(g, h)"], "null 4\n"),
                (["complex :: g = cmplx(real(f(1)), 1.0)"], "g", ["println(g)"], "in f 1\n(2.0, 1.0)\n"),
                (["real32 :: g = f(1)", "int8 :: h = int8(f(3))"], "g, h", ["println(g, h)"], "in f 1\nin f 3\n2.0 6\n"),
                (['file? :: g = try_open("no such file", "read")'], "g", ["println(present(g))"], "false\n"),
                (["int :: g = f(2)"], "f", ['println("not used")'], "in f 2\nnot used\n"),
                (["int :: h = uses_g()", "int :: g = 4"], "h", ["println(h)"], "5\n")):
            with self.subTest(decls):
                self.assertEqual(self.out(decls, use, *lines), out)

    def test_the_program_that_runs_is_asked_not_the_build(self):
        src = program(["int :: g = argument_count()", "string :: a = argument(2)", "string? :: b = read_line()", 'logical :: c = exists("here.txt")'],
                      "g, a, b, c", "println(g, a, b, c)")
        with tempfile.TemporaryDirectory() as d:
            path, exe = os.path.join(d, "p.bor"), os.path.join(d, "p")
            with open(path, "w") as f:
                f.write(src)
            built = boreas("build", path, "-o", exe)
            self.assertEqual(built.returncode, 0, built.stderr)
            open(os.path.join(d, "here.txt"), "w").close()
            env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            for cmd in ([exe], [sys.executable, "-m", "boreas", path]):
                r = subprocess.run([*cmd, "x", "y"], input="typed\n", capture_output=True, text=True, cwd=d, env=env)
                self.assertEqual((r.stdout, r.stderr), ("2 y typed true\n", ""))

    def test_a_failure_stops_the_program_when_it_starts(self):
        for decl, message in (("int :: g = over(0)", "integer division by zero"), ("int8 :: g = int8(f(300))", "600 does not fit in int8"),
                              ("int[4] :: g = squares(3)", "initializer has shape (3), 'g' has shape (4)")):
            with self.subTest(decl):
                src = program([decl], "g", 'println("never")')
                self.assertEqual(check_errors(src), [])
                r = same_as_interpreter(self, src)
                self.assertEqual(r.returncode, 1)
                self.assertIn(message, r.stderr)
                self.assertNotIn("never", r.stdout)

    def test_mistakes_are_reported_before_anything_runs(self):
        for decls, message in ((["int :: g = f(zz)"], "'zz' is not declared"), (['int :: g = loud("a")'], "cannot assign string to int"),
                               (["int :: g = 1.5 * f(1)"], "cannot assign real to int"), (["int :: g = maybe(1)"], "may be missing (null)"),
                               (["int :: h = uses_g()", "int :: g = f(2)"], "the starting value of 'h' calls uses_g, which uses 'g'"),
                               (["int :: g = uses_g()"], "the starting value of 'g' calls uses_g, which uses 'g'")):
            with self.subTest(decls):
                r = (same_or_missing if "missing" in message else same_or_rejected)(self, program(["int :: first = f(1)", *decls], "g", "println(g)"))
                self.assertEqual(r.stdout, "")
                self.assertIn(message, r.stderr)


if __name__ == "__main__":
    unittest.main()
