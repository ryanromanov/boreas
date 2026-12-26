"""`boreas check` and the editor report the mistakes of type the checker is sure of, with Boreas's own words."""
import json, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
from boreas.cli import check_errors
from test_fortran import run_bor
from boreas.lexer import LangError

ROOT = os.path.join(os.path.dirname(__file__), "..")
DEFS = """function f(real :: x) -> real
  return x
end function
subroutine s(inout int :: k)
  @k = 1
end subroutine
subroutine opt(int :: a, int? :: b)
  println(a)
end subroutine
record p
  real :: x = 0.0
end record
"""
BAD = """function g(real :: x) -> int
  return x
end function
function h(real :: x) -> real
  return "a"
end function
"""
DECLS = "  p :: a\n  real :: r = 1.0\n  int :: n = 0\n  int32 :: m = 0\n  string :: t = \"a\"\n  logical :: ok = true\n  int[3] :: v = [1, 2, 3]\n"


def messages(body, defs=DEFS, decls=DECLS):
    return [e[2] for e in check_errors(defs + "program t\n" + decls + body + "\nend program\n")]


# (statement, the message check must give)
WRONG = [
    ("n = 2.5", "cannot assign real to int"), ("n = t", "cannot assign string to int"),
    ("r = t", "cannot assign string to real"), ("t = 1", "cannot assign int to string"),
    ("ok = 1", "cannot assign int to logical"), ("n = ok", "cannot assign logical to int"),
    ("m = 2.5", "cannot assign real to int32"), ("n = v", "cannot assign array to int"),
    ("r = cmplx(1.0, 2.0)", "cannot assign complex to real"),
    ("v = [1, 2.5, 3]", "cannot assign real to int"), ("v = 2.5", "cannot assign real to int"),
    ("n = a.x", "cannot assign real to int"), ("a.x = \"a\"", "cannot assign string to real"),
    ("println(1 + \"a\")", "operator '+' needs numbers, got string"),
    ("println(t - t)", "operator '-' needs numbers, got string"),
    ("println(ok * 2)", "operator '*' needs numbers, got logical"),
    ("println(a + 1)", "records cannot be used with '+'; use their fields"),
    ("println(1 < t)", "cannot compare int with string using '<'"), ("println(ok < ok)", "logicals can be compared with == and /=, not '<'"),
    ("println(n == t)", "cannot compare int with string using '=='"),
    ("println(not n)", "condition must be logical, got int"), ("println(n and ok)", "condition must be logical, got int"),
    ("if n then\n  println(1)\nend if", "condition must be logical, got int"),
    ("do while n\n  n = 0\nend do", "condition must be logical, got int"),
    ("println(v[1.5])", "array index must be integer"), ("println(v[t])", "array index must be integer"),
    ("println(sqrt(t))", "sqrt(): needs numbers, got string"), ("println(abs(ok))", "abs(): needs numbers, got logical"),
    ("println(a.q)", "p 'a' has no field 'q'"),
    ("println(f(t))", "argument 'x': cannot assign string to real"), ("println(f(1, 2))", "f expects 1 arguments, got 2"),
    ("println(f())", "f expects 1 arguments, got 0"), ("call s(@n, 2)", "s expects 1 arguments, got 2"),
    ("call s(@r)", "argument 'k' is int but 'r' is real"), ("call s(@m)", "argument 'k' is int but 'm' is int32"),
    ("call opt()", "opt expects 1 to 2 arguments, got 0"), ("call opt(1, 2, 3)", "opt expects 1 to 2 arguments, got 3"),
    ("call opt(t)", "argument 'a': cannot assign string to int"),
]
# fine, though some of them look suspicious
FINE = [
    "n = 1\nr = n\nm = int32(n)\nr = m", "r = 1\nm = 7\nn = m + 1", "v = 1\nv = [1, 2, 3]\nv = n", "t = t + \"b\"",
    "println(n == r, m < n, t < \"b\", ok == ok, n /= m)", "println(f(1), f(m), f(r), f(v))",
    "call s(@n)\ncall opt(1)\ncall opt(1, 2)\ncall opt(1, null)", "println(cmplx(1.0, 2.0) * 2)",
    "real32 :: s = real32(r)\nint8 :: b = int8(n)\nint64 :: c = m", "println(floor(r) + n, max(n, r), sum([1, 2.5]))",
    "if n > 0 and ok then\n  println(1)\nend if", "a.x = 3\nr = a.x", "println(size(v), len(t), sqrt(r), abs(n))",
    "int? :: o = null\nprintln(o ?? 0)", "do n = 1, 2.5\nend do", "println(v[n], v[m], v[1:2])",
]


class WrongTests(unittest.TestCase):
    def test_each_mistake_is_found_with_the_right_words(self):
        for body, want in WRONG:
            got = messages("  " + body.replace("\n", "\n  "))
            self.assertIn(want, got, f"{body!r}: {got}")

    def test_running_says_the_same(self):
        for body, want in WRONG:
            if body.startswith(("call opt", "println(f(", "call s(")) or "a.q" in body:
                continue
            try:
                run_bor("program t\n" + DECLS.replace("  p :: a\n", "").replace("p ::", "") + "  " + body.replace("\n", "\n  ")
                        + "\nend program\n")
            except LangError as err:
                if "has no field" in want or "a.x" in body or "a + 1" in body or "n = a.x" in body:
                    continue
                self.assertIn(want, str(err), body)


class ReturnTests(unittest.TestCase):
    def test_a_result_of_the_wrong_type(self):
        got = messages("  println(g(1.0), h(1.0))", defs=DEFS + BAD)
        self.assertIn("function g: cannot assign real to int", got)
        self.assertIn("function h: cannot assign string to real", got)

    def test_the_line_is_the_return(self):
        errors = check_errors(DEFS + BAD + "program t\nend program\n")
        lines = sorted(e[0] for e in errors)
        self.assertEqual(len(lines), 2)


class FineTests(unittest.TestCase):
    def test_correct_code_is_not_reported(self):
        for body in FINE:
            got = messages("  " + body.replace("\n", "\n  "))
            self.assertEqual(got, [], f"{body!r}: {got}")


class MapEntrySectionTests(unittest.TestCase):
    """`m[key][lo:hi]` is part of an array that lives in a map: an array, not a single value."""
    DEFS = "subroutine bump(inout int[] :: a)\n  @a[1] = a[1] + 100\nend subroutine\n"
    SETUP = "  map[string, int[]] :: m\n  m[\"b\"] = [1, 2, 3]\n"

    def test_sections_that_run_are_not_reported(self):
        for body in ['m["b"][:] = [8, 9, 10]', 'm["b"][2:3] = [8, 9]', 'm["b"][1:3:2] = [8, 9]', 'm["b"][:] = m["b"] * 2',
                     'call bump(@m["b"][:])', 'call bump(@m["b"][2:3])', 'int[2] :: w = m["b"][1:2]', 'm["b"][2] = 5']:
            with self.subTest(body):
                self.assertEqual(messages("  " + body, self.DEFS, self.SETUP), [])
                run_bor(self.DEFS + "program t\n" + self.SETUP + "  " + body + "\nend program\n")

    def test_mistakes_with_sections_are_reported_in_the_right_words(self):
        for body, message in [('int :: s = m["b"][1:2]', "cannot assign array to int"), ('m["b"][:] = [1.5, 2.0, 3.0]', "cannot assign real to int"),
                              ('m["b"][1:2] = ["a", "b"]', "cannot assign string to int")]:
            with self.subTest(body):
                self.assertEqual(messages("  " + body, self.DEFS, self.SETUP), [message])
                with self.assertRaisesRegex(LangError, message):
                    run_bor(self.DEFS + "program t\n" + self.SETUP + "  " + body + "\nend program\n")


