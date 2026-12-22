"""Maps whose values are int8, int16, int32, real32 or complex numbers: each program is run compiled and by the interpreter, and
the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

DEFS = """record box
  map[string, V] :: m
  int :: n = 1
end record
module bank
  public const map[string, V] :: rates = {"a": L1, "b": L2}
  public map[int, V] :: seen
end module
function make(V :: x) -> map[string, V]
  map[string, V] :: r
  r["q"] = x
  return r
end function
function two(V :: x) -> (V, V)
  return x, L2
end function
function noisy() -> int
  println("noisy")
  return 1
end function
subroutine bump(inout V :: x)
  @x = x + L1
end subroutine
subroutine give(out V :: x)
  @x = L2
end subroutine
subroutine fill(inout map[string, V] :: m, V :: x)
  @m["f"] = x
end subroutine
subroutine fresh(out map[string, V] :: m)
  @m["o"] = L1
end subroutine
subroutine show(map[string, V] :: m)
  println("in", m, size(m))
end subroutine
program t
  use bank: rates, seen
  map[string, V] :: m
  map[string, V] :: w
  map[string, V] :: c = {"a": L1, "b": L2}
  map[int, V] :: z = {1: L1, -2: 7}
  map[string, real] :: h
  V :: a = L1
  V :: x
  V? :: o = L2
  V[3] :: v = [L1, L2, L1]
  string :: k
  int :: n = 2
  box :: b
  box[2] :: bs
  m["a"] = a
  m["b"] = L2
"""

WORKS = """  println(m, m["a"], size(m), m["a"] + a, m["a"] * L2, -m["b"], m["a"] == a, text(m["b"]))
  println(get(m, "a"), get(m, "z"), get(m, "z") ?? a, get(m, "a") ?? L2, values(m), keys(m))
  println(c == m, c /= m, c == {"a": L1, "b": L2}, c == {"a": L1, "b": 3}, c == {"b": L2, "a": L1})
  do k, x in m
    println(k, x)
    m[k] = x + a
  end do
  do k, x in {"u": a}
    println(k, x)
  end do
  println(m, {"a": a, "b": a}, size({"u": a}), z, z[-2], rates, rates["a"], get(rates, "b"))
  w = m
  w["a"] = L2
  m = {"p": a, "q": m["b"], "r": 7}
  println(m, w, m == w, make(a), make(L2))
  b.m["z"] = a
  x = b.m["z"]
  println(b, x + a, b.m, get(b.m, "z") ?? a)
  bs[1].m["k"] = a
  b = box({"y": L2}, 4)
  println(b, bs)
  @seen[4] = a
  call bump(@b.m["y"])
  call bump(@m["p"])
  call give(@m["n"])
  call fill(@m, a)
  call fresh(@w)
  call show(m)
  call show({"i": L1, "j": 2 * 60})
  call remove(@m, "p")
  println(m, w, b, seen, has(m, "p"))
  if present(o) then
    m["a"] = o
    w = {"a": o}
  end if
  (m["b"], x) = two(a)
  v[1] = m["b"]
  println(m, w, x, v, [m["a"], a])
"""

NUMBERS = """  h["a"] = a
  println(h, {"a": a, "b": 7} == h, real(m["a"]), max(m["a"], m["b"]), sum(values(m)))
  h = {"a": a, "b": 2}
  m = {"a": a}
  println(h, real(m["a"]))
"""

VALUES = {"int8": ("5", "-7"), "int16": ("5", "-7"), "int32": ("5", "-7"), "real32": ("0.1", "-2.5"),
          "complex": ("cmplx(1.0, 2.0)", "cmplx(0.5, 0.0)")}

STOPS = {
    "a value": ('m["a"] = 300', "a value of 'm': 300 does not fit in int8 (8 bits)"),
    "a value of a field": ('b.m["a"] = 300', "a value of 'b.m': 300 does not fit in int8 (8 bits)"),
    "a literal": ('m = {"a": 7, "b": 300}', "'m': a value of the map literal: 300 does not fit in int8 (8 bits)"),
    "a literal in a field": ('b.m = {"a": 300}', "'b.m': a value of the map literal: 300 does not fit"),
    "a declaration": ('map[string, V] :: d = {"a": 300}', "'d': a value of the map literal: 300 does not fit"),
    "an argument": ('call show({"i": 300})', "argument 'm': a value of the map literal: 300 does not fit"),
    "a comparison": ('println(m == {"a": 300})', "comparison: a value of the map literal: 300 does not fit"),
    "arithmetic": ('m["a"] = 125\n  call bump(@m["a"])', "125 + 5: 130 does not fit in int8"),
    "no such key": ('println(m["zz"])', "the map 'm' has no key \"zz\""),
    "a second subscript": ('println(m["a"][1])', "an entry of 'm' is one int8, not an array"),
}


def of(kind, source):
    one, two = VALUES[kind]
    return re.sub(r"\bV\b", kind, source.replace("L1", one).replace("L2", two))


class MapValueTests(unittest.TestCase):
    def runs(self, source, *, stops=None):
        self.assertEqual(check_errors(source), [])                    # (refused before running, it would test nothing)
        done = same_as_interpreter(self, source)
        self.assertEqual(done.returncode != 0, stops is not None, done.stderr)
        self.assertIn(stops or "", done.stderr)
        return done

    def test_whole_numbers(self):
        for kind in ("int8", "int16", "int32"):
            with self.subTest(kind):
                self.runs(of(kind, DEFS + WORKS + NUMBERS + "end program\n"))

    def test_real32(self):
        self.runs(of("real32", DEFS + WORKS + NUMBERS + "end program\n"))

    def test_complex(self):
        self.runs(of("complex", DEFS + WORKS + "end program\n"))

    def test_what_does_not_fit_stops_alike(self):
        for name, (body, message) in STOPS.items():
            with self.subTest(name):
                self.runs(of("int8", DEFS + "  " + body + "\n  println(m, b)\nend program\n"), stops=message)

    def test_every_value_of_a_literal_is_worked_out_before_one_is_stored(self):
        done = self.runs('function noisy() -> int8\n  println("noisy")\n  return int8(1)\nend function\n'
                         'program t\n  map[string, int8] :: m\n  m = {"a": 300, "b": noisy()}\nend program\n', stops="300 does not fit")
        self.assertEqual(done.stdout, "noisy\n")

    def test_a_real32_is_rounded_as_it_is_stored(self):
        self.runs('program t\n  map[string, real32] :: m\n  m["a"] = 16777217\n  println(m)\n  m = {"a": 0.1, "b": 16777217}\n'
                  '  println(real(m["a"]), m)\nend program\n')
        for body in ('m["a"] = 1e300', 'm = {"a": 1e300}'):
            self.runs('program t\n  map[string, real32] :: m\n  ' + body + '\n  println(m)\nend program\n', stops="1e+300 is too large for real32")


if __name__ == "__main__":
    unittest.main()
