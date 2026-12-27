"""Allocatable arrays of records and of interface values: `allocatable city[] :: cities`. What each program must print is written here."""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cgen import c_flags
from boreas.cli import source_to_c
from boreas.lexer import LangError

DEFS = """module kept
  public record item
    int :: n = 7
    string :: s = "x"
    int[2] :: v = [1, 2]
    map[string, int] :: m
    subroutine grow(inout self)
      @self.n = self.n + 1
      @self.s = self.s + "+"
    end subroutine
    function twice(self) -> int
      return 2 * self.n
    end function
  end record
  public allocatable item[] :: store
  public subroutine keep(item :: x)
    if not allocated(store) then
      @store = []
    end if
    @store = [store, x]
  end subroutine
end module
interface fig
  function area(self) -> int
end interface
record sq is fig
  int :: a = 1
  function area(self) -> int
    return self.a * self.a
  end function
end record
record box is fig
  int :: w = 1
  string :: name = "box"
  function area(self) -> int
    return self.w
  end function
end record
record pt
  int :: x = 0
  int :: y = 5
end record
record line
  pt :: p
  pt[2] :: q
  string? :: note
end record
function more(pt[] :: a, int :: k) -> pt[]
  return [a, pt(k)]
end function
function upto(int :: n) -> pt[]
  allocatable pt[] :: r
  int :: i
  r = []
  do i = 1, n
    r = [r, pt(i)]
  end do
  return r
end function
function figs(int :: n) -> fig[]
  allocatable fig[] :: r
  r = [sq(n)]
  if n > 1 then
    r = [r, box(n)]
  end if
  return r
end function
subroutine shift(inout pt[] :: a)
  int :: i
  do i = 1, size(a)
    @a[i].x = a[i].x + 100
  end do
end subroutine
subroutine fresh(out pt[] :: a)
  @a = pt(4, 4)
end subroutine
subroutine bump(inout pt :: p, inout pt :: q)
  @p.y = p.y + 1
  @q.x = q.x + 1
end subroutine
subroutine early(int :: n)
  allocatable line[] :: l
  allocate l[n]
  l[1].note = "a note"
  if n > 1 then
    return
  end if
  println(l[1].note ?? "none")
end subroutine
"""

