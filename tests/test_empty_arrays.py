"""`[]`, which takes the kind of the place it goes to, and arrays of text that grow (`a = [a, "x"]`): each program is run
compiled and by the interpreter, and the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

KINDS = {"int8": "5", "int16": "5", "int32": "5", "int": "5", "real32": "0.1", "real": "0.1", "complex": "cmplx(1.0, 2.0)",
         "logical": "true", "string": '"x"'}
DEFS = """record box
  map[string, V[]] :: m
  int :: n = 1
  function many(self, V[] :: x) -> int
    return size(x) + self.n
  end function
  subroutine tell(self, V[] :: x)
    println("tell", x, size(x))
  end subroutine
end record
interface counter
  function many(self, V[] :: x) -> int
  subroutine tell(self, V[] :: x)
end interface
function make(int :: n) -> V[]
  if n > 0 then
    return [L]
  end if
  return []
end function
function two() -> (V[], int)
  return [], 4
end function
function many(V[] :: x) -> int
  return size(x)
end function
function through(function(V[]) -> int :: f) -> int
  return f([])
end function
function lit() -> map[string, V[]]
  return {"a": [], "b": [L]}
end function
subroutine show(V[] :: x)
  println("in", x, size(x))
end subroutine
subroutine clear(inout V[] :: x)
  @x = []
end subroutine
program t
  allocatable V[] :: a
  V[0] :: none
  V[2] :: w
  map[string, V[]] :: g
  box :: b
  counter :: c
  int :: n
  int :: i
"""


def program(kind, *lines):
    text = DEFS + "".join(f"  {x}\n" for line in lines for x in line.split("; ")) + "end program\n"
    return re.sub(r"\bV\b", kind, re.sub(r"\bL\b", KINDS[kind], text))


class EmptyArrays(unittest.TestCase):
    def runs(self, kind, *lines):
        return same_as_interpreter(self, program(kind, *lines))

    def stops(self, kind, message, *lines):
        r = self.runs(kind, *lines)
        self.assertEqual(r.returncode, 1)
        self.assertIn(message, r.stderr)

    def refused(self, message, *lines):
        errors = check_errors(program("int", *lines))
        self.assertTrue(any(message in str(e) for e in errors), errors)

    def every(self, *lines):
        for kind in KINDS:
            with self.subTest(kind):
                r = self.runs(kind, *lines)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_stored(self):
        self.every("a = []; println(a, size(a), allocated(a)); a = [L]; a = []; println(a)",
                   "none = []; println(none)", "a = [L]; a[1:0] = []; println(a)",
                   "a = []; do i = 1, 20; a = [a, L]; end do; println(size(a), a[20]); a = [a, [], a]; println(size(a))",
                   "a = [[], []]; println(size(a), a == [], [] /= a)")

    def test_arguments_and_results(self):
        self.every("println(make(0), make(1)); a = make(0); println(size(a)); (a, n) = two(); println(size(a), n)",
                   "println(many([]), through(many), b.many([])); call show([]); call show([[], []])",
                   "c = b; println(c.many([])); call c.tell([]); call b.tell([])")

    def test_maps(self):
        self.every('g["a"] = []; println(g, g["a"], size(g["a"])); g["a"] = [g["a"], L]; g["b"] = []; println(g)',
                   'println(g == {"a": [L], "b": []}, g == lit()); g["a"] = g["b"]; println(g, lit())',
                   'b.m["k"] = []; println(b); b = box({"z": []}, 2); println(b)',
                   'a = get(g, "zz") ?? []; println(size(a)); g = {"q": [], "r": [L]}; a = get(g, "r") ?? []; println(a)')

    def test_used_after_it_is_stored(self):
        for kind in ("int8", "int", "real32", "real"):
            with self.subTest(kind):
                self.runs(kind, "a = []; println(sum(a), product(a), dot_product(a, a), sum(a + 1), sum(a) + 1)",
                          "println(a + 1, a + [], -a, abs(a), text(a), all(a == a), any(a == []), count(a == a))",
                          "println(cshift(a, 1), shape(a), sum(a * a), maxval(a))")

    def test_an_empty_array_beside_one_of_a_known_kind_has_that_kind(self):
        self.assertEqual(self.runs("real", "a = []; println(sum(a + []), sum(a))").stdout, "0.0 0.0\n")
        self.assertEqual(self.runs("int", "a = []; println(sum(a + []), sum(a))").stdout, "0 0\n")

    def test_wrong_shape(self):
        for kind in ("int8", "complex", "string"):
            with self.subTest(kind):
                self.stops(kind, "array shape mismatch: (2) vs (0)", "w = []")
                self.stops(kind, "array shape mismatch: (1) vs (0)", "a = [L]; call clear(@a)")
        self.refused("cannot assign array to int", "n = []")

    def test_texts_that_grow(self):
        self.runs("string", 'a = [("r" + text(i) do i = 1, 3)]; println(a); a = ["p", a, (a[i], "-" do i = 1, 2), "e"]; println(a)',
                  'do i = 1, 3; a = [a, a]; end do; println(size(a)); println([a[1:2], "b"] == ["p", "c", "b"])',
                  'println(join(["p", split("a b", " ")], "/")); g["k"] = [split("a b", " "), "x"]; g["k"] = [g["k"], g["k"]]; println(g)',
                  'a = [("x" do i = 1, 0)]; println(size(a)); w = [a, "y"]')
        self.runs("string", 'a = ["a"]; call show([a, "x"]); println(many([a, a]), [a, "x"] + "!"); w = [a, "x"]; println(w)',
                  'w[1:2] = ["q", a]; println(w)')
        self.stops("string", "index 3 out of bounds 1..1", 'a = ["a"]; a = [a, a[3]]')


if __name__ == "__main__":
    unittest.main()
