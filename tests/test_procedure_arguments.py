"""What a call hands over: an array of another kind of number, an optional value, or an array for a function that takes one value,
to a procedure called by name, through a procedure parameter, or as a record's or an interface value's function. Each program is
run compiled and by the interpreter, and the two must agree."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, rejected_alike, same_as_interpreter

LIB = """interface figure
  function area(self) -> real
  function scaled(self, int8 :: by) -> real
  function mean(self, real[] :: v) -> real
  function tag(self, int :: a, string? :: who) -> string
  subroutine grow(self, int8 :: by, inout int :: k)
  subroutine give(self, out int :: k)
end interface
record square is figure
  real :: w = 2.0
  string :: name = "a square with a name of its own that is long"
  function area(self) -> real
    return self.w * self.w
  end function
  function scaled(self, int8 :: by) -> real
    return self.w * by
  end function
  function mean(self, real[] :: v) -> real
    return sum(v) / size(v)
  end function
  function tag(self, int :: a, string? :: who) -> string
    return text(a) + (who ?? "nobody")
  end function
  subroutine grow(self, int8 :: by, inout int :: k)
    @k = k + by
  end subroutine
  subroutine give(self, out int :: k)
    println("no value")
  end subroutine
end record
record circle is figure
  real :: r = 1.0
  function area(self) -> real
    return self.r * 3.0
  end function
  function scaled(self, int8 :: factor) -> real
    return self.r * factor / 2
  end function
  function mean(self, real[] :: items) -> real
    return items[1] / 2
  end function
  function tag(self, int :: b, string? :: name) -> string
    return text(b * 2) + (name ?? "no one")
  end function
  subroutine grow(self, int8 :: amount, inout int :: total)
    @total = total * amount
  end subroutine
  subroutine give(self, out int :: result)
    println("no value here")
  end subroutine
end record
record pt
  int :: a = 1
  string :: s = "a text that is long enough to be stored elsewhere"
end record
record bare
  int :: a
end record
function half(real :: x) -> real
  return x / 2
end function
function first(real[] :: v) -> real
  return v[1] / 2
end function
function corner(real[,] :: m) -> real
  return m[1, 1] / 2
end function
function addi(int8 :: x, int :: y) -> int
  return x + y
end function
function join(string :: a, string :: b) -> string
  return a + b
end function
function make(int :: n) -> pt
  return pt(n, "made " + text(n))
end function
function build(real :: x) -> figure
  if x > 1.5 then
    return square(x)
  end if
  return circle(x)
end function
function pair(int :: n) -> pt[]
  return [make(n), pt()]
end function
function maybe(int :: n) -> int?
  return n
end function
function twice(int :: n) -> int[]
  return [n, n]
end function
subroutine small(int8[] :: tiny)
  println(tiny)
end subroutine
subroutine wave(complex[] :: z)
  println(z)
end subroutine
subroutine counts(map[string, int8] :: table)
  println(table)
end subroutine
subroutine one(int :: n)
  println(n)
end subroutine
subroutine both(inout int[] :: a, real[] :: b)
  @a[1] = 100
  println(b)
end subroutine
subroutine none(out int :: count)
  println("no value")
end subroutine
subroutine blank(out bare :: made)
  println("no value")
end subroutine
subroutine points(out pt[] :: ps)
  @ps[1] = pt(7, "a new text for the first of the points")
end subroutine
subroutine figures(out figure[] :: fs)
  @fs[1] = circle(7.0)
end subroutine
subroutine areas(figure[] :: fs)
  int :: i
  do i = 1, size(fs)
    println(fs[i].area())
  end do
end subroutine
"""
LOCALS = """  int[3] :: v = [1, 2, 3]
  int8[3] :: v8 = [1, 2, 3]
  real[3] :: r
  int[2, 2] :: m = [1, 2; 3, 4]
  string[2] :: names = ["one", "two"]
  map[string, int[]] :: table = {"a": [5, 6]}
  int :: n = 10
  int8 :: q = 3
  string? :: who
  string? :: me = "somebody with a name that is rather long"
  square :: s
  square[2] :: squares = [square(1.0), square(5.0)]
  figure :: f = square(3.0)
  figure :: g = circle(3.0)
  figure[2] :: fs = [circle(1.0), circle(5.0)]
  bare :: p = bare(1)
  pt[2] :: ps
  pt[3] :: three
