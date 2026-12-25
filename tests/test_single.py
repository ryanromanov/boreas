import ctypes, ctypes.util, os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_fortran import FixtureTests
from boreas import kinds
from boreas import run_source
from boreas.kinds import Real32, single_function
from boreas.lexer import LangError
from boreas.verify import tokens_equal


def f32(x):
    return struct.unpack("f", struct.pack("f", x))[0]


def run(body, ieee=False):
    out = []
    src = ("use ieee\n\n" if ieee else "") + f"program t\n{body}\nend program\n"
    run_source(src, out.append)
    return out


def fails(test, body, message, ieee=False):
    with test.assertRaises(LangError) as cm:
        run(body, ieee)
    test.assertIn(message, str(cm.exception))


def value(lines):
    """The single-precision number a printed line stands for."""
    return f32(float(lines[0].split()[0]))


@unittest.skipIf(single_function("sin") is None, "no C library with single-precision functions")
class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.libm = ctypes.CDLL(ctypes.util.find_library("m"))

    def c_function(self, name, n=1):
        fn = getattr(self.libm, name)
        fn.restype = ctypes.c_float
        fn.argtypes = [ctypes.c_float] * n
        return fn

    def test_real32_functions_use_the_c_library(self):
        atanf = self.c_function("atanf")
        for x in (0.3, 1.7, 12.5, 0.001, 0.77):
            self.assertEqual(value(run(f"  real32 :: x = {x}\n  println(atan(x))")), f32(atanf(f32(x))), x)

    def test_a_double_argument_still_uses_double_precision(self):
        import math
        self.assertEqual(float(run("  real :: x = 0.3\n  println(atan(x))")[0]), math.atan(0.3))

    def test_integer_powers_multiply_in_single_precision(self):
        x = f32(1.1)
        self.assertEqual(value(run("  real32 :: x = 1.1\n  println(x ** 3)")), f32(f32(x * x) * x))
        x2 = f32(x * x)
        x4 = f32(x2 * x2)
        self.assertEqual(value(run("  real32 :: x = 1.1\n  println(x ** 5)")), f32(x * x4))

    def test_negative_and_zero_exponents(self):
        self.assertEqual(run("  real32 :: x = 2.0\n  println(x ** (-2))"), ["0.25"])
        self.assertEqual(run("  real32 :: x = 2.0\n  println(x ** 0)"), ["1.0"])

    def test_real_exponents_use_powf(self):
        powf = self.c_function("powf", 2)
        want = f32(powf(f32(1.7), f32(0.37)))
        self.assertEqual(value(run("  real32 :: x = 1.7\n  real32 :: y = 0.37\n  println(x ** y)")), want)

    def test_results_stay_real32_and_work_on_arrays(self):
        sinf = self.c_function("sinf")
        out = run("  real32 :: x = 0.5\n  println(sin([x, x * 2.0]))")[0]
        first, second = (f32(float(t)) for t in out.strip("[]").split(", "))
        self.assertEqual((first, second), (f32(sinf(f32(0.5))), f32(sinf(f32(1.0)))))


class StrictTests(unittest.TestCase):
    def test_domain_and_range_errors_still_stop_the_program(self):
        fails(self, "  real32 :: x = 2.0\n  println(asin(x))", "has no real answer")
        fails(self, "  real32 :: x = 0.0\n  println(log(x))", "has no real answer")
        fails(self, "  real32 :: x = -1.0\n  println(sqrt(x))", "has no real answer")
        fails(self, "  real32 :: x = 100.0\n  println(exp(x))", "too large for a real")
        fails(self, "  real32 :: x = 2.0\n  println(x ** 200)", "too large")
        fails(self, "  real32 :: x = -2.0\n  real32 :: y = 0.5\n  println(x ** y)", "not a real number")

    def test_use_ieee_gives_nan_and_infinity(self):
        self.assertEqual(run("  real32 :: x = 2.0\n  println(asin(x))", True), ["NaN"])
        self.assertEqual(run("  real32 :: x = 0.0\n  println(log(x))", True), ["-Infinity"])
        self.assertEqual(run("  real32 :: x = 100.0\n  println(exp(x))", True), ["Infinity"])
        self.assertEqual(run("  real32 :: x = 2.0\n  println(x ** 200)", True), ["Infinity"])
        self.assertEqual(run("  real32 :: x = -2.0\n  real32 :: y = 0.5\n  println(x ** y)", True), ["NaN"])

    def test_nan_in_gives_nan_out_even_in_strict_mode(self):
        self.assertEqual(run("  real32 :: x = nan()\n  println(sin(x))"), ["NaN"])


class FallbackTests(unittest.TestCase):
    def test_without_the_library_double_precision_is_rounded(self):
        """A constant worked out before the program runs, on a system without the single-precision functions."""
        import math
        from boreas.link import Linker
        from boreas.parser import parse

        def known(decls, name):
            return Linker(parse(f"module m\n{decls}\nend module\nprogram t\nend program\n")).exports["m"][name][1]
        saved = dict(kinds._single_cache)
        try:
            kinds._single_cache.update({n: None for n in list(kinds.SINGLE_UNARY) + list(kinds.SINGLE_BINARY)})
            self.assertEqual(known("  const real32 :: x = 0.3\n  public const real32 :: y = atan(x)", "y"), f32(math.atan(f32(0.3))))
            self.assertEqual(known("  const real32 :: x = 1.7\n  const real32 :: y = 0.37\n  public const real32 :: z = x ** y", "z"),
                             f32(f32(1.7) ** f32(0.37)))
        finally:
            kinds._single_cache.clear()
            kinds._single_cache.update(saved)


class SingleFixtureTests(unittest.TestCase):
    check = FixtureTests.check

    def test_fixture_matches_gfortran(self):
        got = self.check("single.f90")
        self.assertEqual(len(got), 180)


class CompareTests(unittest.TestCase):
    def test_single_precision_compare_allows_half_a_step_in_the_upper_half_of_a_binade(self):
        self.assertTrue(tokens_equal("1.151115", "1.15111494"))          # the same single-precision number
        self.assertFalse(tokens_equal("1.1511149", "1.15111506"))        # one step apart


if __name__ == "__main__":
    unittest.main()
