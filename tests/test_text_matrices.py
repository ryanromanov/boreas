"""Arrays of text of two and three dimensions (`string[2, 3] :: grid`), and what arrays of text learned with them. Each program
is run compiled and by the interpreter, and the two must agree."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, same_as_interpreter, rejected_alike

LONG = "a piece of text that is a good deal longer than the others"
DEFS = f"""module store
  public string[2, 2] :: grid
  public allocatable string[,] :: notes
  public const string[2, 2] :: fixed = ["a", "b"; "c", "d"]
end module
interface maker
  function make(self, int :: n) -> string[,]
end interface
record tile
  string :: s
  map[string, string[,]] :: m
  function make(self, int :: n) -> string[,]
    allocatable string[,] :: r
    allocate r[n, 2]
    r = self.s
    return r
  end function
end record
function rows(string[,] :: x) -> int
  return size(x, 1)
end function
function twice(string[,] :: x) -> string[,]
  return x + x
end function
function both(string[,] :: x) -> (string[,], int)
  return x, size(x)
end function
function through(function(string[,]) -> string[,] :: f, string[,] :: x) -> string[,]
  return f(f(x))
end function
function shout(string :: s) -> string
  return s + "!"
end function
function glue(string :: s, string :: t) -> string
  return s + t
end function
subroutine mark(inout string[,] :: x)
  @x[1, 2] = "{LONG}"
end subroutine
subroutine first(inout string[] :: x)
  @x[1] = "1st"
end subroutine
subroutine fresh(out string[,] :: x)
  @x = "new"
end subroutine
program t
  use store: grid, notes, fixed
  string[2, 3] :: a = ["ab", "c", ""; "d", "{LONG}", "z"]
  string[2, 3] :: b
  string[2, 2] :: s
  string[2, 2, 2] :: d
  string[3] :: v
  allocatable string[] :: line
  allocatable string[,] :: al
  allocatable string[,,] :: deep
  map[string, string[,]] :: m
  tile :: r
  maker :: h
  string? :: q
  string :: w
  string :: k
  string[2, 3] :: each
  int :: i
  int :: j