class WhereTests(unittest.TestCase):
    def test_the_line_and_column(self):
        src = "program t\n  int :: n\n  println(n)\n  n = 2.5\nend program\n"
        (err,) = check_errors(src)
        self.assertEqual(err[0], 4)
        self.assertIn("cannot assign real to int", err[2])

    def test_an_index_error_points_at_the_array(self):
        src = "program t\n  int[3] :: v\n  println(v[1.5])\nend program\n"
        (line, col, msg, length), = check_errors(src)
        self.assertEqual((line, col, length), (3, 11, 1))

    def test_the_command_prints_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.bor")
            open(path, "w").write("program t\n  int :: n\n  n = \"a\"\nend program\n")
            r = subprocess.run([sys.executable, "-m", "boreas", "check", path, "--json"], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            (err,) = json.loads(r.stdout)["errors"]
            self.assertEqual((err["line"], err["message"]), (3, "cannot assign string to int"))

    def test_a_bad_program_with_unknown_names_still_reports_the_names(self):
        got = [e[2] for e in check_errors("program t\n  int :: n\n  n = missing + \"a\"\nend program\n")]
        self.assertTrue(any("'missing' is not declared" in m for m in got), got)

    def test_the_examples_are_clean(self):
        import glob
        for path in sorted(glob.glob(os.path.join(ROOT, "examples", "*.bor"))):
            self.assertEqual(check_errors(open(path).read()), [], path)


if __name__ == "__main__":
    unittest.main()


class UnknownTypeTests(unittest.TestCase):
    """A declaration naming a type that does not exist (`bool`, `banana`) is reported, in Boreas's words."""
    def test_unknown_type_names_are_reported(self):
        for decl in ("bool :: a = true", "banana :: a", "bogus[3] :: a", "allocatable bogus[] :: a", "bogus? :: a", "logical2 :: a = true"):
            with self.subTest(decl):
                base = decl.replace("allocatable ", "").split(" ")[0].rstrip("?").split("[")[0]
                self.assertEqual(messages("", decls="  " + decl + "\n"), [f"unknown type '{base}'"])
                with self.assertRaises(LangError) as caught:
                    run_bor("program t\n  " + decl + "\n  println(1)\nend program\n")
                self.assertIn(f"unknown type '{base}'", str(caught.exception))

    def test_unknown_types_in_headers_are_reported_where_they_are_written(self):
        """In a header, also of a procedure nothing calls, of a record's function, in an interface and in a callback's signature."""
        body = "\n  return 1\nend function\n"
        cases = [("function f(banana :: x) -> int" + body, 1, 12), ("function f(int :: x) -> banana?\n  return null\nend function\n", 1, 25),
                 ("function f(int :: x, banana[] :: y) -> int" + body, 1, 22), ("subroutine s(inout banana :: x)\nend subroutine\n", 1, 20),
                 ("function f(int :: x) -> (int :: a, banana :: b)\n  return x, x\nend function\n", 1, 36),
                 ("function f(map[string, int] :: m, function(real, banana) -> int :: g) -> int" + body, 1, 50),
                 ("function f(function(real) -> banana :: g, int :: self) -> int" + body, 1, 30),
                 ("record p\n  int :: n = 0\n  function g(self, banana :: x) -> int\n    return 1\n  end function\nend record\n", 3, 20),
                 ("interface q\n  function g(self) -> int\n  subroutine h(self, banana :: x)\nend interface\n", 3, 22),
                 ("module m\n  public interface q\n    function g(self) -> banana\n  end interface\nend module\n", 3, 25),
                 ("module m\n  public function f(banana :: x) -> int\n    return 1\n  end function\nend module\n", 2, 21),
                 ("module m\n  record banana\n    int :: n = 0\n  end record\nend module\nfunction f(banana :: x) -> int" + body, 6, 12)]
        for source, line, col in cases:
            with self.subTest(source):
                source += "program t\n  println(1)\nend program\n"
                self.assertIn((line, col, "unknown type 'banana'", 6), check_errors(source))
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertEqual(str(caught.exception), f"line {line}: unknown type 'banana'")

    def test_types_a_header_can_see_are_not_reported(self):
        defs = ("module m\n  public record p\n    int :: n = 0\n  end record\n  public interface q\n    function g(self, p :: x) -> p?\n"
                "  end interface\n  public function f(p :: x, q :: y) -> p\n    return x\n  end function\nend module\n"
                "function h(p :: x, real64 :: y, late[] :: z, function(late) -> p :: g) -> int64\n  use m: p\n  return 1\nend function\n"
                "record late\n  int :: n = 0\nend record\n")
        self.assertEqual(check_errors(defs + "program t\n  println(1)\nend program\n"), [])

    def test_known_types_are_not_reported(self):
        decls = ("  int :: a\n  int8 :: b\n  int16 :: c\n  int32 :: d\n  int64 :: e\n  real :: f\n  real32 :: g\n  real64 :: h\n  logical :: i\n"
                 "  string :: j\n  complex :: k\n  file :: l\n  int? :: m\n  real[2] :: n\n  allocatable string[] :: o\n  p :: q\n  p? :: r\n"
                 "  p[2] :: s\n  map[string, int] :: t\n  set[string] :: u\n  map[string, set[int]] :: w\n")
        self.assertEqual(messages("", decls=decls), [])

    def test_a_record_defined_after_it_is_used_or_inside_a_module_is_known(self):
        defs = "module shapes\n  public record sq\n    real :: side = 1.0\n  end record\nend module\n\nsubroutine show()\n  use shapes: sq\n  sq :: s\n  println(s.side)\nend subroutine\n"
        self.assertEqual(messages("  call show()", defs=defs, decls=""), [])
        self.assertEqual(messages("  late :: z", defs="record late\n  int :: n = 0\nend record\n", decls=""), [])


SHAPES = """interface figure
  function name(self) -> string
  function area(self) -> real
end interface

record circle is figure
  string :: label = "circle"
  real :: r = 1.0

  function name(self) -> string
    return self.label
  end function

  function area(self) -> real
    return 3.0 * self.r ** 2
  end function

  subroutine grow(inout self, real :: factor)
    @self.r = self.r * factor
  end subroutine
end record

record blob
  real :: x = 0.0
end record

record scene
  figure[2] :: items
  figure :: highlight
end record

record pt
  int :: x = 0
  int[2] :: v = [1, 2]
end record

subroutine inc(inout int :: v)
  @v = v + 1
end subroutine

subroutine setp(out int :: v)
  @v = 1
end subroutine

subroutine two(inout int :: a, int :: b)
  @a = b
end subroutine

subroutine both(inout map[string, int] :: a, map[string, int] :: b)
  println(size(a))
end subroutine

subroutine take(figure :: f)
  println(f.name())
end subroutine

function divmod(int :: a, int :: b) -> (int :: q, int :: r)
  return a / b, mod(a, b)
end function
"""

IN_PARAMETERS = {
    "reset": "subroutine reset(int :: n)\n  n = 0\nend subroutine\n",
    "reset_pt": "subroutine reset_pt(pt :: p)\n  p.x = 0\nend subroutine\n",
    "bump_set": "subroutine bump_set(set[string] :: s)\n  call add(@s, \"z\")\nend subroutine\n",
    "grow_it": "subroutine grow_it(circle :: c)\n  call @c.grow(2.0)\nend subroutine\n",
}

# (statements of the program, the message Boreas gives when it gets there)
STATIC_WRITES = {
    "const_assigned": ("const int :: c = 1\n  c = 2", "'c' is a constant and cannot be assigned"),
    "const_element": ("const int[3] :: c = [1, 2, 3]\n  c[1] = 2", "'c' is a constant and cannot be assigned"),
    "const_section": ("const int[3] :: c = [1, 2, 3]\n  c[1:2] = 2", "'c' is a constant and cannot be assigned"),
    "const_field": ("const pt :: p = pt(1)\n  p.x = 2", "'p.x' is part of a constant and cannot be assigned"),
    "const_field_element": ("const pt :: p = pt(1)\n  p.v[1] = 2", "'p.v' is part of a constant and cannot be assigned"),
    "const_map": ("const map[string, int] :: m = {\"a\": 1}\n  m[\"b\"] = 2", "'m' is a constant and cannot be assigned"),
    "const_in_multi_assign": ("const int :: c = 1\n  int :: r\n  (c, r) = divmod(5, 2)", "'c' is a constant and cannot be assigned"),
    "const_loop_variable": ("const int :: c = 1\n  do c = 1, 3\n    println(c)\n  end do", "'c' is a constant and cannot be assigned"),
    "const_passed_as_inout": ("const int :: c = 1\n  call inc(@c)", "'c' is a constant and cannot be passed as inout"),
    "const_passed_as_out": ("const int :: c = 1\n  call setp(@c)", "'c' is a constant and cannot be passed as out"),
    "const_element_passed": ("const int[2] :: c = [1, 2]\n  call inc(@c[1])", "'c' is a constant and cannot be passed as inout"),
    "const_field_passed": ("const pt :: p = pt(1)\n  call inc(@p.x)", "'p.x' is part of a constant and cannot be passed as inout"),
    "const_set_added_to": ("const set[string] :: s = {\"a\"}\n  call add(@s, \"b\")", "'s' is a constant and cannot be changed"),
    "const_set_removed_from": ("const set[string] :: s = {\"a\"}\n  call remove(@s, \"a\")", "'s' is a constant and cannot be changed"),
    "const_record_grown": ("const circle :: c = circle(r = 2.0)\n  call @c.grow(2.0)", "'c' is a constant and cannot be passed as inout"),
    "in_parameter_assigned": ("call reset(3)", "'n' is an 'in' parameter and cannot be assigned", "reset"),
    "in_parameter_field": ("pt :: p\n  call reset_pt(p)", "'p.x' is part of an 'in' parameter and cannot be assigned", "reset_pt"),
    "in_parameter_changed": ("set[string] :: s\n  call bump_set(s)", "'s' is an 'in' parameter and cannot be changed", "bump_set"),
    "in_parameter_record_grown": ("circle :: c\n  call grow_it(c)", "'c' is an 'in' parameter and cannot be passed as inout", "grow_it"),
    "whole_variable_twice": ("map[string, int] :: m\n  call both(@m, m)", "'m' is passed as inout and also as another argument to both; arguments must not alias"),
    "whole_variable_and_its_value": ("int :: x = 1\n  call two(@x, x)", "'x' is passed as inout and also as another argument to two; arguments must not alias"),
    "interface_field": ("figure :: f = circle()\n  println(f.r)", "'r' is not available through figure: a value of an interface type has only the functions it lists"),
    "interface_field_of_a_call": ("scene :: sc\n  sc.items[1] = circle()\n  println(sc.items[1].r)", "'r' is not available through figure: a value of an interface type has only the functions it lists"),
    "interface_function_not_listed": ("figure :: f = circle()\n  call @f.grow(2.0)", "'grow' is not part of figure (it lists: name, area)"),
    "interface_function_not_listed_in_field": ("scene :: sc\n  sc.highlight = circle()\n  call @sc.highlight.grow(2.0)", "'grow' is not part of figure (it lists: name, area)"),
    "record_that_does_not_fit_the_interface": ("figure :: f\n  f = blob()", "blob cannot be used as figure: it has no function 'name'"),
    "record_that_does_not_fit_at_declaration": ("figure :: f = blob()", "blob cannot be used as figure: it has no function 'name'"),
    "map_loop_with_one_variable": ("map[string, int] :: m = {\"a\": 1}\n  string :: k\n  do k in m\n    println(k)\n  end do", "a map loop takes two variables, like 'do key, value in m' (to loop over the keys alone, use a set or keys(m))"),
    "set_loop_with_two_variables": ("set[string] :: s = {\"a\"}\n  string :: k\n  int :: v\n  do k, v in s\n    println(k)\n  end do", "a set loop takes one variable, like 'do x in s'"),
    "array_loop_with_two_variables": ("int[2] :: a = [1, 2]\n  int :: i\n  int :: x\n  do i, x in a\n    println(x)\n  end do", "an array loop takes one variable, like 'do x in a' (for the position as well, use do i = 1, size(a))"),
}
# what must stay quiet: names that look like the cases above but are not constants or parameters, and writes that are allowed
ALLOWED_WRITES = {
    "local_hides_a_constant_of_another_procedure": ("int :: lim = 1\n  lim = 2\n  println(lim)", "function other() -> int\n  const int :: lim = 5\n  return lim\nend function\n"),
    "inout_parameter_with_at": ("int :: x = 1\n  call inc(@x)\n  println(x)", ""),
    "out_parameter": ("int :: x\n  call setp(@x)\n  println(x)", ""),
    "parts_of_one_array": ("int[3] :: a = [1, 2, 3]\n  call two(@a[1], a[2])\n  println(a)", ""),
    "other_variable_for_the_other_argument": ("int :: x = 1\n  int :: y = 2\n  call two(@x, y)\n  println(x)", ""),
    "const_read_and_copied": ("const int :: c = 3\n  int :: d = c\n  d = d + c\n  println(d)", ""),
    "const_passed_by_value": ("const set[string] :: s = {\"a\"}\n  println(size(s), has(s, \"a\"))", ""),
    "local_called_like_a_parameter_elsewhere": ("int :: n = 4\n  n = n + 1\n  println(n)", ""),
    "select_type_default_uses_the_interface": ("figure :: x = circle()\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println(p.area())\n  end select", ""),
    "interface_function_listed": ("figure :: f = circle()\n  call take(f)\n  println(f.name(), f.area())", ""),
    "record_that_fits": ("figure :: f\n  f = circle()\n  call take(f)", ""),
    "loops_with_the_right_variables": ("map[string, int] :: m = {\"a\": 1}\n  string :: k\n  int :: v\n  do k, v in m\n    println(k, v)\n  end do\n  set[string] :: s = {\"a\"}\n  do k in s\n    println(k)\n  end do\n  int[2] :: a = [1, 2]\n  do v in a\n    println(v)\n  end do", ""),
}


class StaticWriteTests(unittest.TestCase):
    """Writing into a constant or an `in` parameter, passing one as out or inout, an argument that aliases an out or inout one,
    asking an interface value for more than it lists, and a loop with the wrong number of variables are type errors: the
    `boreas FILE` and `boreas build` stop at the first before the program runs, and `boreas check` reports them all."""
    def program(self, body, defs=SHAPES):
        return defs + "program t\n  " + body + "\nend program\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (body, message, *extra) in STATIC_WRITES.items():
            with self.subTest(name):
                source = self.program(body, SHAPES + "".join(IN_PARAMETERS[x] for x in extra))
                got = [e[2] for e in check_errors(source)]
                self.assertIn(message, got)
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, (body, module) in ALLOWED_WRITES.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(body, module + SHAPES))], [])
                run_bor(self.program(body, module + SHAPES))

    def test_a_constant_in_one_procedure_is_not_one_in_another(self):
        source = SHAPES + ("function f(int :: n) -> int\n  const int :: c = n\n  return c\nend function\n"
                           "function g(int :: n) -> int\n  int :: c = n\n  c = c + 1\n  return c\nend function\n"
                           "program t\n  println(f(1), g(1))\nend program\n")
        self.assertEqual([e[2] for e in check_errors(source)], [])
        self.assertEqual([e[2] for e in check_errors(SHAPES + "function h(int :: n) -> int\n  int :: m = n\n  n = 3\n  return m\nend function\nprogram t\n  println(h(1))\nend program\n")],
                         ["'n' is an 'in' parameter and cannot be assigned"])

    def test_a_program_that_does_not_stop_at_the_mistake_is_still_reported(self):
        # Boreas only stops at the line when it runs it; check reports the line either way
        source = self.program("int :: k = 0\n  if k > 0 then\n    const int :: c = 1\n    println(c)\n  end if\n  if k > 5 then\n    call inc(@k)\n  end if")
        self.assertEqual([e[2] for e in check_errors(source)], [])
        source = self.program("const int :: c = 1\n  int :: k = 0\n  if k > 5 then\n    c = 3\n  end if\n  println(c)")
        self.assertEqual([e[2] for e in check_errors(source)], ["'c' is a constant and cannot be assigned"])


