"""Powers, dot_product, matmul and int() of an array for every kind of number, and whole-number results that need more than
128 bits: each program is run compiled and by the interpreter, and the two must agree."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter
from test_small_kinds import ENDS

HEAD = """program t
  K :: a = 3
  K :: b = 2
  K[4] :: v = [4, 1, 3, 2]
  K[2, 2] :: m = [4, 3; 1, 2]
  K[0] :: z
  K[2, 0] :: q
  K? :: o = 2
  int :: n = 2
  int32 :: j = 2
  real :: x = 2.5
  real32 :: s = 1.5
  int[4] :: w = [2, 0, 1, 3]
"""

WORKS = """  println(a ** 2, 2 ** a, a ** b, (-a) ** 3, a ** (-b), K(1) ** (-b), K(-1) ** (-a), -a ** 2)
  println(a ** n, n ** a, a ** j, j ** a, a ** x, x ** a, a ** s, s ** a, a ** (-s), 2 ** s)
  println(v ** 2, v ** b, 2 ** v, v ** n, w ** a, v ** (-1), v ** 0.5, v ** s, s ** v, m ** 2)
  println(o ** 2, need(o) ** 2, [(K(i) ** 2 do i = 1, 3)], a ** 2 + 1, sum(v ** 2), max(a ** 2, 5))
  println(K(1) ** 3000000000, K(2) ** (BITS - 2), K(-2) ** (BITS - 1))
  println(dot_product(v, v), dot_product(v, w), dot_product(w, v), dot_product(v, [100, 100, 100, 100]), dot_product(z, z))
  println(dot_product(v, real([0.1, 0.2, 0.3, 0.7])), dot_product(real32([0.1, 0.2, 0.3, 0.7]), v))
  println(dot_product([7, 11, 13, 17] * v, real32([0.1, 0.2, 0.3, 0.7])), dot_product(real32([0.1, 0.7]), real([0.1, 0.7])))
  println(matmul(m, m), matmul(m, v[1:2]), matmul(v[1:2], m), matmul(v, v), matmul(q, transpose(q)))
  println(matmul(m, w[1:2]), matmul(m, real(m)), matmul(m, real32([0.1, 0.2])), matmul(real32([0.1, 0.7]), m))
  println(int(v), int(m), int(w), int(z), int([1.5, -2.5]), int(real32([5e9, 2.5])), int(v) + 3000000000)
  w = 7
  where v > 2 then
    w = int(v)
    v = v ** 2
  end where
  println(w, v)
  v = [TOP, LOW, 0, 0]
  println(dot_product(v, [K(1), K(0), K(0), K(0)]), dot_product(v, [K(0), K(1), K(0), K(0)]))
