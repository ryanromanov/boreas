"""A value given to a narrower parameter is converted by name (`int8(n)`) however the procedure is called: by its name, as a record's
or an interface's function, or through a procedure parameter."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from boreas.parser import parse
from test_compile import boreas, same_as_interpreter

SOURCE = """interface tk
  function f(self, int8 :: k) -> int
  function m(self, map[int8, int8] :: x) -> int
  function r(self, real32 :: x) -> real32
  subroutine p(self, int8 :: k)
end interface
record rec
  int :: z = 0
  function f(self, int8 :: k) -> int
    return k
  end function
  function m(self, map[int8, int8] :: x) -> int
    return size(x)
  end function
  function r(self, real32 :: x) -> real32
    return x
  end function
  subroutine p(self, int8 :: k)
    println("p", k)
  end subroutine
  function again(self, int :: n) -> int
    return self.f(SELF)
  end function
  function two(self, int8 :: k) -> (int, int)
    return k, 1
  end function
end record
record outer
  rec :: inner
end record
function g(int8 :: k) -> int
  return k
end function
function gm(map[int8, int8] :: x) -> int
  return size(x)
end function
subroutine gs(int8 :: k)
  println("gs", k)
end subroutine
subroutine through(function(int8) -> int :: h, function(map[int8, int8]) -> int :: hm, subroutine(int8) :: hs)
  VARS
  INSIDE
end subroutine
program t
  rec :: a
  tk :: b = rec(1)
  int :: c
  int :: d
  rec[2] :: rs
  outer :: ot
  VARS
  MAIN
  call through(g, gm, gs)
end program
"""
VARS = "int :: n = 5\n  int8 :: i = 4\n  real :: x = 0.5\n  int? :: o = 6\n  int[2] :: v = 5\n  int8[2] :: vi = 7\n  real[2] :: w = 0.5"


def program(main="", inside="", own="3"):
    return SOURCE.replace("SELF", own).replace("VARS", VARS).replace("INSIDE", inside).replace("MAIN", main)


class NarrowingCalls(unittest.TestCase):
    def refused(self, message, **where):
        errors = check_errors(program(**where))
        self.assertTrue(any(message in str(e) for e in errors), f"{where}: {errors}")

    def test_records_and_interfaces(self):
        convert = "argument 'k': cannot assign int to int8 without a conversion: write int8(n)"
        for on in "ab":
            with self.subTest(on):
                self.refused(convert, main=f"println({on}.f(n))")
                self.refused(convert, main=f"call {on}.p(n)")
                self.refused("write real32(x)", main=f"println({on}.r(x))")
                self.refused("argument 'x': the map literal has int8 keys, got int: write int8(n)", main=f"println({on}.m({{n: 1}}))")
                self.refused("argument 'x': a value of the map literal: cannot assign int to int8", main=f"println({on}.m({{1: n}}))")
                self.refused("write int8(o)", main=f"if present(o) then\nprintln({on}.f(o))\nend if")
                self.refused("cannot assign string to int8", main=f'println({on}.f("x"))')
        for use in ("(c, d) = a.two(n)", "println(rs[1].f(n))", "call rs[1].p(n)", "println(ot.inner.f(n))",
                    "if b is rec as e then\nprintln(e.f(n))\nend if"):
            with self.subTest(use):
                self.refused(convert, main=use)
        self.refused(convert, own="n")

    def test_an_array_given_to_a_subroutine_is_not_told_to_convert(self):
        """A subroutine never runs once per element, so the mistake is the array itself, not its kind."""
        for where in ({"main": "call gs(v)"}, {"main": "call a.p(v)"}, {"main": "call b.p(v)"}, {"inside": "call hs(v)"}):
            with self.subTest(where):
                (error,) = check_errors(program(**where))
                self.assertRegex(error[2], "is an array: declare it as|takes a single int8, not an array")

    def test_a_map_given_to_a_procedure_parameter_is_declined_not_a_crash(self):
        source = "function t1(function(int) -> int :: h) -> int\n  map[int, int] :: q\n  return h(q)\nend function\n" \
                 "function g(int :: k) -> int\n  return k\nend function\nprogram t\n  println(t1(g))\nend program\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.bor")
            with open(path, "w") as f:
                f.write(source)
            built = boreas("emit-c", path)
        self.assertNotEqual(built.returncode, 0)
        self.assertIn("not supported by the compiler yet", built.stderr)

    def test_procedure_parameters(self):
        convert = "argument 1 of '%s': cannot assign int to int8 without a conversion: write int8(n)"
        self.refused(convert % "h", inside="println(h(n))")
        self.refused(convert % "hs", inside="call hs(n)")
        self.refused("argument 1 of 'hm': the map literal has int8 keys, got int: write int8(n)", inside="println(hm({n: 1}))")

    def test_a_function_run_once_per_element(self):
        for call in ("g(v)", "a.f(v)", "b.f(v)"):
            with self.subTest(call):
                self.refused("argument 'k': cannot assign int to int8 without a conversion: write int8(v)", main=f"println({call})")
        self.refused("argument 1 of 'h': cannot assign int to int8", inside="println(h(v))")
        self.refused("write real32(w)", main="println(a.r(w))")
        same_as_interpreter(self, program(main="""println(g(int8(v)), g(vi), g(int8(3)))
  println(sum(g(vi)))"""))

    def test_what_needs_no_conversion(self):
        same_as_interpreter(self, program(
            main="""println(a.f(3), b.f(3), a.f(i), b.f(i), a.f(int8(n)), b.f(1 + 2), a.r(0.5), b.r(n))
  println(a.m({1: 2, i: i}), b.m({1: 2}))
  call a.p(3)
  call b.p(i)
  (c, d) = a.two(7)
  println(c, d)""",
            inside="""println(h(3), h(i), h(int8(n)), hm({1: 1, i: 2}))
  call hs(3)"""))

    def test_a_number_that_does_not_fit_still_stops_when_it_runs(self):
        for on in "ab":
            same_as_interpreter(self, program(main=f"println({on}.f(300))"))

    def test_convert_writes_the_conversion(self):
        from boreas.conversions import add_conversions
        from boreas.printer import expr
        from boreas.tree import walk
        from boreas.parser import FieldAccess
        unit = parse(program(main="println(a.f(n))"))
        add_conversions(unit)
        self.assertIn("a.f(int8(n))", [expr(x) for x in walk(unit) if isinstance(x, FieldAccess)])


if __name__ == "__main__":
    unittest.main()