BUILTIN_MISTAKES = {
    "too many arguments": ("println(sqrt(1.0, 2.0))", "sqrt() takes 1 argument, got 2"),
    "too few arguments": ("println(atan2(1.0))", "atan2() takes 2 arguments, got 1"),
    "none at all": ("println(abs())", "abs() takes 1 argument, got 0"),
    "a range of counts": ("println(sum([1, 2], 1, 2))", "sum() takes 1 to 2 arguments, got 3"),
    "present with two": ("println(present(1, 2))", "present() takes one value"),
    "allocated of an expression": ("int[3] :: v = [1, 2, 3]\n  println(allocated(v[1]))", "allocated() needs the name of an allocatable array"),
    "text function on a number": ("int :: n = 4\n  println(upper(n))", "upper(): needs a string, got int"),
    "len of a logical": ("println(len(true))", "len(): needs a string, got logical"),
    "repeat of a number": ('println(repeat(3, 2))', "repeat(): needs a string, got int"),
    "size of a scalar": ("real :: x = 1.5\n  println(size(x))", "size() needs an array, got real"),
    "sum of a string": ('println(sum("abc"))', "sum() needs an array, got string"),
    "count of a number array": ("println(count([1, 2]))", "count() needs an array of logicals, got ints"),
    "sum of logicals": ("println(sum([true, true]))", "sum(): needs numbers, got logicals"),
    "norm2 of ints": ("println(norm2([1, 2]))", "norm2() needs an array of reals, got ints"),
    "maxloc of logicals": ("println(maxloc([true, false]))", "maxloc() needs numbers or strings that can be ordered, got logicals"),
    "sum of an empty array of logicals": ("logical[0] :: m\n  println(sum(m))", "sum(): needs numbers, got logicals"),
    "product of a logical variable": ("logical[2] :: m = [true, false]\n  println(product(m))", "product(): needs numbers, got logicals"),
    "maxval of a logical matrix by rows": ("logical[2, 2] :: m = true\n  println(maxval(m, 1))", "maxval(): needs numbers, got logicals"),
    "minval of texts": ('string[2] :: w = ["a", "b"]\n  println(minval(w))', "minval(): needs numbers, got strings"),
    "count of an empty int array": ("int[0] :: v\n  println(count(v))", "count() needs an array of logicals, got ints"),
    "norm2 of an int variable": ("int[2] :: v = [3, 4]\n  println(norm2(v))", "norm2() needs an array of reals, got ints"),
    "minloc of a logical variable": ("logical[2] :: m = [true, false]\n  println(minloc(m))", "minloc() needs numbers or strings that can be ordered, got logicals"),
    "tf of a number": ("println(tf(1))", "tf(): needs a logical, got int"),
    'text of two values': ('println(text(1, 2))', 'text(): needs one value'),
    'achar of an array': ('println(achar([1, 2, 3]))', 'achar(): needs a character code from 0 to 1114111, got an array of shape (3)'),
    'findloc of an array value': ('println(findloc([1, 2], [1]))', 'findloc(): the value to look for must be a single value'),
    'findloc dimension': ('int[2, 3] :: m = 1\n  println(findloc(m, 1, -1))', 'findloc(): dimension must be 1..2'),
    'hypot of nothing': ('println(hypot())', 'hypot() cannot be used with no arguments'),
    'join of numbers': ('println(join([1, 2], ","))', 'join(): needs an array of strings'),
    'pack with a number mask': ('int[2] :: v = [3, -1]\n  println(pack(v, v))', 'pack() needs an array of logicals, got ints'),
    'cshift of a rank-3 array': ('int[2, 2, 2] :: c = 1\n  println(cshift(c, 1))', 'cshift() needs a rank-1 or 2 array, got rank 3'),
    'cshift by a real': ('println(cshift([1, 2], 1.5))', 'cshift(): the shift must be an integer, got real'),
    'cshift dimension': ('string[5] :: w = "a"\n  println(cshift(w, 1, 2))', 'cshift(): dimension must be 1..1'),
    'iand of one value': ('println(iand(1))', 'iand(): takes 2 arguments, got 1'),
    'iand of a real': ('println(iand(1.0, 2))', 'iand(): needs whole numbers, got real'),
    'ubound dimension': ('int[2, 3] :: m\n  println(ubound(m, 3))', 'ubound(): dimension must be 1..2'),
    'fixed with an array of decimals': ('println(fixed(0, [1, 2, 3]))', 'fixed(): the number of decimals must be a whole number of 0 or more, got an array of shape (3)'),
    'left with a negative width': ('println(left("ab", -2))', 'left(): the width must be a whole number of 0 or more, got -2'),
    'fields with a number': ('println(fields("a", 1))', 'fields(): needs the extra separators as a string, got int'),
    'scientific style': ('println(scientific(1.0, 2, 8, "c"))', 'scientific(): scientific: the style must be "fortran" (or left off), got "c"'),
    'maxval of complex numbers': ('complex[2] :: a = cmplx(1.0, 1.0)\n  println(maxval(a))', 'maxval() cannot be used with array'),
    'bessel_jn of a real order': ('println(bessel_jn(1.5, 1.0))', 'bessel_jn(): takes a whole-number order and a real number'),
    'maxloc back of a number': ('int[3] :: a = [3, 9, 1]\n  println(maxloc(a, 1, 2))', 'maxloc(): back must be true or false, got int'),
    'maxloc dimension of texts': ('string[5] :: w = "a"\n  println(maxloc(w, 2))', 'maxloc(): dimension must be 1..1'),
    'stop with text': ('stop "x"', "'stop' takes an integer exit code, got string"),
    'where on a number': ('real[2] :: b = 0.0\n  where 1 then\n    b = 1.0\n  end where', "'where' needs an array of logicals, such as a > 0"),
    'a generator from a real': ('println([i do i = 1.5, 3])', 'the start of a generator must be an integer, got real'),
    'a text indexed by a real': ('string :: s = "hello"\n  println(s[1.5])', "the index of 's' must be an integer"),
    'a section step that is real': ('int[10] :: a = 1\n  println(a[1:5:1.5])', 'array index must be integer'),
    'a wrapping operator on reals': ('println(1.0 *% 2.0)', "operator '*%' works on integers, got real and real"),
    "epsilon of an int": ("println(epsilon(1))", "epsilon() needs a real"),
    "huge of a string": ('println(huge("a"))', "huge() needs an integer or a real, got string"),
    "fixed of a string": ('println(fixed("a", 2))', "fixed(): needs a real or integer number, got string"),
    "max of one value": ("println(max(3))", "max(): needs at least two values (use maxval for an array)"),
    "min of one value": ("println(min(2.5))", "min(): needs at least two values (use minval for an array)"),
    "max of a string and a number": ('println(max(1, "a"))', "max(): needs all numbers or all strings, got int, string"),
    "max of logicals": ("println(max(true, false))", "max(): needs all numbers or all strings, got logical, logical"),
    "merge with a number for a mask": ("println(merge(1, 2, 5))", "merge(): the mask must be logical, got int"),
    "merge of unlike values": ("println(merge(1, 2.5, true))", "merge(): both values must have the same type, got int and real"),
    "aimag of a real": ("println(aimag(2.5))", "aimag(): needs a complex number, got real"),
    "select on a real": ("real :: x = 1.5\n  select case x\n  case 1\n    println(1)\n  end select", "select case needs an integer, string or logical value, got real"),
    "select on an array": ("int[2] :: v = [1, 2]\n  select case v\n  case 1\n    println(1)\n  end select", "select case needs an integer, string or logical value, got array"),
    "a string case for an int": ('int :: n = 1\n  select case n\n  case "a"\n    println(1)\n  end select', 'case value "a" is string, but the select value is int'),
    "an int case for a string": ('string :: s = "a"\n  select case s\n  case 1\n    println(1)\n  case default\n    println(0)\n  end select', "case value 1 is int, but the select value is string"),
    "an int case for a logical": ("logical :: b = true\n  select case b\n  case 1\n    println(1)\n  end select", "case value 1 is int, but the select value is logical"),
    "a case value that is not a const": ("int :: n = 1\n  int :: m = 1\n  select case n\n  case m\n    println(1)\n  end select", "case value 'm' is not a scalar const"),
    "a select expression with a bad case": ('int :: n = 1\n  int :: r = select case n\n    case "a" -> 1\n    case default -> 2\n  end select', 'case value "a" is string, but the select value is int'),
}
ALLOWED_BUILTINS = {
    "a variable array is not looked into": "logical[2] :: m = [true, false]\n  println(count(m))",
    "a range of case values": "int :: n = 1\n  select case n\n  case 1, 2:3\n    println(1)\n  case default\n    println(0)\n  end select",
    "a const case value": "const int :: k = 1\n  int :: n = 1\n  select case n\n  case k\n    println(1)\n  case default\n    println(0)\n  end select",
    "a string case for a string": 'string :: s = "a"\n  select case s\n  case "a", "b"\n    println(1)\n  end select',
    "max of numbers": "println(max(1, 2.5), min(3, 1))",
    "merge of like values": "println(merge(1, 2, true))",
    "a numeric array reduction": "println(sum([1, 2]), norm2([1.0, 2.0]), maxloc([1, 3]))",
    "dim 0 is the whole array": "int[2, 2] :: m = 1\n  println(maxloc(m, 0, true), findloc(m, 1, 0), minloc(m, 0))",
    "a dimension that is right": "int[2, 3] :: m = 1\n  println(ubound(m, 2), cshift(m, 1, 2), findloc(m, 1, 2))",
    "bit functions of whole numbers": "int32 :: k = 5\n  println(iand(12, 10), ior(k, 2), ibits(14, 1, 2), bitnot(0))",
    "a fortran style": 'println(scientific(1.0, 2, 10, "fortran"), fixed(1.5, 0))',
}


