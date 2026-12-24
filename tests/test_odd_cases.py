"""Small gaps closed together: a `dim` that is a variable, loops over interface values and loop variables of other kinds, `select`
expressions of any type, map and set literals that stand alone, text() of anything println can show, matrices of interface values,
functions that move the elements of an array of records, loops that change what they walk. Each program is run compiled and by the
interpreter, and the two must agree."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import same_as_interpreter, same_or_rejected

DEFS = """interface figure
  function area(self) -> real
end interface
record sq is figure
  real :: s
  function area(self) -> real
    return self.s * self.s
  end function
end record
record ci is figure
  real :: r
  string :: name = "a circle with a long name"
  function area(self) -> real
    return 3.0 * self.r
  end function
end record
record pt
  int :: x
  int :: y = 0
end record
record box
  figure[2, 2] :: g
  int :: k
end record
record row
  figure[3] :: fs
  map[string, int[]] :: h
end record
function total(figure[,] :: m) -> real
  figure :: f
  real :: t = 0.0
  do f in m
    t = t + f.area()
  end do
  return t
end function
subroutine put(inout figure[,] :: m)
  @m[1, 2] = ci(9.0, "put")
end subroutine
subroutine start(out figure[,] :: m)
  @m = sq(7.0)
end subroutine
function mk() -> map[string, int]
  map[string, int] :: r
  r["a"] = 1
  r["b"] = 2
  return r
end function
"""
FILL = 'figure[2, 2] :: m = [sq(1.0), ci(2.0, "x"); ci(3.0), sq(4.0)]'


def program(*lines):
    return DEFS + "program t\n" + "\n".join("  " + x for x in lines) + "\nend program\n"


STATE = """module st
  public int :: g = 1
  public int[2] :: ga = [1, 2]
  public interface shp
    subroutine grow(inout self, inout int :: k)
  end interface
  public record ra is shp
    int :: x = 0
    subroutine grow(inout self, inout int :: k)
      @k = k + g
    end subroutine
  end record
  public subroutine uses(inout int :: a)
    @a = 5
    println(g)
  end subroutine
  public subroutine clean(inout int :: a)
    @a = a + 5
  end subroutine
  public function peek() -> int
    return g
  end function
  public subroutine deep(out int :: a)
    @a = peek()
  end subroutine
  public subroutine arr(inout int[] :: a)
    @a[1] = 5
    println(size(ga))
  end subroutine
  public subroutine one(inout int :: a)
    @a = ga[2]
  end subroutine
  public subroutine run(inout int :: a, subroutine(inout int) :: f)
    call f(@a)
  end subroutine
end module
subroutine local(inout int :: a)
  int :: g = 3
  @a = g
