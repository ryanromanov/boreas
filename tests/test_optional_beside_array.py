"""An optional value next to an array (`v + k`, `v == k`), for every kind. Each program is run compiled and by the interpreter,
and the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

KINDS = {"int8": ("5", "2"), "int16": ("5", "2"), "int32": ("5", "2"), "int": ("5", "2"), "real32": ("0.1", "2.0"), "real": ("0.1", "2.0"),
         "complex": ("cmplx(1.0, 2.0)", "cmplx(0.0, 1.0)"), "logical": ("true", "false"), "string": ('"x"', '"y"')}
DEFS = """record box
  V? :: x
end record
function hits(V[] :: x, V? :: k) -> int
  return count(x == k)
end function
function none() -> V?
  println("none")
  return null
end function
program t
  allocatable V[] :: a
  allocatable V[] :: e
  allocatable logical[] :: f
  allocatable int[] :: v
  int[2, 2] :: m
  V? :: q
  V? :: p
  int? :: n
  int? :: k
  int8? :: small
  int8[2] :: s8
  real32? :: single
  real? :: r
  complex? :: z
  box :: b
  int :: i
  a = [L, M]
  p = L
  v = [1, 2]
  m = 1
  k = 2
"""


def program(kind, *lines):
    text = DEFS + "".join(f"  {x}\n" for line in lines for x in line.split("; ")) + "end program\n"
    one, two = KINDS[kind]
    return re.sub(r"\bV\b", kind, re.sub(r"\bM\b", two, re.sub(r"\bL\b", one, text)))


class OptionalBesideArray(unittest.TestCase):
    def out(self, kind, *lines):
        r = same_as_interpreter(self, program(kind, *lines))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def stops(self, message, *lines):
        r = same_as_interpreter(self, program("int", *lines))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stderr)

    def refused(self, message, *lines):
        errors = check_errors(program("int", *lines))
        self.assertTrue(any(message in str(e) for e in errors), (lines, errors))

    def test_equal_says_so_for_each_element(self):
        for kind in KINDS:
            with self.subTest(kind):
                self.assertEqual(self.out(kind, "println(a == p, p == a, a /= p, p /= a)", "println(a == q, q == a, a /= q, q /= a)",
                                          "println(any(a == q), all(a /= q), count(a == q), count(a == p))",
                                          "println(hits(a), hits(a, q), hits(a, p), hits(a, L))",
                                          "println(a == none(), a == b.x); b.x = M; println(a == b.x)",
                                          "f = a == q; println(f); f = a /= q; println(f)",
                                          "e = a[1:0]; println(e == q, e == p)"),
                                 "[true, false] [true, false] [false, true] [false, true]\n"
                                 "[false, false] [false, false] [true, true] [true, true]\n"
                                 "false true 0 1\n0 0 1 1\nnone\n[false, false] [false, false]\n[false, true]\n"
                                 "[false, false]\n[true, true]\n[] []\n")

    def test_conditions_and_masks(self):
        self.assertEqual(self.out("int", "if all(v == n) then; println(1); else; println(2); end if", "println(pack(v, v /= n), merge(v, -v, v == n))",
                                  "where v == n; v = 0; elsewhere; v = v + k; end where; println(v, m == n, m[1, :] == n)".replace("n; v", "n then; v", 1),
                                  "println(v == null, null /= v)"),
                         "2\n[1, 2] [-1, -2]\n[3, 4] [[false, false], [false, false]] [false, false]\nfalse true\n")

    def test_a_tested_optional_is_a_plain_value(self):
        for kind, ops in [(k, ("+", "-", "*", "/", "**", "<", ">=")) for k in ("int", "int32", "real", "real32")] + \
                [(k, ("+", "-", "*", "/", "<", ">=")) for k in ("int8", "int16")] + \
                [("complex", ("+", "-", "*", "/")), ("string", ("+", "<", ">=")), ("logical", ("and", "or"))]:
            with self.subTest(kind):
                self.out(kind, *(f"println(a {op} p, p {op} a, a[2:1:-1] {op} p)" for op in ops),
                         f"if present(q) then; println(a {ops[0]} q); end if; q = M; a = a {ops[0]} q; println(a)")
        self.out("complex", "println(a ** k, a[2:1:-1] ** k)")      # (to a complex power, newer Pythons give another last digit)
        self.assertEqual(self.out("int", "println(v + k, m * k, (v + k) * k)"), "[3, 4] [[2, 2], [2, 2]] [6, 8]\n")

    def test_kinds_that_differ(self):
        self.out("int", "small = 3; single = 0.1; r = 0.5; z = cmplx(1.0, 1.0); s8 = 7",
                 "println(v + small, v * single, single / v, v ** r, r - v, v + z, z ** v)",
                 "println(s8 + small, s8 + k, s8 * r, s8 == k, k == s8, s8 < r, v == small, v == r, z == v)",
                 "println(small +% 100, v +% k, small *% s8, s8 -% small)")

    def test_mistakes(self):
        self.stops("does not fit in int8", "small = 127; s8 = 1; println(s8 + small)")
        self.stops("integer division by zero", "k = 0; println(v / k)")
        self.refused("'n' may be missing (null)", "println(v + n)")
        self.refused("'n' may be missing (null)", "println(n < v)")
        self.refused("'n' may be missing (null)", "if all(v == n) then; println(v + n); end if")
        self.refused("cannot assign int to int8 without a conversion", "s8 = s8 + k")
        self.refused("cannot compare string with int", 'println(["a", "b"] == n)')
        r = "operator '+%' works on integers, got "
        self.refused(r + "int and real", "r = 0.5; println(v +% r)")
        self.refused(r + "real and int", "r = 0.5; println(r +% 1)")
        self.refused(r + "int and real", "println(v +% 0.5)")

    def test_null_with_an_operator_is_a_mistake(self):
        for op in ("+", "-", "*", "/", "**", "<", ">=", "+%"):
            for line in (f"println(v {op} null)", f"println(null {op} v)", f"println(k {op} null)", f"println(1 {op} null)",
                         f"if false then; println(v {op} null); end if"):
                with self.subTest(line):
                    self.refused(f"operator '{op}' cannot be used with null", line)
        self.refused("operator 'and' cannot be used with null", "println(false and null)")
        self.refused("operator 'or' cannot be used with null", "f = [true]; println(f or null)")
        self.refused("'-' cannot be used with null", "println(-null)")
        self.refused("'not' cannot be used with null", "println(not null)")
        self.assertEqual(self.out("int", "println(n == null, null /= k, v == null, null == null, n ?? 3)"), "true true false true 3\n")

    def test_a_fallback_has_the_shape_of_the_value(self):
        both = "the two sides of '??' must both be single values or both be arrays: the left side is "
        for line in ("println(k ?? v)", "v = k ?? v", "println(k ?? [1, 2])", "println(none() ?? m)", "println(b.x ?? v)"):
            with self.subTest(line):
                self.refused(both + "a single value, the right side an array", line)
        for line in ("println(v ?? 0)", "println(v ?? k)"):
            with self.subTest(line):
                self.refused(both + "an array, the right side a single value", line)
        self.assertEqual(self.out("int", "println(n ?? 0, k ?? 0, v + (n ?? 5), (n ?? k) ?? 1)"), "0 2 [6, 7] 2\n")


if __name__ == "__main__":
    unittest.main()