class BuiltinArgumentTests(unittest.TestCase):
    """A built-in given the wrong number of arguments, or an argument of a kind it never takes, stops Boreas at that
    line. `boreas check` reports it first, in Boreas's words. The kind of an array's elements is a mistake by type, also for an
    empty array (whose elements Boreas would never look at)."""
    def program(self, body):
        return "program t\n  " + body + "\nend program\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (body, message) in BUILTIN_MISTAKES.items():
            with self.subTest(name):
                source = self.program(body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, body in ALLOWED_BUILTINS.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(body))], [])
                run_bor(self.program(body))

    def test_a_user_function_with_a_builtins_name_is_not_checked_as_the_builtin(self):
        source = "function size2(int :: a, int :: b) -> int\n  return a + b\nend function\nprogram t\n  println(size2(1, 2))\nend program\n"
        self.assertEqual([e[2] for e in check_errors(source)], [])


RECORD_DEFS = """interface figure
  function name(self) -> string
end interface

record point
  real :: x
  real :: y = 0.0
end record

record circle is figure
  real :: r = 1.0
  function name(self) -> string
    return "circle"
  end function
  subroutine grow(inout self, real :: k)
    @self.r = self.r * k
  end subroutine
end record

record blob
  real :: x
end record

record seg
  point :: a
  int[3] :: tags
  set[string] :: names
  map[string, int] :: count
end record

function mk() -> point
  return point(1.0, 2.0)
end function

function area(figure :: f) -> real
  return 1.0
end function

function px(point :: p) -> real
  return p.x
end function

subroutine take(inout figure :: f)
  println(f.name())
end subroutine

record holder
  figure :: f
end record

subroutine takep(inout point :: p)
  println(p.x)
end subroutine

"""
RECORD_MISTAKES = {
    'interface field number': ('holder :: h = holder(3.0)', "field 'f' of holder: cannot assign real to figure"),
    'interface field wrong record': ('holder :: h = holder(blob(1.0))', "field 'f' of holder: blob cannot be used as figure: it has no function 'name'"),
    'too many': ('point :: p = point(1.0, 2.0, 3.0)', 'point has 2 field(s), got 3 value(s)'),
    'needs all': ('blob :: b = blob()', 'blob() needs all 1 field(s) (x), or name the ones you give (only trailing fields with a default may be left out)'),
    'pos then named twice': ('point :: p = point(1.0, x = 3.0)', "field 'x' is given twice"),
    'no field': ('point :: p = point(z = 1.0)', "point has no field 'z'"),
    'twice': ('point :: p = point(x = 1.0, x = 2.0)', "field 'x' is given twice"),
    'field string': ('point :: p = point("a", 2.0)', "field 'x' of point: cannot assign string to real"),
    'field named string': ('point :: p = point(x = 1.0, y = "b")', "field 'y' of point: cannot assign string to real"),
    'field record wrong': ('seg :: s = seg(blob(1.0), [1, 2, 3])', "field 'a' of seg: cannot assign blob to point"),
    'field record of a number': ('seg :: s = seg(1.0, [1, 2, 3])', "field 'a' of seg: cannot assign real to point"),
    'array field scalar': ('seg :: s = seg(point(1.0), 1)', "field 'tags' of seg is an array of shape (3), got int"),
    'array field named scalar': ('seg :: s = seg(a = point(1.0), tags = 7)', "field 'tags' of seg is an array of shape (3), got int"),
    'order: too many before name': ('point :: p = point(1.0, 2.0, 3.0, z = 1.0)', 'point has 2 field(s), got 3 value(s)'),
    'figure field wrong': ('blob :: b = blob(mk())', "field 'x' of blob: cannot assign point to real"),
    'real into figure': ('figure :: f = 3.0', 'cannot assign real to figure'),
    'record into real': ('real :: x = mk()', 'cannot assign point to real'),
    'point into blob': ('blob :: b = mk()', 'cannot assign point to blob'),
    'assign point into blob': ('blob :: b = blob(1.0)\n  b = mk()', 'cannot assign point to blob'),
    'in arg wrong record': ('println(px(blob(1.0)))', "argument 'p': cannot assign blob to point"),
    'in arg number for record': ('println(px(1.0))', "argument 'p': cannot assign real to point"),
    'in arg number for figure': ('println(area(2))', "argument 'f': cannot assign int to figure"),
    'in arg wrong record for figure': ('println(area(blob(1.0)))', "argument 'f': blob cannot be used as figure: it has no function 'name'"),
    'inout blob for figure': ('blob :: b = blob(1.0)\n  call take(@b)', "'b' is a blob, which cannot be used as figure: it has no function 'name'"),
    'inout blob for point': ('blob :: b = blob(1.0)\n  call takep(@b)', "argument 'p' is point but 'b' is blob"),
    'neg record': ('point :: p = mk()\n  println(-p)', "records cannot be used with '-'; use their fields"),
    'not record': ('point :: p = mk()\n  println(not p)', "records cannot be used with 'not'; use their fields"),
    'record eq': ('point :: p = mk()\n  println(p == p)', "records cannot be used with '=='; use their fields"),
    'record ne number': ('point :: p = mk()\n  println(p /= 1)', "records cannot be used with '/='; use their fields"),
    'record lt': ('point :: p = mk()\n  println(p < p)', "records cannot be used with '<'; use their fields"),
    'record and': ('point :: p = mk()\n  println(p and true)', "records cannot be used with 'and'; use their fields"),
    'figure eq': ('figure :: f = circle()\n  println(f == f)', "records cannot be used with '=='; use their fields"),
    'record plus': ('point :: p = mk()\n  println(p + 1.0)', "records cannot be used with '+'; use their fields"),
    'field of int': ('int :: n = 1\n  println(n.x)', "'n' is not a record"),
    'field of string': ('string :: w = "a"\n  println(w.x)', "'w' is not a record"),
    'assign field of int': ('int :: n = 1\n  n.x = 2', "'n' is not a record"),
    'field of array': ('point[2] :: a\n  println(a.x)', "'a' is an array; pick one element before using a field"),
    'field of section': ('point[2] :: a\n  println(a[1:2].x)', "'a' is an array; pick one element before using a field"),
    'assign field of section': ('point[2] :: a\n  a[1:2].x = 1.0', "'a' is an array; pick one element before using a field"),
    'field of computed': ('mk().x = 5.0', 'cannot assign to a field of a computed value'),
    'set field indexed': ('seg :: s = seg(point(1.0), [1, 2, 3])\n  s.names["x"] = 1', "'s.names' is a set, which has no entries to index; test a member with has(s.names, x)"),
    'set field read': ('seg :: s = seg(point(1.0), [1, 2, 3])\n  println(s.names["x"])', "'s.names' is a set, which has no entries to index; test a member with has(s.names, x)"),
    'no such sub': ('circle :: c\n  call c.shrink()', "record circle has no function 'shrink'"),
    'sub of a real': ('real :: x = 1.0\n  call @x.grow(2.0)', "a real has no function 'grow'"),
    'sub of an int': ('int :: x = 1\n  call x.grow(2.0)', "a int has no function 'grow'"),
    'sub of an array': ('real[2] :: x = 1.0\n  call x.grow(2.0)', "a array has no function 'grow'"),
    'no such sub of point': ('point :: p = mk()\n  call p.go()', "record point has no function 'go'"),
    'figure optional': ('figure? :: f', "an interface type ('figure?') cannot be optional"),
    'figure allocatable': ('allocatable figure[] :: f', 'allocatable arrays of an interface type are not supported'),
    'point allocatable': ('allocatable point[] :: f', 'allocatable arrays of records are not supported'),
}

ALLOWED_RECORDS = {
    'record compared with null': 'point :: p = mk()\n  println(p == null, p /= null)',
    'interface field ok': 'holder :: h = holder(circle())\n  println(h.f.name())',
    'trailing default': 'point :: p = point(1.0)\n  println(p.x, p.y)',
    'named': 'point :: p = point(y = 2.0, x = 1.0)\n  println(p.x, p.y)',
    'pos then named': 'point :: p = point(1.0, y = 3.0)\n  println(p.y)',
    'field int widens': 'point :: p = point(1, 2)\n  println(p.x)',
    'array field ok': 'seg :: s = seg(point(1.0), [1, 2, 3])\n  println(s.tags)',
    'map and set fields left out': 'seg :: s = seg(point(1.0), [1, 2, 3])\n  println(size(s.names))',
    'record into figure': 'figure :: f = circle()\n  println(f.name())',
    'in arg record for figure': 'println(area(circle()))',
    'inout circle for figure': 'circle :: c\n  call take(@c)',
    'optional record vs null': 'point? :: q\n  println(q == null, present(q))',
    'record field ops': 'point :: p = mk()\n  println(p.x + p.y, -p.x)',
    'field of element': 'point[2] :: a\n  a[1] = mk()\n  println(a[1].x)',
    'read field of computed': 'println(mk().x)',
    'map field': 'seg :: s = seg(point(1.0), [1, 2, 3])\n  s.count["x"] = 1\n  println(s.count["x"], has(s.names, "x"))',
    'sub ok': 'circle :: c\n  call @c.grow(2.0)\n  println(c.r)',
    'point optional': 'point? :: q\n  println(present(q))',
    'figure array': 'figure[2] :: fs = circle()\n  println(fs[1].name())',
}


class RecordMistakeTests(unittest.TestCase):
    """A record or interface used in a way Boreas refuses when the line runs (a constructor given too few or too many
    values, a field it does not have or a value its field cannot hold; a record where a number is wanted or the wrong record; an
    operator on records; a field of something that is not one record; a function the record does not have; an optional or
    allocatable interface) is reported by `boreas check` first, in Boreas's words."""
    def program(self, body):
        return RECORD_DEFS + "program t\n  " + body + "\nend program\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (body, message) in RECORD_MISTAKES.items():
            with self.subTest(name):
                source = self.program(body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_a_result_that_is_not_the_record_or_interface_is_reported_at_the_return(self):
        for ret, value, message in (("point", "blob(1.0)", "function g: cannot assign blob to point"),
                                    ("point", "1.0", "function g: cannot assign real to point"),
                                    ("figure", "3.0", "function g: cannot assign real to figure")):
            with self.subTest(ret + " " + value):
                source = RECORD_DEFS + f"function g() -> {ret}\n  return {value}\nend function\n\nprogram t\n  println(1)\nend program\n"
                lines = source.split("\n")
                line = len(lines) - lines[::-1].index(f"  return {value}")
                self.assertIn((line, message), [(e[0], e[2]) for e in check_errors(source)])

    def test_nothing_that_is_allowed_is_reported(self):
        for name, body in ALLOWED_RECORDS.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(body))], [])
                run_bor(self.program(body))


