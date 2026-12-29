"""Allocatable arrays as fields of a struct: `allocatable real[] :: pressure`. What each program must print is written here."""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cgen import c_flags
from boreas.cli import source_to_c
from boreas.lexer import LangError
from boreas.parser import parse
from boreas.printer import to_source

DEFS = """module kept
  public struct series
    allocatable real[] :: v
    subroutine push(inout self, real :: x)
      @self.v = [self.v, x]
    end subroutine
    function mean(self) -> real
      return sum(self.v) / size(self.v)
    end function
  end struct
  public series :: state
  public subroutine start(int :: n)
    allocate @state.v[n]
  end subroutine
  public subroutine swap(real[] :: a)
    @state.v = [9.0, 9.0, 9.0, 9.0, 9.0, 9.0]
    println(a)
  end subroutine
end module
interface fig
  function area(self) -> real
end interface
struct disc is fig
  real :: r
  function area(self) -> real
    return self.r
  end function
end struct
struct poly is fig
  allocatable real[] :: x
  function area(self) -> real
    return sum(self.x)
  end function
end struct
struct pt
  int :: x
  string :: s = "a"
end struct
struct bag
  int :: n
  allocatable real[] :: v
  allocatable string[] :: s
  allocatable real[,] :: g
  allocatable pt[] :: p
  real[2] :: w
end struct
struct outer
  bag :: b
  allocatable bag[] :: bs
  allocatable fig[] :: figs
  bag? :: extra
end struct
subroutine init(out bag :: a)
  @a.n = 3
  allocate @a.v[a.n]
  @a.w = 0.0
end subroutine
subroutine scale(inout real[] :: x)
  @x = 2.0 * x + 1.0
end subroutine
function pair() -> (real[] :: a, int :: b)
  return [4.0, 5.0], 2
end function
function make(int :: n) -> bag
  bag :: b
  int :: i
  b.v = []
  do i = 1, n
    b.v = [b.v, real(i)]
  end do
  return b
end function
"""
HEAD = "program t\nuse kept: series, state, start, swap\nbag :: a\nbag :: b\nouter :: o\n"


def build(body, defs=DEFS, head=HEAD):
    """The C text of a program with the statements `body`, and None; or None and the message about its mistake."""
    try:
        return source_to_c(defs + head + body + "\nend program\n", "t.bor", False)
    except LangError as err:
        return None, str(err)