end subroutine
"""


class OddCases(unittest.TestCase):
    def out(self, *lines):
        """What the lines print, as a main program; the same lines must also do the same inside a subroutine."""
        inside = same_as_interpreter(self, DEFS + "subroutine all()\n" + "\n".join("  " + x for x in lines)
                                     + "\nend subroutine\nprogram t\n  int :: g\n  g = 1\n  call all()\nend program\n")
        self.assertEqual(inside.returncode, 0, inside.stderr)
        r = same_as_interpreter(self, program(*lines))
        self.assertEqual(inside.stdout, r.stdout)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def stops(self, message, *lines):
        r = same_or_rejected(self, program(*lines))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stderr)

    def test_a_dimension_known_only_when_it_runs(self):
        arrays = ["int[2, 2] :: a = [1, 2; 3, 4]", "int[3] :: v = [1, 2, 3]", "logical[2, 2] :: b = [true, false; true, true]",
                  "int[2, 2, 2] :: c = 5", "int :: i", "int? :: o = 1"]
        calls = ["sum(a, i)", "maxval(a, i)", "product(c, i)", "any(b, i)", "count(b, i)", "size(a, i)", "ubound(a, i)", "lbound(a, i)",
                 "maxloc(a, i)", "findloc(a, 3, i)", "cshift(a, 1, i)", "spread(v, i, 2)", "sum(v, o ?? 1)"]
        self.out(*arrays, "do i = 1, 2", *(f"  println({c})" for c in calls), "end do")
        for call in ("sum(a, i)", "size(a, i)", "cshift(a, 1, i)", "spread(v, i, 2)", "maxloc(c, i)"):
            with self.subTest(call):
                self.stops("dimension must be 1..", *arrays, "i = 4", f"println({call})")
        self.stops("dimension must be 1..2", *arrays, "println(sum(a, 3))")
        self.stops("sum()", *arrays, "println(sum(a, true))")

    def test_loops(self):
        out = self.out('figure[3] :: fs = [sq(1.0), ci(2.0), sq(3.0)]', "figure :: f", "row :: w", "sq[2] :: ss = [sq(5.0), sq(6.0)]", "pt[2] :: ps = [pt(1), pt(2)]",
                       "pt? :: q", "int8[2] :: small = [1, 2]", "real :: x", "int? :: o", "int8 :: i1", "string :: k", "int :: n", "int :: j = 1",
                       "do f in fs", "  fs[3] = sq(9.0)", "  println(f.area())", "end do", "do f in ss", "  println(f)", "end do",
                       "w.fs = fs", "do f in w.fs[2:1:-1]", "  println(f)", "end do", "do q in ps", "  ps[2].x = 9", "  println(q)", "end do",
                       "do x in small", "  println(x)", "end do", "do o in small", "  println(o)", "end do", "do i1 in {1, 2}", "  println(i1)", "end do",
                       "do k, n in mk()", "  println(k, n)", "end do",
                       "do n in select case j", "    case 1 -> {5, 6}", "    case default -> {1}", "  end select", "  println(n)", "end do")
        self.assertTrue(out.startswith("1.0\n6.0\n9.0\n"), out)
        self.stops("loop variable 'i1' takes the member of the array, but cannot assign int to int8; declare it as int :: i1",
                   "int[2] :: v", "int8 :: i1", "do i1 in v", "  println(i1)", "end do")
        self.stops("loop variable 'x' takes the member of the array, but", "int[2] :: v", "int[2] :: x", "do x in v", "  println(x)", "end do")
        self.stops("cannot assign ? to figure", "figure[2] :: fs", "figure :: f", "fs[1] = sq(1.0)", "do f in fs", "  println(f.area())", "end do")

    def test_a_loop_walks_a_copy(self):
        out = self.out('map[string, int[]] :: m = {"a": [1, 2], "b": [3, 4]}', 'map[string, set[int]] :: g = {"a": {1}, "b": {2}}', "row :: w", "int[2] :: v = [1, 2]",
                       "int[2] :: u", "set[int] :: s", "string :: k",
                       "do k, u in m", '  m["b"][1] = 9', "  println(k, u)", "end do", "do k, s in g", '  call add(@g["b"], 7)', "  println(k, s)", "end do",
                       'do k, u in {"a": v, "b": v}', "  v[1] = v[1] + 1", "  println(k, u)", "end do",
                       "w.h = m", "do k, u in w.h", '  w.h["b"][2] = 0', "  println(k, u)", "end do", "println(m, g, v)")
        self.assertEqual(out, "a [1, 2]\nb [3, 4]\na {1}\nb {2}\na [1, 2]\nb [1, 2]\na [1, 2]\nb [9, 4]\n"
                              "{a: [1, 2], b: [9, 4]} {a: {1}, b: {2, 7}} [3, 2]\n")

    def test_select_expressions(self):
        cases = [("pt", "pt(1)", "pt(3, 4)"), ("pt?", "pt(1)", "null"), ("int?", "3", "null"), ("figure", "sq(1.0)", "ci(2.0)"), ("figure[2]", "[sq(1.0), ci(1.0)]", "fs"),
                 ("int[2]", "[1, 2]", "[3, 4]"), ("real[2]", "[1, 2]", "[3.5, 4.0]"), ("set[int]", "{1}", "{2, 3}"), ("map[string, int]", '{"a": 1}', "mk()"),
                 ("string", '"one"', '"another"'), ("pt[1]", "[pt(1)]", "[pt(2)]"), ("real", "1", "2.5")]
        lines = ["int :: k", "figure[2] :: fs = [ci(1.0), sq(2.0)]", *(f"{t} :: v{n}" for n, (t, _, _) in enumerate(cases)), "do k = 1, 2"]
        for n, (_, a, b) in enumerate(cases):
            lines += [f"  v{n} = select case k", f"    case 1 -> {a}", f"    case default -> {b}", "  end select", f"  println(v{n})"]
        self.out(*lines, "end do", "println(select case k", "  case 1 -> pt(1)", "  case default -> null", "end select)")
        for arms, message in ((("v", "3"), "must all be single values, or all arrays"), (("pt(1)", "sq(1.0)"), "have different types (pt and sq)"),
                              (("v", "null"), "an array cannot be null"), (("null", "null"), "every arm of the select expression is null"),
                              (('"a"', "k"), "have different types")):
            with self.subTest(arms):
                self.stops(message, "int :: k = 1", "int[2] :: v", "println(select case k", f"  case 1 -> {arms[0]}", f"  case default -> {arms[1]}", "end select)")

    def test_literals_that_stand_alone(self):
        self.assertEqual(self.out('println({"a": 1, "b": 2.5}, {3, 4}, {1, 2} == {2, 1})', 'println(has({"a": 1}, "a"), get({"a": 1}, "b") ?? 5, size({"a": 1}))',
                                  'println(keys({"z": 1.5, "a": 2}), values({"z": 1.5, "a": 2}), keys({3: 1}))', 'println(text({"a": [1, 2]}) + text({1}))',
                                  'println(get({"a": {1}}, "a") ?? {2, 3}, get({"a": [1]}, "b") ?? [2, 3], get({"a": [1]}, "a"))'),
                         "{a: 1.0, b: 2.5} {3, 4} true\ntrue 5 1\n[z, a] [1.5, 2.0] [3]\n{a: [1, 2]}{1}\n{1} [2, 3] [1]\n")
        for literal, message in (('{"a": 1, "b": true}', "the values of a map literal have different types (int and logical)"),
                                 ('{"a": 1, 2: 1}', "the keys of a map literal must be all whole numbers or all text"), ('{1, "a"}', "the members of a set literal"),
                                 ('{"a": pt(1)}', "not a pt"), ('{"a": [1], "b": 2}', "the values of a map literal must all be single values"), ("{}", "nothing here says what '{}' holds"),
                                 ('{"a": null}', "a map cannot hold null"), ('{"a": x, "b": 1.5}', "the literal 1.5 cannot be an int like the other values")):
            with self.subTest(literal):
                self.stops(message, "int :: x = 1", f"println({literal})")

    def test_a_fallback_has_the_type_of_the_left_side(self):
        self.assertEqual(self.out("map[string, set[int]] :: g", "set[int] :: s = {4}", 'println(get(g, "a") ?? {1}, get(g, "a") ?? {}, get(g, "a") ?? s, get(g, "a") ?? get(g, "b") ?? {2})'),
                         "{1} {} {4} {2}\n")
        for e, message in (('o ?? "x"', "the two sides of '??' must have the same type: the left side is an int, the right side a string"),
                           ("o ?? 2.5", "the fallback of ??: cannot assign real to int"), ('get(g, "a") ?? 5', "the left side is a set, the right side an int"),
                           ('get(g, "a") ?? {"x"}', "the fallback of ??"), ("null ?? 5", "the left side of '??' is null"), ("o ?? null", "a fallback of null changes nothing")):
            with self.subTest(e):
                self.stops(message, "int? :: o", "map[string, set[int]] :: g", f"println({e})")

    def test_text_and_lists_of_what_may_be_absent(self):
        self.assertEqual(self.out("pt? :: p = pt(1, 2)", "pt? :: q", "figure :: f = sq(2.0)", "string :: s = text(p) + text(q) + text(f) + text([pt(3)]) + text(null)", "println(s, len(s))",
                                  "println([p, q], [q, pt(5), null], [p, p; q, q])", "println(text(mk()), text(ci(1.0)))"),
                         "pt(x=1, y=2)nullsq(s=2.0)[pt(x=3, y=0)]null 43\n[pt(x=1, y=2), null] [null, pt(x=5, y=0), null] [[pt(x=1, y=2), pt(x=1, y=2)], [null, null]]\n"
                         "{a: 1, b: 2} ci(r=1.0, name=a circle with a long name)\n")

    def test_matrices_of_interface_values(self):
        self.out(FILL, "figure[2, 2] :: n", "figure[2] :: v", "figure :: f", "figure[2, 2, 2] :: q", "box :: b", "sq[2, 2] :: ss = sq(3.0)", "println(m, m[1, 2], m[2, 1].area(), total(m))",
                 "n = m", "n[1, 1] = ci(5.0)", "println(m, n)", "v = m[:, 2]", "println(v, m[2:1:-1, :], m[1, :])", "m[1, :] = [sq(8.0), sq(9.0)]", "m[:, 1] = sq(6.0)", "println(m)",
                 "m = m[2:1:-1, :]", "println(m, transpose(m), flatten(m), reshape(m, [4]), cshift(m, 1), cshift(m, -1, 2))", "println(size(m), size(m, 1), shape(m), ubound(m), text(m))",
                 "call put(@m)", "println(m)", "call put(@m[1:2, 1:2])", "call start(@n)", "println(n, total([sq(1.0), ci(2.0); ci(1.0), sq(3.0)]), total(ss))", "m = ss", "println(m)",
                 "b.g = m", "b.g[1, 2] = ci(1.0)", "call put(@b.g)", "println(b, b.g[2, :], total(b.g))", "b = box([sq(1.0), ci(2.0); ci(1.0), sq(3.0)], 4)", "println(b)",
                 "q = sq(1.0)", "q[1, 2, 1] = ci(4.0)", "println(q, q[1, :, :], total(q[:, 1, :]))", "f = m[1, 2]", "m[1, 2] = sq(0.0)", "println(f)",
                 "if m[1, 1] is sq as z then", "  println(z.s)", "end if")
        self.stops("index 3 out of bounds 1..2 in dimension 1", FILL, "println(m[3, 1])")
        self.stops("an element of 'm' is used before it is assigned", "figure[2, 2] :: m", "println(m[1, 1].area())")
        self.stops("array shape mismatch", FILL, "figure[2] :: v", "v = m")
        self.stops("an element may be another record", FILL, "sq[2, 2] :: s", "s = m")
        self.stops("records cannot be used with '=='", FILL, "println(m == m)")
        self.stops("field 'g' of box is an array of shape (2, 2), got shape (2)", "box :: b = box([sq(1.0), sq(2.0)], 3)", "println(b)")

    def test_functions_that_move_records(self):
        self.out("pt[2, 2] :: a = [pt(1), pt(2); pt(3), pt(4)]", FILL, "println(transpose(a), flatten(a), cshift(a, 1), reshape(a, [4, 1]), shape(a))",
                 "println(pack(a, [true, false; true, true]), spread(a[1, :], 2, 3), spread(pt(7), 1, 2))", "println(pack(m, true), spread(m[1, :], 1, 2), merge(m, m[2:1:-1, :], [true, false; false, true]))",
                 "println(merge(pt(1), pt(2), false), merge(pt(1), [pt(3), pt(4)], [true, false]), merge(ci(1.0), ci(2.0), true))")

        self.stops("merge(): both values must have the same type, got sq and ci", "println(merge(sq(1.0), ci(2.0), true))")

    def test_a_row_of_interface_values_in_a_record(self):
        self.out("row :: w", "figure[2] :: v", "w.fs = [sq(1.0), ci(2.0), sq(3.0)]", "println(w.fs[3:1:-1])", "v = w.fs[2:3]", "println(v)", "w.fs[2:3] = [ci(5.0), sq(6.0)]", "w.fs[1:2] = w.fs[2:3]", "println(w)")

    def test_where_works_its_mask_out_once(self):
        for mask in ("logical[3] :: mk = [true, false, true]", "allocatable logical[] :: mk\n  mk = [true, false, true]"):
            with self.subTest(mask):
                self.assertEqual(self.out(mask, "int[3] :: v = [1, 2, 3]", "where mk then", "  mk = false", "  v = 0", "elsewhere", "  v = 5", "end where", "println(v, mk)"),
                                 "[0, 5, 0] [false, false, false]\n")

    def test_mistakes_reported_before_running(self):
        for message, *lines in (("'v' is not a map, so it takes one subscript list", "int[2] :: v", "println(v[1][2])"), ("cannot assign a figure to sq: it may be another record", "figure :: f = sq(1.0)", "sq :: s", "s = f"),
                                ("upper(): needs a string, got array", 'string[2] :: s = ["a", "b"]', "println(upper(s))"),
                                ("an entry of 'm' is one int, not an array", 'map[string, int] :: m', 'println(m["a"][1])')):
            with self.subTest(message):
                self.stops(message, 'println("ran")', *lines)

    def test_a_subscript_of_a_single_value_stops_when_it_is_reached(self):
        defs = 'function f(int :: v) -> int\n  println("in")\n  return v[1] + 1\nend function\n'
        r = same_as_interpreter(self, defs + "program t\n  int :: k = 2\n  println(f(k))\nend program\n")
        self.assertEqual((r.stdout, r.stderr), ("in\n", "error: line 3: 'v' is not an array\n"))

    def test_findloc_and_powers(self):
        self.out("int8[2] :: a = [1, 2]", "real32[2] :: r = [1.0, 2.5]", "complex[2] :: z = cmplx(2.0, 0.0)", "int? :: o = 2", "int? :: none", "real32 :: x = 2.0",
                 "println(findloc(a, 2.0), findloc(r, 1), findloc(z, 2), findloc(a, o), findloc(a, 1.5))", "println(abs(z[1] ** x - cmplx(4.0, 0.0)) < 0.001)")

    def test_a_module_variable_passed_to_a_procedure_that_uses_it(self):
        def state(*lines):
            return STATE + "program t\n  use st: g, ga, ra, shp, uses, clean, deep, arr, one, run\n" + "\n".join("  " + x for x in lines) + "\nend program\n"
        for lines, out in ((["call clean(@g)", "println(g)"], "6\n"), (["call run(@g, clean)", "println(g)"], "6\n"), (["call local(@g)", "println(g)"], "3\n"),
                           (["int :: k", "call run(@k, uses)", "call run(@g, clean)", "println(g, k)"], "1\n6 5\n"), (["int :: k", "call uses(@k)"], "1\n")):
            with self.subTest(lines):                             # (`run` uses g only when it is handed a procedure that does)
                r = same_as_interpreter(self, state(*lines))
                self.assertEqual((r.returncode, r.stdout), (0, out))
        for lines, message in ((["call uses(@g)"], "'g' is passed as inout to uses, which also uses it directly (line 15)"),
                               (["call deep(@g)"], "'g' is passed as out to deep, which also uses it through peek (line 21)"),
                               (["call arr(@ga)"], "'ga' is passed as inout to arr"), (["call one(@ga[1])"], "'ga' is passed as inout to one"),
                               (["call run(@g, uses)"], "'g' is passed as inout to run, which also uses it through uses (line 15)"),
                               (["ra :: r", "call @r.grow(@g)"], "'g' is passed as inout to grow"), (["shp :: r = ra()", "call @r.grow(@g)"], "'g' is passed as inout to grow")):
            with self.subTest(lines):
                r = same_or_rejected(self, state('println("ran")', *lines))
                self.assertEqual(r.stdout, "")
                self.assertIn(message, r.stderr)

    def test_one_name_has_one_type(self):
        self.assertEqual(self.out("if 1 > 2 then", "  int[3] :: s", "else", "  int[2] :: s = 4", "  println(s)", "end if"), "[4, 4]\n")
        for one, two in (("int", "real"), ("int", "int?"), ("map[string, int]", "set[int]"), ("int[2]", "int")):
            with self.subTest(f"{one} and {two}"):
                self.stops("one name has one type in a procedure", 'println("ran")', "if 1 > 2 then", f"  {one} :: s", "else", f"  {two} :: s", "end if")


if __name__ == "__main__":
    unittest.main()