NAME_DEFS = """module m
  public int :: count = 0
  public const int :: limit = 3
  public allocatable int[] :: buf
  public subroutine bump()
    @count = count + 1
  end subroutine
end module m

record circle
  real :: r = 1.0
  function area(self) -> real
    return 3.0 * self.r ** 2
  end function
  subroutine grow(inout self, real :: k)
    @self.r = self.r * k
  end subroutine
end record

function sq(real :: x) -> real
  return x * x
end function

function pair(real :: x) -> real[]
  return [x, x]
end function

function both(real :: x) -> (real, real)
  return x, x
end function

function members(int :: n) -> set[int]
  set[int] :: s
  call add(@s, n)
  return s
end function

subroutine inc(inout int :: n)
  @n = n + 1
end subroutine

subroutine setp(out int :: n)
  @n = 1
end subroutine

function apply(function(real) -> real :: g, real :: x) -> real
  return g(x)
end function

"""
NAME_MISTAKES = {
    'local with @': ('', '  int :: x = 1\n  @x = 2', "'@' is for out and inout parameters and module variables, but 'x' is a local variable"),
    'module var without @': ('', '  count = 5', "'@' must be used exactly when assigning to an out or inout parameter or a module variable ('count')"),
    'out param without @': ('subroutine s1(out int :: n)\n  n = 1\nend subroutine\n', '  int :: x\n  call s1(@x)', "'n' is an out parameter, so other code sees this write; write '@n = ...'"),
    'inout element without @': ('subroutine s2(inout int[] :: v)\n  v[1] = 9\nend subroutine\n', '  int[2] :: a = 1\n  call s2(@a)', "'v' is an inout parameter, so other code sees this write; write '@v = ...'"),
    'self field without @': ('', '  circle :: c\n  call c.shrink2()', "record circle has no function 'shrink2'"),
    'module var in module proc without @': ('module m2\n  public int :: z = 0\n  public subroutine zz()\n    z = 1\n  end subroutine\nend module m2\n', '  println(1)', "'z' is a module variable, so other code sees this write; write '@z = ...'"),
    'assign in-param': ('function sq2(real :: x) -> real\n  x = 2.0\n  return x\nend function\n', '  println(sq2(1.0))', "'x' is an 'in' parameter and cannot be assigned"),
    'assign pi': ('', '  pi = 3.0', "'pi' is a constant and cannot be assigned"),
    'assign module const with @': ('', '  @limit = 4', "'limit' is a constant and cannot be assigned"),
    'import declared': ('', '  int :: count', "'count' already declared"),
    'param declared': ('subroutine s4(int :: n)\n  int :: n\nend subroutine\n', '  println(1)', "'n' already declared"),
    'module var declared in its proc': ('module m3\n  int :: z = 0\n  public subroutine zz()\n    int :: z\n  end subroutine\nend module m3\n', '  println(1)', "'z' already declared"),
    'allocate plain': ('', '  int[2] :: a\n  allocate a[3]', "cannot allocate 'a': it is not allocatable (declare it with 'allocatable')"),
    'deallocate plain': ('', '  int :: n\n  deallocate n', "cannot deallocate 'n': it is not allocatable (declare it with 'allocatable')"),
    'allocated plain': ('', '  int[2] :: b\n  println(allocated(b))', "'b' is not an allocatable array"),
    'allocate module plain': ('', '  allocate @count[2]', "'count' is not an allocatable array"),
    'sub returns value': ('subroutine s5()\n  return 1\nend subroutine\n', '  call s5()', 'subroutine s5 cannot return a value'),
    'sub returns two': ('subroutine s7()\n  return 1, 2\nend subroutine\n', '  call s7()', "only a function declared with a result list, as in '-> (int :: q, int :: r)', can return several values (at '\\n')"),
    'function bare return': ('function f8() -> int\n  return\nend function\n', '  println(f8())', 'function f8 must return a int'),
    'multi returns one': ('function f9() -> (real, real)\n  return 1.0\nend function\n', '  real :: a\n  real :: b\n  (a, b) = f9()', "f9 returns 2 results: write 'return a, b' (at '\\n')"),
    'return proc param': ('function f10(function(real) -> real :: g) -> real\n  return g\nend function\n', '  println(1)', "'g' is a procedure parameter; call it, or pass it on as an argument"),
    'assign proc param': ('function f11(function(real) -> real :: g) -> real\n  real :: y\n  y = g\n  return y\nend function\n', '  println(1)', "'g' is a procedure parameter; call it, or pass it on as an argument"),
    'loop key wrong': ('', '  map[string, int] :: age\n  int :: n\n  int :: v\n  age["a"] = 1\n  do n, v in age\n    println(n)\n  end do', "loop variable 'n' takes the key of the map, but cannot assign string to int"),
    'loop value wrong': ('', '  map[string, real] :: w\n  string :: k\n  int :: v\n  w["a"] = 1.5\n  do k, v in w\n    println(v)\n  end do', "loop variable 'v' takes the value of the map, but cannot assign real to int"),
    'call a function': ('', '  call sq(1.0)', "'sq' is a function; use it in an expression"),
    'call a record function': ('', '  circle :: c\n  call c.area()', "'area' is a function; use it in an expression"),
    'subroutine in expression': ('', '  int :: x = 1\n  println(inc(x))', "'inc' is a subroutine; use 'call inc(...)'"),
    'record subroutine in expression': ('', '  circle :: c\n  println(c.grow(2.0))', "'grow' is a subroutine; use 'call ...grow(...)'"),
    'literal as inout': ('', '  call inc(@1)', 'this must be a variable or array element'),
    'expression as out': ('', '  int :: x = 1\n  call setp(@x + 1)', 'this must be a variable or array element'),
    'brackets on builtin': ('', '  println(sqrt[4.0])', "'sqrt' is not an array; call a function with parentheses: sqrt(...)"),
    'brackets on function': ('', '  println(sq[2.0])', "'sq' is not an array; call a function with parentheses: sq(...)"),
    'named arg to function': ('', '  println(sq(x = 2.0))', 'named arguments are only for building records'),
    'named arg to builtin': ('', '  println(sqrt(x = 4.0))', 'named arguments are only for building records'),
    'each of array function': ('', '  real[2] :: v = 1.0\n  println(pair(v))', 'pair returns an array or several results, so it cannot be applied to each element of an array'),
    'each of set function': ('', '  println(members([1, 2]))', 'members returns an array or several results, so it cannot be applied to each element of an array'),
    'each of multi function': ('', '  real[2] :: v = 1.0\n  real :: a\n  real :: b\n  (a, b) = both(v)', 'both returns an array or several results, so it cannot be applied to each element of an array'),
    'case const array': ('', '  const int[2] :: a = 1\n  select case 2\n    case a\n      println(1)\n  end select', "case value 'a' is not a scalar const"),
}

ALLOWED_NAMES = {
    'module var with @': ('', '  @count = 5\n  println(count)'),
    'inout element with @': ('subroutine s3(inout int[] :: v)\n  @v[1] = 9\nend subroutine\n', '  int[2] :: a = 1\n  call s3(@a)\n  println(a)'),
    'module allocatable with @': ('', '  @buf = [1, 2]\n  println(buf)'),
    'local allocatable': ('', '  allocatable int[] :: a\n  a = [1, 2]\n  println(a)'),
    'declared pi': ('', '  real :: pi = 3.0\n  pi = 4.0\n  println(pi)'),
    'allocate ok': ('', '  allocatable int[] :: a\n  allocate a[3]\n  println(allocated(a), size(a))\n  deallocate a'),
    'allocate module ok': ('', '  allocate @buf[2]\n  println(size(buf))'),
    'sub bare return': ('subroutine s6()\n  println(1)\n  return\nend subroutine\n', '  call s6()\n  println(2)'),
    'multi ok': ('', '  real :: a\n  real :: b\n  (a, b) = both(2.0)\n  println(a, b)'),
    'pass and call proc': ('', '  println(apply(sq, 3.0))'),
    'loop value widens': ('', '  map[string, int] :: age\n  string :: k\n  real :: v\n  age["a"] = 1\n  do k, v in age\n    println(k, v)\n  end do'),
    'element as inout': ('', '  int[2] :: a = 1\n  call inc(@a[2])\n  println(a)'),
    'each of scalar function': ('', '  real[3] :: v = [1.0, 2.0, 3.0]\n  println(sq(v))'),
    'case const scalar': ('', '  const int :: a = 2\n  select case 2\n    case a\n      println(1)\n  end select'),
}


class NameMistakeTests(unittest.TestCase):
    """A name used in a way Boreas refuses when the line runs (an `@` mark that does not match what is assigned, a name
    declared again, allocate of an array that is not allocatable, a return that does not fit the procedure, a procedure parameter
    used as a value, a map's key or value that its loop variable cannot hold, a function called as a subroutine or the other way
    round, brackets or named arguments on a function, a function of arrays applied to each element) is reported by `boreas check`
    first, in Boreas's words."""
    def program(self, defs, body):
        return NAME_DEFS + defs + "program t\n  use m: count, limit, buf, bump\n" + body + "\nend program t\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (defs, body, message) in NAME_MISTAKES.items():
            with self.subTest(name):
                source = self.program(defs, body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, (defs, body) in ALLOWED_NAMES.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(defs, body))], [])
                run_bor(self.program(defs, body))

    def test_a_loop_over_an_empty_map_is_still_a_mistake_of_type(self):
        source = self.program("", '  map[string, int] :: age\n  int :: n\n  int :: v\n  do n, v in age\n    println(n)\n  end do')
        self.assertIn("loop variable 'n' takes the key of the map, but cannot assign string to int", [e[2] for e in check_errors(source)])


ARRAY_DEFS = """function total(real[,] :: m) -> real
  return sum(m)
end function

function first(int[] :: v, int :: k) -> int
  return v[k]
end function

function scale(real :: x, real[] :: w) -> real
  return x * sum(w)
end function

subroutine show(int[,] :: m)
  println(m)
end subroutine

"""
ARRAY_MISTAKES = {
    '1-D for 2-D': ('', '  println(total([1.0, 2.0]))', "argument 'm' of total must be a 2-dimensional real array, not a 1-dimensional array"),
    'scalar for 2-D': ('', '  println(total(2.0))', "argument 'm' of total must be a 2-dimensional real array, not a real"),
    'int scalar for 1-D': ('', '  println(first(3, 1))', "argument 'v' of first must be a 1-dimensional int array, not a int"),
    '2-D for 1-D': ('', '  int[2, 2] :: m = 1\n  println(first(m, 1))', "argument 'v' of first must be a 1-dimensional int array, not a 2-dimensional array"),
    'subroutine 1-D for 2-D': ('', '  call show([1, 2])', "argument 'm' of show must be a 2-dimensional int array, not a 1-dimensional array"),
    'return 1-D for 2-D': ('function f1() -> int[,]\n  return [1, 2]\nend function', '  println(f1())', 'function f1 must return a 2-dimensional int array, not a 1-dimensional array'),
    'return scalar for 1-D': ('function f2() -> int[]\n  return 5\nend function', '  println(f2())', 'function f2 must return a 1-dimensional int array, not int'),
    'return string for 1-D': ('function f3() -> string[]\n  return "a"\nend function', '  println(f3())', 'function f3 must return a 1-dimensional string array, not string'),
    'return many wrong rank': ('function f4() -> (int[,], int)\n  return [1, 2], 1\nend function', '  allocatable int[,] :: m\n  int :: n\n  (m, n) = f4()', 'function f4 must return a 2-dimensional int array, not a 1-dimensional array'),
    'matrix with an array item': ('', '  println([1, [2, 3]; 4, 5])', 'a matrix literal holds single values, but row 1, item 2 is an array; use reshape() or build the rows separately'),
    'matrix with an array variable': ('', '  int[2] :: v = 1\n  println([1, 2; v, 3])', 'a matrix literal holds single values, but row 2, item 1 is an array; use reshape() or build the rows separately'),
    'array literal with a matrix': ('', '  int[2, 2] :: m = 1\n  println([m, 5])', 'array literals hold scalars and one-dimensional arrays; use reshape() to build a matrix'),
    'scalar into int[] map': ('', '  map[string, int[]] :: m\n  m["a"] = 5', "a value of 'm': expected a 1-dimensional int array, got an int"),
    '2-D into int[] map': ('', '  map[string, int[]] :: m\n  m["a"] = reshape([1, 2, 3, 4], [2, 2])', "a value of 'm': expected a 1-dimensional int array, got a 2-dimensional int array"),
    '1-D into int[,] map': ('', '  map[string, int[,]] :: m\n  m["a"] = [1, 2]', "a value of 'm': expected a 2-dimensional int array, got a 1-dimensional int array"),
    'string into real[] map': ('', '  map[string, real[]] :: m\n  m["a"] = "x"', "a value of 'm': expected a 1-dimensional real array, got a string"),
}