# name -> (the statements of the program, what it prints or, after "!", the error it stops with)
CASES = {
    "starts empty and grows": ("allocatable pt[] :: a\nprintln(allocated(a))\na = []\nprintln(allocated(a), size(a))\na = [a, pt(1)]\na = [a, pt(2, 3)]\n"
                               "println(size(a), a)", "false\ntrue 0\n2 [pt(x=1, y=5), pt(x=2, y=3)]\n"),
    "allocate gives the defaults": ("allocatable item[] :: a\nallocate a[2]\nprintln(a[2].n, a[2].s, a[2].v, a[2].m)\ndeallocate a\nprintln(allocated(a))\n"
                                    "allocate a[1]\na[1].n = 3\nprintln(size(a), a[1].n)", "7 x [1, 2] {}\nfalse\n1 3\n"),
    "each element is a copy": ("allocatable item[] :: a, b\nitem :: i = item(1, \"one\")\na = [i, i]\nb = a\ni.s = \"changed\"\na[1].s = \"first\"\na[1].v[2] = 9\n"
                               "a[1].m[\"k\"] = 4\nprintln(a[1].s, a[2].s, b[1].s, a[1].v, b[1].v, size(a[1].m), size(b[1].m))",
                               "first one one [1, 9] [1, 2] 1 0\n"),
    "from itself": ("allocatable item[] :: a\na = [item(1, \"a\"), item(2, \"b\"), item(3, \"c\")]\na = a\na = a[3:1:-1]\nprintln(a[1].s, a[3].s)\na = a[1:2]\n"
                    "println(size(a), a[2].s)\na = [a[2], a, a[1]]\nprintln(size(a), a[1].s, a[4].s)\na[1] = a[4]\nprintln(a[1].s)\na = a[1]\nprintln(a[3].s)\n"
                    "a = a[2:1]\nprintln(size(a), allocated(a))", "c a\n2 b\n4 b c\nc\nc\n0 true\n"),
    "one record in every element": ("allocatable pt[] :: a\nallocate a[3]\na = pt(8)\na[2:3] = pt(9)\nprintln(a[1].x, a[2].x, a[3].x)", "8 9 9\n"),
    "functions": ("allocatable pt[] :: a\npt[1] :: b\na = more(b, 1)\na = more(a, 2)\nprintln(size(a), a[3].x)\na = upto(4)\nprintln(size(a), a[4])\na = upto(0)\n"
                  "println(size(a))\nprintln(size(more(upto(2), 7)))", "3 2\n4 pt(x=4, y=5)\n0\n3\n"),
    "inout and out": ("allocatable pt[] :: a\na = upto(2)\ncall shift(@a)\nprintln(a[1].x, a[2].x)\ncall fresh(@a)\nprintln(a)\ncall bump(@a[2], @a[1])\n"
                      "println(a)", "101 102\n[pt(x=4, y=4), pt(x=4, y=4)]\n[pt(x=5, y=4), pt(x=4, y=5)]\n"),
    "loops": ("allocatable pt[] :: a\npt :: p\nint :: t = 0\na = upto(3)\ndo p in a\n  t = t + p.x\n  a = [a, p]\nend do\nprintln(t, size(a))\n"
              "do p in a[5:]\n  println(p.x)\nend do", "6 6\n2\n3\n"),
    "a record's own functions": ("allocatable item[] :: a\na = [item(1), item(2)]\ncall @a[2].grow()\nprintln(a[2].n, a[2].s, a[2].twice())", "3 x+ 6\n"),
    "records in records": ("allocatable line[] :: a\nallocate a[2]\na[2].p.x = 3\na[2].q[1] = pt(6)\na[1].note = \"hi\"\na = [a[2], a[1]]\n"
                           "println(a[1].p.x, a[1].q[1].x, a[2].note ?? \"-\", a[1].note ?? \"-\")\ncall early(1)\ncall early(2)", "3 6 hi -\na note\n"),
    "two dimensions": ("allocatable pt[,] :: g\nallocate g[2, 3]\ng[2, 3].x = 1\nprintln(shape(g), size(g, 2), g[2, 3].x, g[1, 1].x)\ng = [pt(1), pt(2)]\n",
                       "[2, 3] 3 1 0\n!line %d: 'g' has 2 dimension(s) but the value has 1"),
    "a matrix literal": ("allocatable item[,] :: g\ng = [item(1), item(2); item(3), item(4)]\nprintln(shape(g), g[2, 1].n)\ng = transpose(g)\nprintln(g[2, 1].n)",
                         "[2, 2] 3\n2\n"),
    "a module's array": ("call keep(item(1, \"one\"))\ncall keep(item(2, \"two\"))\nprintln(size(store), store[2].s)\n@store[1].s = \"new\"\n@store = [store, store[1]]\n"
                         "println(store[3].s)\ndeallocate @store\nprintln(allocated(store))\nallocate @store[1]\nprintln(store[1].n)", "2 two\nnew\nfalse\n7\n"),
    "moving the elements": ("allocatable pt[] :: a, b\na = upto(3)\nb = cshift(a, 1)\nprintln(b[1].x)\nb = pack(a, [true, false, true])\nprintln(size(b), b[2].x)\n"
                            "b = reshape(a, [3])\nprintln(size(b), lbound(b, 1), ubound(b, 1))", "2\n2 3\n3 1 3\n"),
    "generators": ("allocatable pt[] :: a\nint :: k\na = [(pt(k, k * k) do k = 1, 3)]\nprintln(a[3].y)\na = [a, (pt(k) do k = 1, 2), a[1]]\nprintln(size(a), a[6].y)", "9\n6 1\n"),
    "interface values": ("allocatable fig[] :: f\nfig :: x\nint :: t = 0\nsq[2] :: two = sq(3)\nf = []\nf = [f, sq(2)]\nf = [f, box(7, \"big\")]\nf = [f, two]\ndo x in f\n"
                         "  t = t + x.area()\nend do\nprintln(size(f), t, f[2])\nf[1] = box(1)\nprintln(f[1].area())\nf = two\nprintln(size(f), f[1].area())\n"
                         "f = figs(1)\nprintln(size(f))\nf = figs(5)\nprintln(size(f), f[2].area())\nselect type f[2] as b\n  case box\n    println(b.name)\n  case default\n"
                         "    println(0)\nend select\ndeallocate f\nprintln(allocated(f))", "4 29 box(w=7, name=big)\n1\n2 9\n1\n2 5\nbox\nfalse\n"),
    "interface values never given": ("allocatable fig[] :: f\nallocate f[2]\nf[1] = sq(1)\nprintln(f[1].area())\nprintln(f[2].area())", "1\n!"),
    "interface matrix": ("allocatable fig[,] :: f\nf = [sq(1), box(2); box(3), sq(4)]\nprintln(shape(f), f[2, 2].area(), f[2, 1].area())", "[2, 2] 16 3\n"),
    "a new one each time a loop runs": ("int :: i\ndo i = 1, 2\n  allocatable item[] :: a\n  println(allocated(a))\n  a = [item(i)]\n  println(a[1].n)\nend do", "false\n1\nfalse\n2\n"),
    "read before it is there": ("allocatable item[] :: a\nprintln(a[1].n)", "!line %d: 'a' is not allocated; use 'allocate a[...]' first"),
    "written before it is there": ("allocatable item[] :: a\na[1].n = 2", "!line %d: 'a' is not allocated; use 'allocate a[...]' first"),
    "filled before it is there": ("allocatable item[] :: a\na = item(2)", "!line %d: 'a' is not allocated; use 'allocate a[...]' first"),
    "passed before it is there": ("allocatable pt[] :: a\ncall shift(@a)", "!line %d: 'a' is not allocated; use 'allocate a[...]' first"),
    "looped over before it is there": ("allocatable pt[] :: a\npt :: p\ndo p in a\nend do", "!line %d: 'a' is not allocated; use 'allocate a[...]' first"),
    "allocated twice": ("allocatable item[] :: a\na = [item(1)]\nallocate a[2]", "!line %d: cannot allocate 'a': it is already allocated (deallocate it first)"),
    "freed twice": ("allocatable item[] :: a\nallocate a[2]\ndeallocate a\ndeallocate a", "!line %d: cannot deallocate 'a': it is not allocated"),
    "past the end": ("allocatable item[] :: a\na = [item(1)]\nprintln(a[2].n)", "!line %d: index 2 out of bounds 1..1"),
    "a negative size": ("allocatable item[] :: a\nint :: n = -1\nallocate a[n]", "!line %d: array extents must be non-negative integers"),
    "many": ("allocatable item[] :: a\nint :: i\na = []\ndo i = 1, 300\n  a = [a, item(i, \"number\" + text(i))]\nend do\nprintln(size(a), a[300].s, a[1].s)", "300 number300 number1\n"),
}


