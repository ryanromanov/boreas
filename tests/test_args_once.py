"""A call's subscripts and map keys run once: the check that out and inout arguments do not alias looks at the places
found when the arguments were worked out, not at the arguments again."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_fortran import run_bor
from boreas.lexer import LangError

DEFS = """subroutine bump(inout int :: a)
  @a = a + 100
end subroutine

subroutine bumps(inout int[] :: a)
  @a = a + 100
end subroutine

subroutine two(inout int :: a, out int :: b)
  @a = a + 1
  @b = 0
end subroutine

subroutine look(inout int :: a, int :: b)
  @a = a + b
end subroutine

function n(int :: i) -> int
  println("n", i)
  return i
end function

function k(string :: s) -> string
  println("key", s)
  return s
end function

"""


def show(body):
    return run_bor(DEFS + "program t\n  int[5] :: v = [1, 2, 3, 4, 5]\n  int[5] :: w = [1, 2, 3, 4, 5]\n"
                   "  map[string, int] :: m\n  map[string, int[]] :: g\n  m[\"a\"] = 1\n  g[\"b\"] = [1, 2, 3]\n"
                   + body + "\nend program\n")


class OnceTests(unittest.TestCase):
    def test_an_element(self):
        self.assertEqual(show("  call bump(@v[n(2)])\n  println(v)"), ["n 2", "[1, 102, 3, 4, 5]"])

    def test_a_section(self):
        self.assertEqual(show("  call bumps(@v[n(1):n(3)])\n  println(v)"), ["n 1", "n 3", "[101, 102, 103, 4, 5]"])

    def test_a_map_entry(self):
        self.assertEqual(show('  call bump(@m[k("a")])\n  println(m)'), ["key a", "{a: 101}"])

    def test_a_section_of_a_map_entry(self):
        self.assertEqual(show('  call bumps(@g[k("b")][n(2):n(3)])\n  println(g)'), ["key b", "n 2", "n 3", "{b: [1, 102, 103]}"])

    def test_two_out_arguments_and_an_in_one(self):
        self.assertEqual(show("  call two(@v[n(1)], @v[n(2)])\n  call look(@v[n(3)], w[n(4)])\n  println(v)"),
                         ["n 1", "n 2", "n 3", "n 4", "[2, 0, 7, 4, 5]"])

    def test_aliasing_is_still_found(self):
        with self.assertRaisesRegex(LangError, "'v' is passed as inout and also as another argument to two"):
            show("  call two(@v[n(1)], @v[n(1)])")
        with self.assertRaisesRegex(LangError, "'v' is passed as inout and also as another argument to look"):
            show("  call look(@v[1], v[1])")


if __name__ == "__main__":
    unittest.main()