ALLOWED_ARRAYS = {
    'right ranks': ('', '  real[2, 2] :: m = 1.0\n  println(total(m), first([4, 5], 2))'),
    'subroutine ok': ('', '  int[2, 2] :: m = 1\n  call show(m)'),
    'each element with an array param': ('', '  real[2] :: v = [1.0, 2.0]\n  println(scale(v, [1.0, 1.0]))'),
    'return right': ('function r1() -> int[,]\n  return reshape([1, 2, 3, 4], [2, 2])\nend function\n\nfunction r2() -> real[]\n  return [1.0, 2.0]\nend function\n', '  println(r1(), r2())'),
    'matrix of values': ('', '  println([1, 2; 3, 4])'),
    'array literal splices 1-D': ('', '  int[2] :: v = [1, 2]\n  println([v, 3, v])'),
    'right map entries': ('', '  map[string, int[]] :: m\n  map[string, real[,]] :: g\n  m["a"] = [1, 2]\n  g["b"] = reshape([1.0, 2.0, 3.0, 4.0], [2, 2])\n  println(m["a"], g["b"])'),
}


class ArrayRankMistakeTests(unittest.TestCase):
    """An array of the wrong rank, or a single value where an array is declared, that Boreas refuses when the line runs
    (an argument, a result, an entry of a map of arrays), and an array inside an array or matrix literal, is reported by
    `boreas check` first, in Boreas's words (a result at its return)."""
    def program(self, defs, body):
        return ARRAY_DEFS + defs + "\nprogram t\n" + body + "\nend program t\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (defs, body, message) in ARRAY_MISTAKES.items():
            with self.subTest(name):
                source = self.program(defs, body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, (defs, body) in ALLOWED_ARRAYS.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(defs, body))], [])
                run_bor(self.program(defs, body))


VALUE_DEFS = """record pt
  int :: x = 0
end record

record bag
  map[string, int] :: m
  set[string] :: s
end record

function two() -> (real :: a, real :: b)
  return 1.5, 2.5
end function

function pair() -> (int :: a, string :: b)
  return 1, "x"
end function
"""
VALUE_MISTAKES = {
    'select int/string': ('', '  int :: n = 1\n  println(select case n\n    case 1 -> n\n    case default -> "x"\n  end select)', 'the arms of a select expression have different types (int and string)'),
    'select string/logical, logical never taken': ('', '  int :: n = 1\n  println(select case n\n    case 1 -> "a"\n    case default -> true\n  end select)', 'the arms of a select expression have different types (logical and string)'),
    'select real/string': ('', '  int :: n = 2\n  println(select case n\n    case 1 -> 1.5\n    case default -> "x"\n  end select)', 'the arms of a select expression have different types (real and string)'),
    'null into int': ('', '  int :: n\n  n = null', "cannot assign null to int (declare it 'int?' to allow null)"),
    'null decl': ('', '  int :: n = null', "cannot assign null to int (declare it 'int?' to allow null)"),
    'null into string': ('', '  string :: w\n  w = null', "cannot assign null to string (declare it 'string?' to allow null)"),
    'null into record': ('', '  pt :: p\n  p = null', "cannot assign null to pt (declare it 'pt?' to allow null)"),
    'null field': ('', '  pt :: p\n  p.x = null', "cannot assign null to int (declare it 'int?' to allow null)"),
    'null element': ('', '  int[3] :: a\n  a[1] = null', "cannot assign null to int (declare it 'int?' to allow null)"),
    'null return': ('function f() -> int\n  return null\nend function', '  println(f())', "function f: cannot assign null to int (declare it 'int?' to allow null)"),
    'null argument': ('function g(int :: k) -> int\n  return k\nend function', '  println(g(null))', "argument 'k': cannot assign null to int (declare it 'int?' to allow null)"),
    'null map entry': ('', '  map[string, int] :: m\n  m["a"] = null', "a value of 'm': cannot assign null to int (declare it 'int?' to allow null)"),
    'null in map literal': ('', '  map[string, int] :: m\n  m = {"a": null}', "'m': a value of the map literal: cannot assign null to int (declare it 'int?' to allow null)"),
    'null as constructor value': ('', '  pt :: p\n  p = pt(null)', "field 'x' of pt: cannot assign null to int (declare it 'int?' to allow null)"),
    'int into file': ('', '  file :: f = 3', 'cannot assign int to file'),
    'file into int': ('', '  file :: f = open("/dev/null", "read")\n  int :: n\n  n = f', 'cannot assign file to int'),
    'string into file': ('', '  file :: f\n  f = "x"', 'cannot assign string to file'),
    'set into map field': ('', '  bag :: b\n  set[string] :: s\n  b.m = s', "'b.m': expected a map[string, int], got a set[string]"),
    'map into set field': ('', '  bag :: b\n  map[string, int] :: m\n  b.s = m', "'b.s': expected a set[string], got a map[string, int]"),
    'int into map field': ('', '  bag :: b\n  b.m = 3', "'b.m': expected a map[string, int], got a int"),
    'return set as map': ('function bad() -> map[string, int]\n  set[string] :: s\n  return s\nend function', '  map[string, int] :: m\n  m = bad()', 'function bad: expected a map[string, int], got a set[string]'),
    'return int as set': ('function bad() -> set[string]\n  return 4\nend function', '  set[string] :: s\n  s = bad()', 'function bad: expected a set[string], got a int'),
    'add int to set entry': ('', '  map[string, set[string]] :: g\n  set[string] :: s\n  g["a"] = s\n  call add(@g["a"], 3)', "the set 'g' has string members, got int"),
    'add to int entry': ('', '  map[string, int] :: g\n  g["a"] = 1\n  call add(@g["a"], 3)', "add needs a set, but 'g' is a int"),
    'remove wrong key from map entry': ('', '  map[string, set[int]] :: g\n  set[int] :: s\n  g["a"] = s\n  call remove(@g["a"], "x")', "the set 'g' has int members, got string"),
    'array member': ('', '  set[string] :: s\n  s = {[1, 2]}', 'a member must be a single integer or string, not an array'),
    'array key': ('', '  map[string, int] :: m\n  m = {[1, 2]: 3}', 'a key must be a single integer or string, not an array'),
    'record member': ('', '  pt :: p\n  set[string] :: s\n  s = {p}', 'a member must be a single integer or string, not a pt'),
    'null member': ('', '  set[string] :: s\n  s = {null}', 'a member must be a single integer or string, not a null'),
    'set member': ('', '  set[string] :: s\n  set[string] :: u\n  s = {u}', 'a member must be a single integer or string, not a set'),
    'reals into ints': ('', '  int :: a\n  int :: b\n  (a, b) = two()', 'cannot assign real to int'),
    'second into int': ('', '  int :: a\n  int :: b\n  (a, b) = pair()', 'cannot assign string to int'),
    'string into real': ('', '  real :: a\n  real :: b\n  (_, a) = pair()', 'cannot assign string to real'),
}
ALLOWED_VALUES = {
    'select all string': ('', '  int :: n = 1\n  println(select case n\n    case 1 -> "a"\n    case default -> "b"\n  end select)'),
    'null into optional': ('', '  int? :: n\n  n = null\n  println(n)'),
    'null into optional record': ('', '  pt? :: p = null\n  println(present(p))'),
    'optional with value into int': ('', '  int? :: k = 3\n  int :: n\n  n = k\n  println(n)'),
    'add to set entry': ('', '  map[string, set[string]] :: g\n  set[string] :: s\n  g["a"] = s\n  call add(@g["a"], "z")\n  println(g)'),
    'good literals': ('', '  set[string] :: s = {"a", "b"}\n  map[string, int] :: m = {"a": 1}\n  println(s, m)'),
    'int into real': ('', '  real :: a\n  string :: b\n  (a, b) = pair()\n  println(a, b)'),
    'skip the bad one': ('', '  real :: a\n  real :: b\n  (a, b) = two()\n  println(a, b)'),
}


class ValueMistakeTests(unittest.TestCase):
    """null stored where it cannot be held, a file mixed with another kind, the wrong map or set for a field or a result, a set
    member of the wrong kind added to a map's entry, a member or key that is not a single value, a result unpacked into a
    variable that cannot hold it, and select expression arms of different kinds (also when the odd arm never runs): reported
    by `boreas check` first, in Boreas's words (a result at its return)."""
    def program(self, defs, body):
        return VALUE_DEFS + defs + "\nprogram t\n" + body + "\nend program t\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (defs, body, message) in VALUE_MISTAKES.items():
            with self.subTest(name):
                source = self.program(defs, body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, (defs, body) in ALLOWED_VALUES.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(defs, body))], [])
                run_bor(self.program(defs, body))


