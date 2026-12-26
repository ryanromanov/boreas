"""Functions with several results of any type, and anything compared with `null`: what each program prints is compared with its
saved answer."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import prog, same_as_saved, same_or_rejected

DEFS = """interface shp
  function area(self) -> int
end interface
record sq is shp
  int :: s = 2
  string :: n = "a name that is long enough"
  function area(self) -> int
    return self.s * self.s
  end function
end record
function m1(in int :: n) -> (map[string, int], int)
  map[string, int] :: m
  m["a"] = n
  return m, 7
end function
function m2() -> (set[int], map[int, string])
  return {1, 2}, {1: "x"}
end function
function m3() -> (map[string, int[]], string)
  return {"a": [1, 2]}, "t"
end function
function i1() -> (shp, int)
  return sq(3), 1
end function
function r1() -> (sq[], int)
  return [sq(1), sq(2)], 2
end function
function i8() -> (map[int8, int8], int)
  int :: big = 300
  return {1: int8(5)}, big
end function
function mk() -> sq
  return sq(4)
end function
"""

PROGRAMS = {
    'm1': 'map[string, int] :: m\nint :: k\n(m, k) = m1(3)\nprintln(m, k)\n(m, k) = m1(4)\nprintln(m)',
    'm1_': 'map[string, int] :: m\n(m, _) = m1(3)\nprintln(m)\nint :: k\n(_, k) = m1(1)\nprintln(k)',
    'm2': 'set[int] :: s\nmap[int, string] :: t\n(s, t) = m2()\nprintln(s, t)',
    'm3': 'map[string, int[]] :: s\nstring :: t\n(s, t) = m3()\nprintln(s, t)',
    'i1': 'shp :: s\nint :: k\n(s, k) = i1()\nprintln(s.area(), k)',
    'r1': 'sq[2] :: s\nint :: k\n(s, k) = r1()\nprintln(s, k)',
    'i8': 'map[int8, int8] :: s\nint :: k\n(s, k) = i8()\nprintln(s, k)',
    'n1': 'sq :: p = mk()\nprintln(p == null, null /= p, mk() == null)',
    'n2': 'shp :: p = mk()\nprintln(p == null)',
    'n3': 'int[2] :: a\nprintln(a == null)',
    'n4': 'map[string, int] :: a\nprintln(a == null)',
    'n5': 'int :: a\nprintln(a == null, "x" /= null, 2.0 == null)',
    'n6': 'shp :: p\nprintln(p == null)',
    'n7': 'sq[2] :: p\nprintln(p == null)',
    'n8': 'println(null == null)',
}
MISTAKES = {
    'map[string, real] :: m\nint :: k\n(m, k) = m1(3)': "'m': expected a map[string, real], got a map[string, int]",
    'int :: m\nint :: k\n(m, k) = m1(3)': 'cannot assign map to int',
}


class SeveralResultsTests(unittest.TestCase):
    def test_programs(self):
        for name, body in PROGRAMS.items():
            with self.subTest(name):
                same_as_saved(self, prog(body, DEFS))

    def test_a_result_of_the_wrong_type_is_reported_before_running(self):
        for body, message in MISTAKES.items():
            with self.subTest(body):
                r = same_or_rejected(self, prog('println("ran")\n' + body, DEFS))
                self.assertEqual(r.stdout, "")
                self.assertIn(message, r.stderr)


if __name__ == "__main__":
    unittest.main()