def to_c(source):
    text, refused = source_to_c(source, "p.bor", False)
    if refused:
        raise AssertionError(refused)
    return text


def program(body):
    lines = []
    for line in body.split("\n"):                 # `allocatable pt[] :: a, b` for short: one declaration a line
        head, names = line.split(" :: ", 1) if line.startswith("allocatable ") else (None, None)
        lines += [f"{head} :: {n}" for n in names.split(", ")] if head else [line]
    return DEFS + "program t\n  use kept: item, store, keep\n" + "".join(f"  {x}\n" for x in lines) + "end program t\n"


class GrowingRecords(unittest.TestCase):
    maxDiff = None

    def check(self, flags):
        with tempfile.TemporaryDirectory() as tmp:
            for i, (name, (body, want)) in enumerate(CASES.items()):
                with self.subTest(name):
                    source = program(body)
                    c, exe = os.path.join(tmp, f"p{i}.c"), os.path.join(tmp, f"p{i}")
                    with open(c, "w") as f:
                        f.write(to_c(source))
                    built = subprocess.run([os.environ.get("CC", "cc"), *c_flags("cc"), *flags, "-o", exe, c, "-lm", "-pthread"], capture_output=True, text=True)
                    self.assertEqual(built.returncode, 0, built.stderr[-1500:])
                    r = subprocess.run([exe], capture_output=True, text=True, timeout=120,       # (the program's own arrays live until it ends)
                                       env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"})
                    out, stop, error = want.partition("!")
                    self.assertEqual(r.stdout, out, r.stderr[-1500:])
                    if not stop:
                        self.assertEqual((r.stderr, r.returncode), ("", 0))
                    else:
                        self.assertEqual(r.returncode, 1, r.stderr[-1500:])
                        last = source.count("\n") - 1                       # (the last statement, or the one the loop stops at)
                        self.assertIn(error.replace("line %d: ", ""), r.stderr)
                        self.assertRegex(r.stderr, r"^error: line \d+: ")
                        self.assertLessEqual(int(r.stderr.split()[2].rstrip(":")), last)

    def test_what_they_print(self):
        self.check([])

    def test_what_they_print_with_the_memory_checker(self):
        self.check(["-g", "-O0", "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined"])

    def test_mistakes_are_reported_before_running(self):
        for body, message in (("allocatable pt[] :: a\na = [sq(1)]", "cannot assign sq to pt"), ("allocatable fig[] :: a\na = [pt(1)]", None),
                              ("allocatable pt[] :: a\na = [1, 2]", None), ("allocatable pt[] :: a\na = [a, sq(1)]", None),
                              ("allocatable fig[] :: a\na[1] = pt(1)", None)):
            with self.subTest(body):
                with self.assertRaises(LangError) as caught:
                    to_c(program(body))
                self.assertIn(message or "line ", str(caught.exception))
                self.assertNotIn("not supported", str(caught.exception))