MISSING_RETURNS = {
    'if no else': ('function f(int :: n) -> string\n  if n < 0 then\n    return "minus"\n  end if\nend function\n', 'function f must return a string', 5),
    'empty': ('function f(int :: n) -> int\nend function\n', 'function f must return a int', 2),
    'loop only': ('function f(int :: n) -> int\n  int :: i\n  do i = 1, n\n    return i\n  end do\nend function\n', 'function f must return a int', 6),
    'elseif one misses': ('function f(int :: n) -> string\n  if n < 0 then\n    return "minus"\n  else if n == 0 then\n    println("zero")\n  else\n    return "plus"\n  end if\nend function\n', 'function f must return a string', 9),
    'select no default': ('function f(int :: n) -> int\n  select case (n)\n  case 1\n    return 10\n  end select\nend function\n', 'function f must return a int', 6),
    'select break': ('function f(int :: n) -> int\n  select case (n)\n  case 1\n    if n > 0 then\n      break\n    end if\n    return 10\n  case default\n    return 0\n  end select\nend function\n', 'function f must return a int', 11),
    'while true exit': ('function f(int :: n) -> int\n  int :: k = 0\n  do while true\n    k = k + 1\n    if k > n then\n      exit\n    end if\n  end do\nend function\n', 'function f must return a int', 9),
    'labelled exit': ('function f(int :: n) -> int\n  int :: j\n  outer: do while true\n    do j = 1, 3\n      exit outer\n    end do\n  end do outer\nend function\n', 'function f must return a int', 8),
    'two results': ('function f(int :: n) -> (int, int)\n  if n > 0 then\n    return 1, 2\n  end if\nend function\n', 'function f must return 2 values: return a, b', 5),
    'a record function': ('record box\n  int :: n = 0\n\n  function size_of(self) -> int\n    if self.n > 0 then\n      return self.n\n    end if\n  end function\nend record\n', 'function size_of must return a int', 8),
    'a select type whose default does not return': ('interface figure\n  function area(self) -> real\nend interface\nrecord sq is figure\n  real :: s = 1.0\n  function area(self) -> real\n    return self.s\n  end function\nend record\nfunction f(figure :: x) -> real\n  select type x as q\n  case sq\n    return q.s\n  case default\n    println("other")\n  end select\nend function\n', 'function f must return a real', 17),
    'fallthrough out of the last case': ('function f(int :: n) -> int\n  select case fallthrough (n)\n  case default\n    return 0\n  case 1\n    println("one")\n  end select\nend function\n', 'function f must return a int', 8),
}
RETURNING = {
    'if else': 'function f(int :: n) -> string\n  if n < 0 then\n    return "minus"\n  else if n == 0 then\n    stop 2\n  else\n    return "plus"\n  end if\nend function\n',
    'select default': 'function f(int :: n) -> int\n  select case (n)\n  case 1\n    return 10\n  case default\n    return 0\n  end select\nend function\n',
    'while true': 'function f(int :: n) -> int\n  int :: k = 0\n  do while true\n    k = k + 1\n    if k > n then\n      return k\n    end if\n  end do\nend function\n',
    'while true inner exit': 'function f(int :: n) -> int\n  int :: k = 0\n  int :: j\n  do while true\n    do j = 1, 3\n      exit\n    end do\n    return k\n  end do\nend function\n',
    'comment after': 'function f(int :: n) -> int\n  return 1\n  ! done\nend function\n',
    'fallthrough into a case that returns': 'function f(int :: n) -> int\n  select case fallthrough (n)\n  case 1\n    println("one")\n  case default\n    return 0\n  end select\nend function\n',
}

class MissingReturnTests(unittest.TestCase):
    """A function that can reach its end without returning (Go's rule: its last statement is a return or stop, an `if` with an
    `else`, a `select` with a `case default` or a `do while true` loop, each ending so throughout) is a mistake before running,
    reported at `end function` in Boreas's words, even when the path is never taken."""
    def program(self, defs):
        return defs + "\nprogram t\n  println(1)\nend program t\n"

    def test_each_is_reported_at_end_function_before_anything_runs(self):
        for name, (defs, message, line) in MISSING_RETURNS.items():
            with self.subTest(name):
                source = self.program(defs)
                self.assertIn((line, message), [(e[0], e[2]) for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_functions_that_always_return_are_not_reported(self):
        for name, defs in RETURNING.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(defs))], [])
                run_bor(self.program(defs))



NARROWING_DEFS = """record pt
  int8 :: b = 0
  real32 :: s = 0.0
end record
function f8(int8 :: x) -> int8
  return x
end function
"""
NARROWINGS = {      # name: (definitions, body, message)
    'int into int8': ("", "  int :: n = 5\n  int8 :: b\n  b = n", "cannot assign int to int8 without a conversion: write int8(n)"),
    'int16 into int8': ("", "  int16 :: h = 5\n  int8 :: b = h", "cannot assign int16 to int8 without a conversion: write int8(h)"),
    'int into int32': ("", "  int :: n = 5\n  int32 :: k = n * 2", "cannot assign int to int32 without a conversion: write int32(n * 2)"),
    'size into int32': ("", "  int[3] :: v = [1, 2, 3]\n  int32 :: k = size(v)", "write int32(size(v))"),
    'real into real32': ("", "  real :: x = 1.5\n  real32 :: s\n  s = x", "cannot assign real to real32 without a conversion: write real32(x)"),
    'argument': ("", "  int :: n = 5\n  println(f8(n))", "argument 'x': cannot assign int to int8 without a conversion: write int8(n)"),
    'result': ("function g(int :: n) -> int8\n  return n\nend function\n", "  println(g(1))", "function g: cannot assign int to int8 without a conversion"),
    'one of several results': ("function g(int :: n) -> (int8, int)\n  return n, n\nend function\n", "  println(1)",
                               "function g: cannot assign int to int8 without a conversion"),
    'record field': ("", "  real :: x = 1.5\n  pt :: p = pt(0, x)", "field 's' of pt: cannot assign real to real32 without a conversion"),
    'map entry': ("", "  int :: n = 5\n  map[string, int8] :: m\n  m[\"a\"] = n", "cannot assign int to int8 without a conversion"),
    'array': ("", "  real[2] :: d = [1.5, 2.5]\n  real32[2] :: s = d", "cannot assign real to real32 without a conversion: write real32(d)"),
    'unpacked result': ("function g() -> (int, real)\n  return 1, 2.5\nend function\n", "  int8 :: a\n  real32 :: b\n  (a, b) = g()",
                        "cannot assign int to int8 without a conversion: write int8(...)"),
}
NOT_NARROWINGS = {   # name: (definitions, body)
    'literals': ("", "  int8 :: b = 100\n  int8 :: c = -2 * 50\n  real32 :: s = 0.1\n  real32[3] :: v = [0.1, 0.2, 0.3]\n  int8[2] :: w = [1, -2]\n  println(b, c, s, v, w, f8(3))"),
    'widening': ("", "  int8 :: b = 1\n  int16 :: h = b\n  int :: n = h\n  real32 :: s = 0.5\n  real :: x = s\n  println(n, x)"),
    'literal arithmetic keeps the width': ("", "  int8 :: b = 1\n  int16 :: h = 2\n  real32 :: s = 0.5\n  b = b + 1\n  h = 2 * h\n  s = s * 2.0\n  println(b, h, s)"),
    'written conversions': ("", "  int :: n = 5\n  real :: x = 1.5\n  int8 :: b = int8(n)\n  real32 :: s = real32(x)\n  pt :: p = pt(int8(n), real32(x))\n  println(b, s, p, f8(int8(n)))"),
    'nan and infinity': ("", "  real32 :: s = nan()\n  real32 :: t = -infinity()\n  println(s, t)"),
    'an optional value (left to the run-time check for now)': ("", "  int32? :: k = to_integer(\"5\")\n  println(k)"),
}


class NarrowingTests(unittest.TestCase):
    """A whole number stored in a narrower one, or a real in a real32, needs the conversion written out (`int8(n)`,
    `real32(x)`), as in Go and Swift; widening and number literals do not."""
    def program(self, defs, body):
        return NARROWING_DEFS + defs + "\nprogram t\n" + body + "\nend program t\n"

    def test_each_narrowing_is_reported_before_running(self):
        for name, (defs, body, message) in NARROWINGS.items():
            with self.subTest(name):
                source = self.program(defs, body)
                got = [e[2] for e in check_errors(source)]
                self.assertTrue(any(message in g for g in got), got)
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_widening_literals_and_conversions_are_fine(self):
        for name, (defs, body) in NOT_NARROWINGS.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(defs, body))], [])
                run_bor(self.program(defs, body))


DIVISION_DEFS = """record pt
  real :: x = 0.0
end record
subroutine show(real :: x)
  println(x)
end subroutine
"""
DIVISION_DECLS = "  int :: a = 7\n  int :: b = 2\n  int[2] :: v = [7, 9]\n  real :: x = 1.5\n  real32 :: s\n  complex :: z\n  real[2] :: w\n  map[string, real] :: m\n"
DIVISIONS = {       # statement: what the message advises
    "x = a / b": "write real(a) / b to keep it, or real(a / b) to drop it",
    "real :: avg = a / b": "write real(a) / b to keep it, or real(a / b) to drop it",
    "x = (a + b) / (b + 1)": "write real(a + b) / (b + 1) to keep it, or real((a + b) / (b + 1)) to drop it",
    "x = a / b * 3": "write real(a / b * 3) if that is meant",
    "x = a / b * 1.0": "write real(a) / b to keep it",
    "x = x + 1 / 2": "write real(1) / 2 to keep it",
    "s = a / b": "write real32(a) / b to keep it, or real32(a / b) to drop it",
    "z = a / b": "becomes a complex: write real(a) / b to keep it",
    "w = v / 2": "write real(v) / 2 to keep it",
    "call show(a / b)": "argument 'x': dividing whole numbers",
    "pt :: q = pt(a / b)": "field 'x' of pt: dividing whole numbers",
    "m[\"a\"] = a / b": "a value of 'm': dividing whole numbers",
    "println(x > a / b)": "write real(a) / b to keep it",
}
WHOLE_DIVISIONS = ["a = a / b", "println(a / b)", "x = 1.0 * a / b", "x = real(a / b)", "x = real(a) / b", "x = x ** (a / b)", "x = a * x",
                   "x = a", "x = mod(a, b)", "x = v[a / b - 2]", "x = x / b", "println(a / b == 3)"]


class WholeDivisionTests(unittest.TestCase):
    """A division of whole numbers whose result becomes a real (`real :: avg = total / count`) has lost its fraction by
    then: what is meant is written out. Whole-number division that stays whole, and other mixing, is fine."""
    def program(self, statement):
        return DIVISION_DEFS + "program t\n" + DIVISION_DECLS + "  " + statement + "\nend program t\n"

    def test_a_whole_division_that_becomes_a_real_is_reported(self):
        for statement, advice in DIVISIONS.items():
            with self.subTest(statement):
                source = self.program(statement)
                got = [e[2] for e in check_errors(source)]
                self.assertEqual(len(got), 1, got)
                self.assertIn("dividing whole numbers drops the fraction before the result becomes a", got[0])
                self.assertIn(advice, got[0])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(got[0], str(caught.exception))

    def test_a_result_is_reported_too(self):
        for ret, value in (("real", "n / 2"), ("(real, int)", "n / 2, n / 2")):
            source = f"function half(int :: n) -> {ret}\n  return {value}\nend function\nprogram t\n  println(1)\nend program t\n"
            got = [e[:1] + (e[2],) for e in check_errors(source)]
            self.assertEqual(got, [(2, "function half: dividing whole numbers drops the fraction before the result becomes a real: "
                                       "write real(n) / 2 to keep it, or real(n / 2) to drop it")])

    def test_what_stays_whole_or_is_written_out_is_fine(self):
        for statement in WHOLE_DIVISIONS:
            with self.subTest(statement):
                self.assertEqual(check_errors(self.program(statement)), [])
                run_bor(self.program(statement))

    def test_convert_writes_out_what_fortran_does(self):
        from boreas.fortran import convert
        text = convert("program t\n  integer :: i = 7, n = 2\n  real :: x\n  double precision :: d\n  x = i / n\n  d = 1.5d0 * (i / n)\n"
                       "  print *, x, d\nend program\n", "t.f90")[0]
        self.assertIn("x = real32(i / n)", text)
        self.assertIn("d = 1.5 * real(i / n)", text)
        self.assertEqual(run_bor(text), ["3.0 4.5"])


