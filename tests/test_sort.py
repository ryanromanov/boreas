"""sort, sort_index, clock and seed; and programs that have procedures, structs or variables of their own with these names."""
import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_fortran import run_bor
from boreas.fortran import convert
from boreas.lexer import LangError


def show(body, defs=""):
    return run_bor(defs + "program t\n" + body + "\nend program\n")


class Fails(unittest.TestCase):
    def fails(self, body, text, defs=""):
        with self.assertRaises(LangError) as err:
            show(body, defs)
        self.assertIn(text, str(err.exception), body)


class SortTests(Fails):
    def test_every_kind(self):
        self.assertEqual(show("  println(sort([3, 1, 2]), sort([2.5, -1.0]), sort([\"b\", \"\", \"ab\", \"B\"]))"),
                         ["[1, 2, 3] [-1.0, 2.5] [, B, ab, b]"])
        for kind in ("int8", "int16", "int32", "int64", "real32"):
            self.assertEqual(show(f"  {kind}[3] :: v = [3, 1, 2]\n  {kind}[3] :: w\n  w = sort(v)\n  println(int(w), sort_index(v), int(v))"),
                             ["[1, 2, 3] [2, 3, 1] [3, 1, 2]"], kind)

    def test_largest_first(self):
        self.assertEqual(show("  logical :: down = true\n  println(sort([3, 1, 2], descending = true), sort([3, 1, 2], descending = down),"
                              " sort([3, 1, 2], descending = false))"), ["[3, 2, 1] [3, 2, 1] [1, 2, 3]"])

    def test_equal_elements_keep_their_order(self):
        self.assertEqual(show("  int[5] :: v = [2, 1, 2, 1, 2]\n  println(sort_index(v), sort_index(v, descending = true))"),
                         ["[2, 4, 1, 3, 5] [1, 3, 5, 2, 4]"])

    def test_nan_goes_last(self):
        self.assertEqual(show("  println(sort([nan(), 1.0, infinity(), -2.0]), sort([nan(), 1.0, 5.0], descending = true),"
                              " sort_index([nan(), 1.0]))"), ["[-2.0, 1.0, Infinity, NaN] [5.0, 1.0, NaN] [2, 1]"])

    def test_no_element_and_one(self):
        self.assertEqual(show("  int[1] :: v = [7]\n  println(sort(v[2:1]), sort_index(v[2:1]), sort(v), sort_index(v))"), ["[] [] [7] [1]"])

    def test_sections_and_an_array_that_grows(self):
        self.assertEqual(show("  int[6] :: v = [6, 5, 4, 3, 2, 1]\n  allocatable int[] :: a\n  a = sort(v[1:5:2])\n  a = sort([a, 0])\n"
                              "  println(a, v)"), ["[0, 2, 4, 6] [6, 5, 4, 3, 2, 1]"])

    def test_long_arrays(self):
        """Longer than the runs the sort starts from, with many equal elements and odd lengths: compared with Python's sort."""
        rng = random.Random(5)
        body, want = [], []
        for n in (15, 16, 17, 31, 32, 33, 47, 64, 100, 257):
            v = [rng.randrange(n // 3) for _ in range(n)]
            up = sorted(range(n), key=lambda i: v[i])
            down = sorted(range(n), key=lambda i: v[i], reverse=True)
            body.append(f"  println(sort({v}))\n  println(sort_index({v}))\n  println(sort_index({v}, descending = true))")
            want += [str(sorted(v)), str([i + 1 for i in up]), str([i + 1 for i in down])]
        self.assertEqual(show("\n".join(body)), want)

    def test_many_texts(self):
        words = [f"w{i * 37 % 50}" for i in range(50)]
        literal = "[" + ", ".join(f'"{w}"' for w in words) + "]"
        self.assertEqual(show(f"  string[50] :: w = {literal}\n  println(sort(w))\n  println(w[1], w[50])"),
                         ["[" + ", ".join(sorted(words)) + "]", f"{words[0]} {words[-1]}"])

    def test_in_constants_and_module_variables(self):
        defs = ("module m\n  public const int[3] :: down = sort([1, 3, 2], descending = true)\n  public int[2] :: v = sort_index([5, 4])\nend module\n"
                "struct best\n  int[2] :: v = sort([2, 1])\nend struct\n")
        self.assertEqual(show("  use m: down, v\n  best :: b\n  println(down, v, b)", defs), ["[3, 2, 1] [2, 1] best(v=[1, 2])"])

    def test_one_array_by_another(self):
        self.assertEqual(show('  string[3] :: names = ["Ann", "Bo", "Cy"]\n  real[3] :: score = [7.5, 9.0, 8.0]\n  int[3] :: at\n  int :: i\n'
                              "  at = sort_index(score, descending = true)\n  do i = 1, 3\n    print(names[at[i]], \"\")\n  end do\n  println()"),
                         ["Bo Cy Ann "])

    def test_mistakes(self):
        self.fails("  println(sort(3))", "sort() needs an array, got int")
        self.fails("  println(sort())", "sort() takes 1 to 2 arguments, got 0")
        self.fails("  int[2, 2] :: m\n  println(sort(m))", "sort() needs a rank-1 array, got rank 2: sort(flatten(a)) takes all its elements")
        self.fails("  println(sort([true, false]))", "sort() needs numbers or strings that can be ordered, got logicals")
        self.fails("  complex[2] :: z\n  println(sort_index(z))", "sort_index() needs numbers or strings that can be ordered, got complex numbers")
        self.fails("  pt[2] :: p\n  println(sort(p))", "sort() needs numbers or strings that can be ordered, got structs", "struct pt\n  int :: x\nend struct\n")
        self.fails("  println(sort([1, 2], descending = 1))", "sort(): descending must be true or false, got int")
        self.fails("  println(sort([1, 2], true))", "line 2: the second argument of sort() is written with its name: sort(a, descending = true)")
        self.fails("  println(sort([1, 2], reverse = true))", "sort() has no argument called 'reverse'; write sort(a, descending = true)")
        self.fails("  println(size([1, 2], dim = 1))", "named arguments are only for building structs")


class ClockAndSeedTests(Fails):
    def test_the_clock_goes_forward(self):
        self.assertEqual(show("  real :: a = clock()\n  real :: b = clock()\n  println(a >= 0.0, b >= a, b < 60.0)"), ["true true true"])
        self.fails("  println(clock(1))", "clock")

    def test_a_seed_repeats_the_numbers(self):
        self.assertEqual(show("  real[3] :: a\n  real[3] :: b\n  int :: i\n  call seed(42)\n  do i = 1, 3\n    a[i] = random()\n  end do\n"
                              "  call seed(42)\n  do i = 1, 3\n    b[i] = random()\n  end do\n  println(all(a == b), a[1] /= a[2])\n"
                              "  call seed(43)\n  println(random() /= a[1])"), ["true true", "true"])

    def test_the_numbers_are_the_same_everywhere(self):
        self.assertEqual(show("  call seed(42)\n  println(random())\n  int8 :: n = 0\n  call seed(n)\n  println(random())"),
                         ["0.1941059175341826", "0.4833481342839381"])

    def test_a_variable_called_seed(self):
        self.assertEqual(show("  int :: seed = 7\n  call seed(seed)\n  real :: x = random()\n  call seed(7)\n  println(x == random())"), ["true"])

    def test_mistakes(self):
        self.fails("  call seed()", "seed takes one whole number: call seed(42)")
        self.fails("  call seed(1, 2)", "seed takes one whole number: call seed(42)")
        self.fails("  call seed(1.5)", "seed needs a whole number, got real")
        self.fails("  call seed([1, 2])", "seed needs a whole number, got an array")
        self.fails("  int :: n = 1\n  call seed(@n)", "without '@'")


class OwnNames(Fails):
    def test_a_program_with_its_own(self):
        defs = ("function sort(int[] :: a, logical :: up) -> int\n  return size(a)\nend function\n"
                "function clock() -> string\n  return \"noon\"\nend function\nsubroutine seed(inout int :: n)\n  @n = n + 1\nend subroutine\n")
        self.assertEqual(show("  int :: n = 1\n  call seed(@n)\n  println(sort([1, 2], true), clock(), n)", defs), ["2 noon 2"])

    def test_a_struct_with_the_name(self):
        self.assertEqual(show("  clock :: c = clock(3, m = 5)\n  println(c, sort(4, descending = true))",
                              "struct clock\n  int :: h\n  int :: m\nend struct\nstruct sort\n  int :: n\n  logical :: descending\nend struct\n"),
                         ["clock(h=3, m=5) sort(n=4, descending=true)"])

    def test_a_procedure_parameter_and_variables(self):
        defs = ("subroutine go(function(int[], logical) -> int :: sort, subroutine(int) :: seed)\n  println(sort([1, 2], true))\n  call seed(3)\nend subroutine\n"
                "function f(int[] :: a, logical :: b) -> int\n  return 9\nend function\nsubroutine g(int :: n)\n  println(n)\nend subroutine\n")
        self.assertEqual(show("  int :: sort = 1\n  real :: clock = 2.5\n  println(sort, clock)\n  call go(f, g)", defs), ["1 2.5", "9", "3"])

    def test_one_module_has_its_own_and_the_program_does_not(self):
        defs = ("module m\n  public function f() -> int\n    return sort([4, 5])\n  end function\n  function sort(int[] :: a) -> int\n    return a[1]\n"
                "  end function\nend module\n")
        self.assertEqual(show("  use m: f\n  println(f(), sort([1, 2], descending = true))", defs), ["4 [2, 1]"])

    def test_converted_fortran(self):
        text, _ = convert("program p\n  type clock\n    integer :: h\n  end type\n  type(clock) :: c\n  c%h = 3\n  print *, sort(2)\ncontains\n"
                          "  integer function sort(n)\n    integer, intent(in) :: n\n    sort = n + 1\n  end function\nend program\n")
        self.assertIn("struct clock", text)
        self.assertEqual([x.split() for x in run_bor(text)], [["3"]])


if __name__ == "__main__":
    unittest.main()