"""


def program(*lines):
    """The lines, each one or more statements apart by a line break or ` & `."""
    return DEFS + "".join(f"  {x.strip()}\n" for line in lines for x in line.replace(" & ", "\n").split("\n")) + "end program\n"


class TextMatrices(unittest.TestCase):
    def out(self, *lines):
        r = same_as_interpreter(self, program(*lines))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def stops(self, message, *lines):
        r = same_as_interpreter(self, program(*lines))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stderr)

    def test_elements_and_printing(self):
        self.assertEqual(self.out("println(a, b) & println(a[2, 1], a[1, 1], size(a), size(a, 2), shape(a))",
                                  "b = a & b[1, 1] = b[2, 3] + b[1, 2] & a[2, 2] = 'x' & println(b[1, 1], a)".replace("'", '"'),
                                  'd = "o" & d[2, 1, 2] = "x" & println(d, d[2, :, :], d[:, 1, 2])'),
                         f"[[ab, c, ], [d, {LONG}, z]] [[, , ], [, , ]]\nd ab 6 3 [2, 3]\nzc [[ab, c, ], [d, x, z]]\n"
                         "[[[o, o], [o, o]], [[o, x], [o, o]]] [[o, x], [o, o]] [o, x]\n")

    def test_sections(self):
        self.assertEqual(self.out("println(a[1, :], a[:, 3], a[1:2, 1:2:1], a[2:1, :])", "a[1, :] = a[1, 3:1:-1] & println(a[1, :])",
                                  "a[2, :] = a[1, :] & a[:, 1] = \"k\" & println(a)", "a[:, 2:3] = [\"1\", \"2\"; \"3\", \"4\"] & println(a)",
                                  "a[:, :] = a[2:1:-1, 3:1:-1] & println(a)", "a[1:2, 1:2] = a[1:2, 2:3] & println(a)"),
                         f"[ab, c, ] [, z] [[ab, c], [d, {LONG}]] []\n[, c, ab]\n[[k, c, ab], [k, c, ab]]\n[[k, 1, 2], [k, 3, 4]]\n"
                         "[[4, 3, k], [2, 1, k]]\n[[3, k, k], [1, k, k]]\n")

    def test_a_store_that_reads_what_it_replaces(self):
        self.out("a[1, 1] = a[2, 2] & a[2, 2] = a[2, 2] + a[2, 2] & println(a)", "a = a[2, 2] & println(a)", "a = a + a & a = a & println(a)",
                 "al = a & al = al & al = al[2:1:-1, :] & al = transpose(transpose(al)) & println(al)", "a[1, :] = a[2, :] & a = a[2:1:-1, :] & println(a)")

    def test_allocatable(self):
        self.out("println(allocated(al)) & allocate al[2, 1] & println(al, al == \"\") & al = \"f\" & println(al)",
                 "al = a & println(al) & al = a[1:1, :] & println(al, size(al, 1)) & al[1, 3] = \"n\" & println(al) & deallocate al & println(allocated(al))",
                 "allocate deep[1, 2, 2] & deep[1, 2, 1] = \"p\" & println(deep) & al = a[1:0, :] & println(al, size(al))",
                 "do i = 1, 3 & al = a & al[1, 1] = al[1, 1] + \"+\" & a = al & end do & println(a)",
                 "i = 2 & string[i, i + 1] :: z & z[i, 3] = \"m\" & println(z)")
        self.stops("'al' is not allocated", "al[1, 1] = \"x\"")

    def test_literals(self):
        self.out('println(["a", "b"; "c", "d"], [shout("a"), null; w, q]) & s = ["a", w; "c", shout(a[1, 1])] & println(s)',
                 'q = "t" & s = [q, "x"; "y", q] & println(s) & const string[2, 2] :: c = ["g", "h"; "i", "j"] & println(c, c[1, 2])')

    def test_operators_and_built_ins(self):
        self.out('println(a == b, a /= "c", a < "c", "c" <= a, a + "!", "<" + a, a + a)', "println(a == q) & q = \"c\" & println(a == q, a + q)",
                 'println(any(a == "c"), count(a == "", 1), maxloc(a), minloc(a, 2), findloc(a, "z"), findloc(a, "c", 1))',
                 "println(transpose(a), reshape(a, [3, 2]), flatten(a), cshift(a, 1, 2), spread(a, 1, 2), text(a) + \"!\")",
                 "println(pack(a, a /= \"\"), merge(a, \"no\", a > \"b\"), merge(a, b, a == \"d\"), max(a, \"c\"), min(a, b))",
                 "println(join(a[1, :], \"-\"), lbound(a, 1), ubound(a), a[1, :] == a[2, :])",
                 "where a == \"\" & a = \"empty\" & elsewhere & a = a + \".\" & end where & println(a)".replace('"" &', '"" then &', 1),
                 "do w in a & print(w, \"\") & end do & println()")

    def test_one_dimension_too(self):
        self.assertEqual(self.out('v = ["a", "b", "a"] & println(pack(v, v == "a"), reshape(v, [1, 3]), spread(v, 1, 2), spread("x", 1, 2))',
                                  "println(shape(v), ubound(v), flatten(v), shout(v), glue(v, \"-\"), glue(v, v))"),
                         "[a, a] [[a, b, a]] [[a, b, a], [a, b, a]] [x, x]\n[3] [3] [a, b, a] [a!, b!, a!] [a-, b-, a-] [aa, bb, aa]\n")

    def test_procedures(self):
        self.out("println(rows(a), rows(a[:, 1:1]), rows([\"a\", \"b\"; \"c\", \"d\"]), twice(a), rows(twice(twice(a))))",
                 "(al, i) = both(a) & println(al, i) & println(through(twice, s + \"x\"), shout(a), glue(a, twice(a)))",
                 "call mark(@a) & call mark(@a[:, 2:3]) & call first(@a[2, :]) & println(a) & call fresh(@s) & println(s)",
                 "al = a & call mark(@al) & println(al) & r = tile(\"t\") & h = r & println(r.make(1), h.make(2))")

    def test_modules(self):
        self.out("println(grid, fixed, fixed[2, 1], fixed[1, :]) & @grid[1, 2] = \"p\" & @grid[2, :] = [\"q\", \"r\"] & println(grid, rows(grid))",
                 "@grid = \"all\" & call mark(@grid) & println(grid) & @notes = a & println(notes, size(notes)) & @notes = fixed & println(notes)")

    def test_maps(self):
        self.out('m["x"] = a & m["y"] = ["a", "b"; "c", "d"] & m["y"][1, 2] = m["y"][2, 1] + "!" & println(m, m["y"][1, 2], size(m["x"]))',
                 'al = get(m, "no") ?? m["y"] & println(al, m == m) & call mark(@m["y"]) & call remove(@m, "x") & println(m)',
                 'm = {"p": a, "q": b} & do k, each in m & println(k, each) & each = "changed" & end do & println(m)',
                 'r.m["k"] = a & r.m["k"][2, 3] = "end" & println(r, r.m["k"][2, 3])')
        with tempfile.TemporaryDirectory() as d:                 # (reported before running)
            path = os.path.join(d, "x.bor")
            with open(path, "w") as f:
                f.write(program('m["x"] = a & println(m["x"][1])'))
            built = boreas("emit-c", path)
            self.assertIn("so it takes 2 subscripts, got 1", built.stderr)
            self.assertTrue(rejected_alike(self, path, built))

    def test_mistakes(self):
        self.stops("index 4 out of bounds 1..3 in dimension 2", "i = 4 & a[1, i] = \"x\"")
        self.stops("slice 1:3 out of bounds 1..2 in dimension 1", "i = 3 & println(a[1:i, 1])")
        self.stops("array shape mismatch", "al = s & a = al")
        self.stops("array shape mismatch", 'a[1, :] = split("a b", " ")')
        self.stops("'line' has 1 dimension(s) but the value has 2", "line = a")
        self.stops("'a' has 2 dimension(s) but 1 subscript(s) were given", "println(a[1])")

    def test_four_dimensions_are_refused(self):               # (as for numbers)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.bor")
            with open(path, "w") as f:
                f.write("program t\n  string[2, 2, 2, 2] :: a\n  println(1)\nend program\n")
            self.assertIn("the declaration of 'a'", boreas("emit-c", path).stderr)


if __name__ == "__main__":
    unittest.main()