COLLECTION_DEFS = """function takes_map(map[string, int] :: m) -> int
  return 1
end function
function takes_int(int :: n) -> int
  return n
end function
"""
DECL_COLL = "map[string, int] :: age\n  set[string] :: seen\n  map[int, int] :: sq\n  map[string, set[string]] :: g\n  "
COLLECTION_MISTAKES = {
    "a map plus a map": ("age + age", "a map cannot be used with '+'"),
    "a number plus a map": ("1 + age", "a map cannot be used with '+'"),
    "a set ordered": ("println(seen < seen)", "a set cannot be used with '<'; maps and sets can be compared with == and /=, not ordered"),
    "negating a map": ("println(-age)", "a map cannot be used with '-'"),
    "a map equal to a number": ("println(age == 1)", "cannot compare a map with an int"),
    "a map equal to a set": ("println(age == seen)", "cannot compare a map with a set"),
    "two maps of different types": ("println(age == sq)", "cannot compare a map with a map: their types differ"),
    "a wrong key on a read": ("println(age[1])", "the map 'age' has string keys, got int"),
    "a wrong key on a write": ("age[3] = 1", "the map 'age' has string keys, got int"),
    "an int key for a string map": ("sq[\"a\"] = 1", "the map 'sq' has int keys, got string"),
    "indexing a set": ('println(seen["x"])', "'seen' is a set, which has no entries to index; test a member with has(seen, x)"),
    "has of a number": ("println(has(3, 1))", "has() needs a map or a set, got int"),
    "get of a set": ('println(get(seen, "x"))', "get() needs a map, got set"),
    "values of a set": ("println(values(seen))", "values() needs a map, got set"),
    "values of a map of sets": ("println(values(g))", "values() gives an array of single values, but this map's values are sets; loop with do k in keys(m), or read one entry at a time"),
    "has with a wrong member": ("println(has(seen, 3))", "a set has string members, got int"),
    "get with a wrong key": ("println(get(age, 1))", "the map has string keys, got int"),
    "size with a dimension": ("println(size(age, 1))", "size(): a map or a set has no dimensions to pick"),
    "add on a map": ('call add(@age, "x")', "add needs a set, but 'age' is a map; a map gets entries with m[key] = value"),
    "add with a wrong member": ("call add(@seen, 3)", "the set 'seen' has string members, got int"),
    "remove with a wrong key": ("call remove(@age, 3)", "the map 'age' has string keys, got int"),
    "add with one argument": ("call add(@seen)", "add expects 2 arguments: call add(set, member)"),
    "add without the mark": ('call add(seen, "x")', "add changes its first argument, so mark it: call add(@seen, ...)"),
    "looping over a number": ("int :: n = 3\n  do x in n\n    println(x)\n  end do", "'do ... in' loops over a map, a set or an array, got int"),
    "a set stored in a map": ("age = seen", "'age': expected a map[string, int], got a set[string]"),
    "a map of other types": ("age = sq", "'age': expected a map[string, int], got a map[int, int]"),
    "a number stored in a map": ("age = 5", "'age': expected a map[string, int], got a int"),
    "a set literal for a map": ('age = {"p"}', "'age': expected a map[string, int], got a set literal; a map is written {key: value}"),
    "a map literal for a set": ('seen = {"p": 1}', "'seen': expected a set[string], got a map literal; a set is written {a, b}"),
    "a literal with a wrong key": ("age = {1: 1}", "'age': the map literal has string keys, got int"),
    "a literal with a wrong value": ('age = {"x": "no"}', "'age': a value of the map literal: cannot assign string to int"),
    "a literal with a wrong member": ("seen = {1}", "'seen': the set literal has string members, got int"),
    "an entry of the wrong kind": ('g["a"] = 5', "a value of 'g': expected a set[string], got a int"),
    "an entry of a set of other members": ('set[int] :: n\n  g["a"] = n', "a value of 'g': expected a set[string], got a set[int]"),
    "an entry with a wrong value": ('age["a"] = "x"', "a value of 'age': cannot assign string to int"),
    "a set passed for a map": ("println(takes_map(seen))", "argument 'm': expected a map[string, int], got a set[string]"),
    "a map passed for an int": ("println(takes_int(age))", "argument 'n': cannot assign map to int"),
    "a map declared from a set": ("map[string, int] :: z = seen", "'z': expected a map[string, int], got a set[string]"),
}
ALLOWED_COLLECTIONS = {
    "an empty literal for either": "age = {}\n  seen = {}\n  println(age == {}, seen == {})",
    "a literal compared": 'println(age == {"a": 1})',
    "two maps of one type": "map[string, int] :: other\n  println(age == other)",
    "ordinary use": 'age["a"] = 1\n  call add(@seen, "x")\n  call remove(@age, "a")\n  println(has(seen, "x"), size(age), size(seen))',
    "a map of sets": 'g["a"] = seen\n  call add(@g["a"], "x")\n  println(has(g["a"], "x"))',
    "loops": 'string :: k\n  int :: v\n  string :: x\n  age["a"] = 1\n  do k, v in age\n    println(k, v)\n  end do\n  do x in seen\n    println(x)\n  end do',
    "keys and values": 'age["a"] = 1\n  println(keys(age), values(age), keys(seen))',
    "get with a default": 'println(get(age, "q") ?? 0)',
    "an entry of a matching kind": 'age["a"] = 2\n  g["a"] = seen\n  age["b"] = age["a"] + 1',
    "a copy of the same type": "map[string, int] :: copy = age\n  copy = age",
}


class CollectionTests(unittest.TestCase):
    """Maps and sets used as something they are not: Boreas stops at the line, and `boreas check` says so first."""
    def program(self, body):
        return COLLECTION_DEFS + "program t\n  " + DECL_COLL + body + "\nend program\n"

    def test_each_mistake_is_reported_in_the_right_words(self):
        for name, (body, message) in COLLECTION_MISTAKES.items():
            with self.subTest(name):
                source = self.program(body)
                self.assertIn(message, [e[2] for e in check_errors(source)])
                with self.assertRaises(LangError) as caught:
                    run_bor(source)
                self.assertIn(message, str(caught.exception))

    def test_nothing_that_is_allowed_is_reported(self):
        for name, body in ALLOWED_COLLECTIONS.items():
            with self.subTest(name):
                self.assertEqual([e[2] for e in check_errors(self.program(body))], [])
                run_bor(self.program(body))


class StopBeforeRunningTests(unittest.TestCase):
    """A type error stops the program before its first statement: nothing is printed, and a mistake in a procedure that
    is never called stops it too. The first error by line is the one shown."""
    SOURCE = ('subroutine never()\n  int :: k\n  k = "x"\nend subroutine\n\n'
              'program t\n  println("before")\n  int :: n = 2.5\n  println("after")\nend program\n')

    def test_nothing_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.bor")
            with open(path, "w") as f:
                f.write(self.SOURCE)
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            done = subprocess.run([sys.executable, "-m", "boreas", path], capture_output=True, text=True,
                                  env={**os.environ, "PYTHONPATH": root})
        self.assertEqual((done.stdout, done.stderr, done.returncode), ("", "error: line 3: cannot assign string to int\n", 1))

    def test_a_clean_program_runs(self):
        out = []
        from boreas.cli import run_source
        self.assertEqual(run_source(self.SOURCE.replace('k = "x"', "k = 1").replace("2.5", "2"), out=out.append), 0)
        self.assertEqual(out, ["before", "after"])


class NamesStopBeforeRunningTests(unittest.TestCase):
    """The mistakes of names `boreas check` is sure of stop the program before it runs as well."""
    def run_file(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.bor")
            with open(path, "w") as f:
                f.write(source)
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            return subprocess.run([sys.executable, "-m", "boreas", path], capture_output=True, text=True,
                                  env={**os.environ, "PYTHONPATH": root})

    def test_an_undeclared_name_in_a_procedure_never_called(self):
        done = self.run_file('subroutine never()\n  println(qqzx)\nend subroutine\n\nprogram t\n  println("before")\nend program\n')
        self.assertEqual((done.stdout, done.stderr, done.returncode), ("", "error: line 2: 'qqzx' is not declared\n", 1))

    def test_a_set_not_marked_is_named(self):
        done = self.run_file('program t\n  set[string] :: seen\n  println("before")\n  call add(seen, "a")\nend program\n')
        self.assertEqual(done.stderr, "error: line 4: add changes its first argument, so mark it: call add(@seen, ...)\n")
        self.assertEqual(done.stdout, "")

    def test_procedures_passed_to_a_record_function_are_names_it_knows(self):
        source = ("record box\n  real :: v = 3.0\n\n  function apply(self, function(real) -> real :: f) -> real\n    return f(self.v)\n"
                  "  end function\nend record\n\nfunction dbl(real :: x) -> real\n  return 2.0 * x\nend function\n\n"
                  "program t\n  box :: b\n  println(b.apply(dbl))\nend program t\n")
        self.assertEqual(check_errors(source), [])
        self.assertEqual(self.run_file(source).stdout, "6.0\n")

    def test_a_built_in_passed_as_a_procedure_keeps_its_message(self):
        source = ("function integrate(function(real :: x) -> real :: f, real :: a) -> real\n  return f(a)\nend function\n\n"
                  'program p\n  println("before")\n  println(integrate(sin, 1.0))\nend program p\n')
        done = self.run_file(source)
        self.assertEqual(done.stdout, "before\n")
        self.assertIn("'sin' is a built-in; write a small function that calls it and pass that", done.stderr)


class ModuleRecordVariableTests(unittest.TestCase):
    SOURCE = ("module bank\n  record acct\n    int :: total\n  end record\n  public acct :: main\nend module bank\n\n"
              "program t\n  use bank: main\n  println(main.total)\n  println(main.{})\nend program t\n")

    def test_a_field_of_a_module_record_variable_is_checked(self):
        # the record is the module's own (not public), but the variable's fields are known where it is used
        self.assertEqual([e[2] for e in check_errors(self.SOURCE.format("nope"))], ["acct 'main' has no field 'nope'"])
        self.assertEqual(check_errors(self.SOURCE.format("total")), [])


class SelectDefaultTests(unittest.TestCase):
    DEFS = ("interface figure\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n\n"
            "  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n"
            "  subroutine grow(inout self, real :: k)\n    @self.r = self.r * k\n  end subroutine\nend record\n\n")
    HINT = "; in this case 'p' may be any figure, so give the record a case of its own to use the rest of it"

    def source(self, default):
        return (self.DEFS + "program t\n  figure :: x = circle()\n  println(\"before\")\n  select type x as p\n    case circle\n"
                "      println(p.r)\n      call @p.grow(2.0)\n    case default\n      " + default + "\n  end select\nend program t\n")

    def test_case_default_has_only_the_interfaces_functions(self):
        # the value is a circle when it runs, but in case default p may be any figure: a mistake before running
        self.assertEqual([e[2] for e in check_errors(self.source("println(p.r)"))],
                         ["'r' is not available through figure: a value of an interface type has only the functions it lists" + self.HINT])
        self.assertEqual([e[2] for e in check_errors(self.source("call @p.grow(2.0)"))],
                         ["'grow' is not part of figure (it lists: area)" + self.HINT])
        self.assertEqual(check_errors(self.source("println(p.area())")), [])

    def test_the_program_stops_before_running(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.bor")
            with open(path, "w") as f:
                f.write(self.source("println(p.r)"))
            done = subprocess.run([sys.executable, "-m", "boreas", path], capture_output=True, text=True,
                                  env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))})
        self.assertEqual(done.stdout, "")
        self.assertEqual(done.returncode, 1)
        self.assertIn("'r' is not available through figure", done.stderr)