class GrowingFields(unittest.TestCase):
    def output(self, body, **around):
        """What the program prints (and its error message), run with the memory checker."""
        with tempfile.TemporaryDirectory() as d:
            c, exe = os.path.join(d, "t.c"), os.path.join(d, "t")
            text, refused = build(body, **around)
            self.assertIsNone(refused)
            with open(c, "w") as f:
                f.write(text)
            built = subprocess.run([os.environ.get("CC", "cc"), *c_flags("cc"), "-g", "-fsanitize=address,undefined", "-o", exe, c,
                                    "-lm", "-pthread"], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            r = subprocess.run([exe], capture_output=True, text=True, timeout=120, env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"})
            self.assertNotIn("Sanitizer", r.stderr)
            self.assertNotIn("runtime error", r.stderr)
            return r.stdout + r.stderr

    def prints(self, body, *lines, **around):
        self.assertEqual(self.output(body, **around).splitlines(), list(lines))

    def stops(self, body, message):
        self.assertIn(message, self.output(body))

    def refused(self, body, message, defs=DEFS, head=HEAD):
        text, refused = build(body, defs, head)
        self.assertIsNone(text)
        self.assertIn(message, refused)

    def test_it_starts_not_allocated_and_takes_the_size_of_its_value(self):
        self.prints("println(allocated(a.v))\na.v = [1.0, 2.0]\nprintln(allocated(a.v), size(a.v), a.v)\n"
                    "a.v = [a.v, 3.0]\nprintln(a.v)\na.v = a.v[2:]\nprintln(a.v)\na.v = []\nprintln(size(a.v), allocated(a.v))",
                    "false", "true 2 [1.0, 2.0]", "[1.0, 2.0, 3.0]", "[2.0, 3.0]", "0 true")

    def test_elements_and_sections(self):
        self.prints("a.v = [1.0, 2.0, 3.0]\na.v[1] = 5.0\na.v[2:3] = 7.0\nprintln(a.v[1], a.v[2:3], sum(a.v))\na.v = 0.5\nprintln(a.v * 2.0)\n"
                    "a.s = [\"a\", \"bb\"]\na.s = [a.s, \"ccc\"]\na.s[1] = a.s[3]\nprintln(a.s)",
                    "5.0 [7.0, 7.0] 19.0", "[1.0, 1.0, 1.0]", "[ccc, bb, ccc]")

    def test_allocate_and_deallocate(self):
        self.prints("allocate a.g[2, 3]\na.g[2, 3] = 4.5\nprintln(a.g, size(a.g, 2))\ndeallocate a.g\nprintln(allocated(a.g))\n"
                    "allocate o.bs[2]\nallocate o.bs[2].v[1]\nprintln(o.bs[2].v, allocated(o.bs[1].v))",
                    "[[0.0, 0.0, 0.0], [0.0, 0.0, 4.5]] 3", "false", "[0.0] false")

    def test_a_copy_of_the_struct_has_its_own_arrays(self):
        self.prints("a.v = [1.0]\na.s = [\"x\"]\na.p = [pt(1), pt(2)]\nb = a\nb.v[1] = 9.0\nb.s = [b.s, \"y\"]\nb.p[1].s = \"new\"\n"
                    "println(a.v, a.s, a.p[1])\nprintln(b.v, b.s, b.p[1])\na = b\ndeallocate b.v\nprintln(a.v)",
                    "[1.0] [x] pt(x=1, s=a)", "[9.0] [x, y] pt(x=1, s=new)", "[9.0]")

    def test_structs_that_hold_them(self):
        self.prints("a.v = [1.0]\no.b = a\no.bs = [a, make(2)]\no.bs = [o.bs, make(3)]\no.bs[1].v = [o.bs[3].v, 8.0]\n"
                    "println(size(o.bs), o.bs[1].v, o.bs[2].v, o.b.v, a.v)\no.extra = a\nprintln(present(o.extra))",
                    "3 [1.0, 2.0, 3.0, 8.0] [1.0, 2.0] [1.0] [1.0]", "true")

    def test_values_of_an_interface(self):
        self.prints("poly :: q\nq.x = [1.0, 2.0]\no.figs = [disc(3.5), q]\no.figs = [o.figs, disc(4.0)]\nq.x = [0.0]\n"
                    "println(o.figs[1].area(), o.figs[2].area(), o.figs[3].area())", "3.5 3.0 4.0")

    def test_the_constructor(self):
        self.prints("a = bag(v = [1, 2], p = [pt(1)])\nprintln(a)",
                    "bag(n=0, v=[1.0, 2.0], s=not allocated, g=not allocated, p=[pt(x=1, s=a)], w=[0.0, 0.0])")

    def test_procedures(self):
        self.prints("call init(@a)\nprintln(a.v)\ncall scale(@a.v)\nprintln(a.v)\n(a.v, a.n) = pair()\nprintln(a.v, a.n)\n"
                    "println(make(3).v, make(3).v[2], size(make(4).v))",
                    "[0.0, 0.0, 0.0]", "[1.0, 1.0, 1.0]", "[4.0, 5.0] 2", "[1.0, 2.0, 3.0] 2.0 4")

    def test_a_struct_with_nothing_else_in_it_is_copied_too(self):
        self.prints("series :: s\nseries :: r\ns.v = [1.0]\nr = s\nr.v[1] = 2.0\nprintln(s.v, r.v)\ns.v = [5.0, 6.0]\nr = s\ndeallocate s.v\nprintln(r.v)",
                    "[1.0] [2.0]", "[5.0, 6.0]")

    def test_constants_and_defaults(self):
        defs = ("module m\npublic struct pt\nstring :: w = \"q\"\nend struct\npublic struct s\nint :: n\nallocatable real[] :: v\nallocatable pt[] :: p\n"
                "allocatable string[] :: t\nend struct\npublic struct r\ns :: a = s(v = [1.0, 2.0])\ns[2] :: b = s(v = [3.0])\nend struct\n"
                "public const s :: c = s(v = [1, 2], p = [pt(\"a\"), pt()], t = [\"x\", \"yy\"])\npublic const s :: d = s(n = 3)\n"
                "public const real :: total = sum(c.v)\npublic s :: e = s(v = [])\nend module\n")
        self.prints("x.b[1].v = [x.b[1].v, 4.0]\n@e.v = [e.v, 3.0]\nprintln(c)\nprintln(d, total)\nprintln(e.v, x.a.v, x.b[1].v, x.b[2].v)",
                    "s(n=0, v=[1.0, 2.0], p=[pt(w=a), pt(w=q)], t=[x, yy])",
                    "s(n=3, v=not allocated, p=not allocated, t=not allocated) 3.0", "[3.0] [1.0, 2.0] [3.0, 4.0] [3.0]",
                    defs=defs, head="program t\nuse m: r, s, c, d, e, total\nr :: x\n")
        for init, message in [("s(v = 1.0)", "field 'v' of s is an array, so it needs one"), ("s(v = [1.0; 2.0])", "it has 1 dimension(s) but the value has 2"),
                              ("s(v = [\"a\"])", "cannot assign string to real")]:
            with self.subTest(init):
                self.refused("println(k.n)", message, defs=defs.replace("end module", f"public const s :: k = {init}\nend module"), head="program t\nuse m: k\n")

    def test_methods_and_module_variables(self):
        self.prints("series :: s\ns.v = [1.0]\ncall @s.push(3.0)\nprintln(s.v, s.mean())\ncall start(2)\nprintln(state.v)\n"
                    "call swap(state.v)\nprintln(size(state.v))", "[1.0, 3.0] 2.0", "[0.0, 0.0]", "[0.0, 0.0]", "6")

    def test_an_array_replaced_while_a_loop_reads_it(self):
        self.prints("real :: x\na.v = [1.0, 2.0, 3.0]\ndo x in a.v\na.v = [x]\nprintln(x)\nend do\nprintln(a.v)",
                    "1.0", "2.0", "3.0", "[3.0]")

    def test_a_struct_that_may_be_missing(self):
        self.prints("bag? :: q\na.v = [1.0]\nq = a\nif present(q) then\nprintln(q.v, allocated(q.v), allocated(q.s))\nend if",
                    "[1.0] true false")

    def test_mistakes_found_when_it_runs(self):
        for body, message in [
                ("println(a.v)", "'a.v' is not allocated; use 'allocate a.v[...]' first"),
                ("println(size(a.v))", "'a.v' is not allocated"), ("a.v[1] = 1.0", "'a.v' is not allocated"),
                ("a.v = 1.0", "'a.v' is not allocated"), ("deallocate a.v", "cannot deallocate 'a.v': it is not allocated"),
                ("allocate a.v[1]\nallocate a.v[1]", "cannot allocate 'a.v': it is already allocated"),
                ("a.v = [1.0]\nprintln(a.v[2])", "index 2 out of bounds 1..1"),
                ("a.n = -1\nallocate a.v[a.n]", "array extents must be non-negative integers")]:
            with self.subTest(body):
                self.stops(body, message)

    def test_mistakes_found_before_it_runs(self):
        for body, message in [
                ("allocate a.w[3]", "'a.w' is not an allocatable array"), ("println(allocated(a.n))", "allocated() needs the name of an allocatable array"),
                ("allocate a.v[2, 2]", "'a.v' has 1 dimension(s) but 2 extent(s) were given"),
                ("a.v = [1.0, 2.0; 3.0, 4.0]", "'a.v': it has 1 dimension(s) but the value has 2"),
                ("a.v = null", "an array cannot be null (deallocate it instead)"), ("a.v = [\"x\"]", "cannot assign string to real"),
                ("a = bag(v = 1.0)", "field 'v' of bag is an array, so it needs one"),
                ("allocate @a.v[2]", "'a' is a local variable"), ("allocate a.v", "expected the extents, as in 'allocate s.p[n]'"),
                ("allocate a.v[1:2]", "the extents are single numbers")]:
            with self.subTest(body):
                self.refused(body, message)

    def test_mistakes_in_a_procedure(self):
        for head, body, message in [
                ("inout bag :: a", "allocate a.v[2]", "write 'allocate @a.v[...]'"), ("inout bag :: a", "deallocate a.v", "write 'deallocate @a.v'"),
                ("bag :: a", "allocate a.v[2]", "'a.v' is part of an 'in' parameter and cannot be allocated")]:
            with self.subTest(body):
                self.refused("", message, defs=DEFS + f"subroutine bad({head})\n{body}\nend subroutine\n")

    def test_mistakes_in_the_declaration(self):
        for field, message in [("allocatable real[] :: v = [1.0]", "cannot have an initializer"), ("allocatable real :: v", "needs its rank"),
                               ("allocatable real[3] :: v", "no sizes"), ("allocatable real?[] :: v", "optional values"),
                               ("allocatable nothing[] :: v", "unknown type 'nothing'"), ("allocatable s[] :: v", "contains itself")]:
            with self.subTest(field):
                self.refused("", message, defs=f"struct s\n{field}\nend struct\n", head="program t\n")

    def test_the_printer_writes_it_back(self):
        source = "struct s\n  allocatable real[,] :: v\nend struct\n\nprogram t\n  s :: a\n  allocate a.v[2, 3]\n  deallocate a.v\nend program t\n"
        once = to_source(parse(source))
        for line in ("allocatable real[,] :: v", "allocate a.v[2, 3]", "deallocate a.v"):
            self.assertIn(line, once)
        self.assertEqual(to_source(parse(once)), once)


if __name__ == "__main__":
    unittest.main()