"""
SIGNATURES = {"half": "function(real) -> real", "first": "function(real[]) -> real", "corner": "function(real[,]) -> real", "addi": "function(int8, int) -> int",
              "join": "function(string, string) -> string", "make": "function(int) -> pt", "build": "function(real) -> figure", "pair": "function(int) -> pt[]",
              "maybe": "function(int) -> int?", "twice": "function(int) -> int[]", "small": "subroutine(int8[])", "wave": "subroutine(complex[])",
              "counts": "subroutine(map[string, int8])", "one": "subroutine(int)", "both": "subroutine(inout int[], real[])", "none": "subroutine(out int)",
              "blank": "subroutine(out bare)", "points": "subroutine(out pt[])", "figures": "subroutine(out figure[])", "areas": "subroutine(figure[])"}


def program(body):
    return LIB + "program t\n" + LOCALS + "  " + body.replace("; ", "\n  ") + "\nend program t\n"


def through(name, body):
    """`body`, which calls `h`, with `h` a procedure parameter that is given `name`."""
    return LIB + f"subroutine go({SIGNATURES[name]} :: h)\n" + LOCALS + "  " + body.replace("; ", "\n  ") + f"\nend subroutine\nprogram t\n  call go({name})\nend program t\n"


class ProcedureArgumentTests(unittest.TestCase):
    def both_ways(self, name, body):
        """`body` calls `h`: the procedure `name` itself, then a procedure parameter given it."""
        a = same_as_interpreter(self, program(body.replace("h(", name + "(")))
        b = same_as_interpreter(self, through(name, body))
        return a, b

    def test_an_array_takes_the_kind_of_the_parameter(self):
        """It was handed over as it was, so `v[1] / 2` of a `real[]` parameter divided whole numbers: 0.0."""
        for name, body, shown in (
                ("first", 'println(h(v), h(v8), h([1, 2]), h([1, 2.5]), h(table["a"]), h(m[2, :]), h(v + 0), h(v[2:3]))', "0.5 0.5 0.5 0.5 2.5 1.5 0.5 1.0\n"),
                ("corner", "println(h(m), h([1, 2;3, 4]), h(transpose(m)))", "0.5 0.5 0.5\n"),
                ("small", "call h([1, 2]); call h(v8); call h(int8(v))", "[1, 2]\n[1, 2, 3]\n[1, 2, 3]\n"),
                ("wave", "call h([1, 2]); call h(half(v))", "[(1.0, 0.0), (2.0, 0.0)]\n[(0.5, 0.0), (1.0, 0.0), (1.5, 0.0)]\n"),
                ("both", "call h(@v, v + 0); call h(@v, v8); println(v)", "[1.0, 2.0, 3.0]\n[1.0, 2.0, 3.0]\n[100, 2, 3]\n")):
            with self.subTest(name):
                for done in self.both_ways(name, body):
                    self.assertEqual(done.stdout, shown)
        done = same_as_interpreter(self, program("println(s.mean(v), f.mean([1, 2]), g.mean(v), g.mean(v8))"))
        self.assertEqual(done.stdout, "2.0 1.5 0.5 0.5\n")

    def test_a_message_names_the_parameter_of_the_procedure_that_was_given(self):
        for name, body, text in (
                ("small", "call h([1, 300])", "argument 'tiny': 300 does not fit in int8"), ("addi", "println(h(300, 1))", "argument 'x': 300 does not fit in int8"),
                ("addi", "println(h([1, 300], v[1:2]))", "argument 'x': 300 does not fit in int8"),
                ("counts", 'call h({"a": 300})', "argument 'table': a value of the map literal: 300 does not fit in int8"),
                ("none", "call h(@n)", "out parameter 'count' was never assigned in"), ("blank", "call h(@p)", "out parameter 'made' was not fully assigned in"),
                ("addi", "println(h(v8, v[1:2]))", "addi is applied to each element, but the arrays have different shapes")):
            with self.subTest(body):
                for done in self.both_ways(name, body):
                    self.assertIn(text, done.stderr)
        for body, text in (("println(f.scaled(300))", "argument 'by'"), ("println(g.scaled(300))", "argument 'factor'"), ("call g.grow(300, @n)", "argument 'amount'"),
                           ("call f.give(@n)", "out parameter 'k'"), ("call g.give(@n)", "out parameter 'result'")):
            with self.subTest(body):
                self.assertIn(text, same_as_interpreter(self, program(body)).stderr)

    def test_a_function_of_one_value_runs_once_for_each_element(self):
        for name, body, shown in (
                ("half", "println(h(v), h(v8), h([1, 2]), h([])); r = h(v) + h(h(v)); println(r, sum(h(m)))", None),
                ("addi", "println(h(v8, v), h(v8, 3), h(2, v), h(v8, v8), h(300, []))", "[2, 4, 6] [4, 5, 6] [3, 4, 5] [2, 4, 6] []\n"),
                ("join", 'println(h(names, "!"), h("a " + names, names))', "[one!, two!] [a oneone, a twotwo]\n"),
                ("make", "three = h(v); println(three[3].s, size(h(m))); three = h([4, 5, 6]); println(three)", None),
                ("build", "fs = h([1, 2]); call areas(fs)", "3.0\n4.0\n")):
            with self.subTest(name):
                for done in self.both_ways(name, body):
                    self.assertEqual(done.stderr, "")
                    if shown is not None:
                        self.assertEqual(done.stdout, shown)
        done = same_as_interpreter(self, program('println(f.scaled(v8), g.scaled([1, 2]), s.scaled(v8), g.tag(v), g.tag(v, "x"))'))
        self.assertEqual(done.stdout, "[3.0, 6.0, 9.0] [1.5, 3.0] [2.0, 4.0, 6.0] [2no one, 4no one, 6no one] [2x, 4x, 6x]\n")

    def test_optional_arguments_of_a_records_function(self):
        done = same_as_interpreter(self, program('println(f.tag(1), g.tag(1), s.tag(1)); println(f.tag(1, "a"), g.tag(1, null), s.tag(1, who)); '
                                                 "println(f.tag(n, me), g.tag(q, me), fs[1].tag(2), squares[2].tag(3, me))"))
        self.assertTrue(done.stdout.startswith("1nobody 2no one 1nobody\n1a 2no one 1nobody\n10somebody"), done.stdout)
        for body in ("println(f.tag())", 'println(s.tag(1, "a", 2))'):
            with self.subTest(body):
                self.assertIn("tag expects 2 to 3 arguments, got", same_as_interpreter(self, program(body)).stderr)

    def test_arrays_of_records_and_of_interface_values(self):
        done = same_as_interpreter(self, program(
            "call areas(squares); call areas([s, s]); call areas([s, g]); call areas(fs[2:2]); call areas([]); figure[2] :: two = [s, s]; figure[2] :: more = squares; "
            "call areas(two); call areas(more); fs = squares; call areas(fs); fs[1:1] = [s]; fs[2:2] = g; call areas(fs); fs = fs[2:1:-1]; call areas(fs)"))
        self.assertEqual(done.stdout.split(), "1.0 25.0 4.0 4.0 4.0 9.0 15.0 4.0 4.0 1.0 25.0 1.0 25.0 4.0 9.0 9.0 4.0".split())
        for name, body in (("points", "call h(@ps); println(ps); call h(@ps[2:2]); println(ps)"), ("figures", "call h(@fs); call areas(fs); call h(@fs[2:2]); call areas(fs)"),
                           ("pair", "ps = h(3); println(ps); println(h(4), size(h(5)))"), ("areas", "call h(squares); call h([s, g]); call h(fs)")):
            with self.subTest(name):
                for done in self.both_ways(name, body):
                    self.assertEqual(done.stderr, "")
        for body in ("figure[2] :: two; call figures(@two)", "figure[2] :: two; fs = two", "figure[2] :: two; fs[1:1] = two[2:2]"):
            with self.subTest(body):
                self.assertIn("cannot assign ? to figure", same_as_interpreter(self, program(body)).stderr)

    def test_a_wrong_argument_is_reported_before_the_program_runs(self):
        """Also in a call through a procedure parameter, where the parameter is named by its place."""
        for source, text in (
                [(program(b), t) for b, t in (
                    ("call one(v)", "'n' of one is an array: declare it as int[] :: n"), ("call one([])", "'n' of one is an array"),
                    ("println(f.tag(1, names))", "argument 'who' takes a single string?, not an array"),
                    ("println(s.mean(m))", "argument 'v' of mean must be a 1-dimensional real array, not a 2-dimensional array"),
                    ("println(half(names))", "argument 'x': cannot assign string to real"), ("call areas(ps)", "pt cannot be used as figure"),
                    ("call areas(s)", "argument 'fs' of areas must be a 1-dimensional figure array, not a square"),
                    ("call figures(@squares)", "argument 'fs' is figure[] but 'squares' is square[]"), ("g = null", "cannot assign null to figure"),
                    ("println(maybe(v))", "maybe returns int? and an array cannot hold null"), ("set[int] :: some = v", "expected a set[int], got an array"),
                    ("call both(@v[1:2], v)", "arguments must not alias"))]
                + [(through(n, b), t) for n, b, t in (
                    ("one", "call h(v)", "argument 1 of 'h' takes a single int, not an array"), ("first", "println(h(1.0))", "argument 1 of 'h' must be a 1-dimensional real array"),
                    ("both", "call h(@v8, v)", "argument 1 of 'h' is int[] but 'v8' is int8[]"), ("both", "call h(@v, v)", "arguments must not alias"),
                    ("half", "println(h(1.0, 2.0))", "h expects 1 arguments, got 2"), ("twice", "println(h(v))", "h returns an array or several results"),
                    ("maybe", "println(h(v))", "h returns int? and an array cannot hold null"), ("areas", "call h(ps)", "argument 1 of 'h': pt cannot be used as figure"))]):
            with self.subTest(text), tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "t.bor")
                with open(path, "w") as out:
                    out.write(source)
                done = boreas("emit-c", path)
                self.assertIn(text, done.stderr)
                rejected_alike(self, path, done)


if __name__ == "__main__":
    unittest.main()