"""

STOPS = {
    "power": ("a = TOP\n  println(a ** 2)", "does not fit in K"),
    "power of two": ("println(K(2) ** a ** b ** 2)", ""),
    "far past the lowest": ("println(K(-2) ** b ** (BITS / 8 + 5))", ""),
    "huge exponent": ("a = TOP\n  println(3 ** a)", "3 ** TOP: the result is too large for an K (BITS bits)"),
    "elements": ("println(v ** 100)", "4 ** 100: the result is too large for an K"),
    "zero": ("println(K(0) ** (-b))", "zero cannot be raised to a negative integer power"),
    "in where": ("where v > 0 then\n    v = v ** 40\n  end where", "4 ** 40"),
    "no real answer": ("println((-a) ** 0.5)", "(-3) ** 0.5 is not a real number"),
    "no real32 answer": ("println((-a) ** s)", "-3 ** 1.5 is not a real number"),
    "real32 too large": ("s = 1000.0\n  println(a ** s)", "3 ** 1000.0 is too large"),
    "real too large": ("x = 1.7e308\n  println(v * x)", "4 * 1.7e+308 is too large"),
    "dot_product": ("v = TOP\n  println(dot_product(v, v))", "dot_product(): "),
    "matmul": ("m = TOP\n  println(matmul(m, m))", "matmul(): "),
    "one past the top": ("v = [TOP, 1, 0, 0]\n  println(dot_product(v, v / v[1] + 1))", "dot_product(): "),
    "shapes": ("println(dot_product(v, z))", "shapes differ"),
    "inner dimensions": ("println(matmul(m, v))", "inner dimensions differ"),
    "a long product": ("println(product(spread(v[1], 1, 200)))", "product(): the result does not fit in K (BITS bits)"),
    "nothing summed": ("v = LOW\n  println(sum(z) + v[1] - K(1))", "does not fit in K"),
    "beside a large int": ("w = 9223372036854775807\n  println(dot_product(v, w))", "dot_product(): 92233720368547758070 does not fit in int (64 bits)"),
    "a large int first": ("w = 9223372036854775807\n  println(dot_product(w, v))", "does not fit in int (64 bits)"),
    "a large literal": ("println(dot_product(v, [9223372036854775807, 1, 1, 1]))", "does not fit in int (64 bits)"),
    "matmul with a large int": ("w = 9223372036854775807\n  println(matmul(m, w[1:2]))", "matmul(): 64563604257983430649 does not fit in int (64 bits)"),
    "int of a large real": ("println(int([1.5, 1e30]))", "does not fit in int (64 bits)"),
    "int of nan": ("println(int([nan(), 1.0]))", "int(): cannot convert float NaN to integer"),
}

# the interpreter once ran out of time or memory, or stopped with a Python traceback; the compiled program printed 0
WIDE = {
    "power": ("int :: n = 8589934592\n  println(n ** 4)", "the result is too large for an int (64 bits)"),
    "exponent": ("int :: n = 9000000000000000000\n  println(2 ** n)", "the result is too large for an int (64 bits)"),
    "last one written out": ("println(2 ** 126)", "85070591730234615865843651857942052864 does not fit"),
    "first one not": ("println((-2) ** 127)", "-2 ** 127: the result is too large"),
    "product": ("int[4] :: w = 4294967296\n  println(product(w))", "product(): integer overflow (the result does not fit in 64 bits)"),
    "dot_product": ("int[4] :: w = -9223372036854775807 - 1\n  println(dot_product(w, w))", "integer overflow (the result does not fit in 64 bits)"),
    "matmul": ("int[4] :: w = -9223372036854775807 - 1\n  println(matmul(w, w))", "integer overflow (the result does not fit in 64 bits)"),
}


def of(kind, source):
    top, low = ENDS[kind]
    return source.replace("TOP", top).replace("LOW", low).replace("BITS", kind[3:]).replace("K", kind)


class SmallMathTests(unittest.TestCase):
    def runs(self, source, *, stops=None):
        self.assertEqual(check_errors(source), [])                    # (refused before running, it would test nothing)
        done = same_as_interpreter(self, source)
        self.assertEqual(done.returncode != 0, stops is not None, done.stderr)
        self.assertIn(stops or "", done.stderr)

    def stop(self, kind):
        for name, (body, message) in STOPS.items():
            with self.subTest(name, kind=kind):
                self.runs(of(kind, HEAD + "  " + body + "\nend program\n"), stops=of(kind, message))

    def test_every_kind_works(self):
        for kind in ENDS:
            with self.subTest(kind):
                self.runs(of(kind, HEAD + WORKS + "end program\n"))

    def test_int8_stops_alike(self):
        self.stop("int8")

    def test_int32_stops_alike(self):
        self.stop("int32")

    def test_results_past_128_bits(self):
        for name, (body, message) in WIDE.items():
            with self.subTest(name):
                self.runs("program t\n  " + body + "\nend program\n", stops=message)

    def test_a_product_that_passes_128_bits_and_comes_back(self):
        self.runs("program t\n  int[4] :: w = [4294967296, 4294967296, 4294967296, 4294967296]\n  int[5] :: u = 0\n"
                  "  u[1:4] = w\n  println(product(u))\nend program\n")


if __name__ == "__main__":
    unittest.main()
