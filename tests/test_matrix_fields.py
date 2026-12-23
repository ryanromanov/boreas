"""Records with fields that are matrices (`real[2, 3] :: g`), and array fields of complex numbers. Each program is run compiled and by
the interpreter, and the two must agree."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, same_as_interpreter

VALUES = {"int": ["1", "2", "3", "4", "5", "6"], "int8": ["1", "2", "3", "4", "5", "6"], "real32": ["0.1", "1.5", "2.5", "3.5", "4.5", "5.5"],
          "logical": ["true", "false", "true", "true", "false", "true"],
          "string": ['"ab"', '"c"', '""', '"d"', '"a piece of text that is a good deal longer than the others"', '"z"'],
          "complex": ["cmplx(1.0, 2.0)", "cmplx(0.0, 1.0)", "cmplx(2.0, 0.0)", "cmplx(3.0, 3.0)", "cmplx(4.0, 0.5)", "cmplx(5.0, 0.0)"]}
DEFS = """module store
  public record saved
    KIND[2, 3] :: g
  end record
  public saved :: kept
end module
interface figure
  function tell(self) -> KIND
end interface
record box
  int :: before = 1
  KIND[2, 3] :: g
  int :: after = 2
  function tell(self) -> KIND
    return self.g[2, 3]
  end function
  function row(self, int :: i) -> KIND[]
    return self.g[i, :]
  end function
  subroutine setrow(inout self, int :: i, KIND[] :: x)
    @self.g[i, :] = x
  end subroutine
end record
record sq
  KIND[2, 2] :: g = [V1, V2; V3, V4]
  KIND[2, 2] :: h = V5
end record
record cube
  KIND[2, 1, 2] :: g
  KIND[0, 3] :: none
end record
record outer
  box :: b
  sq[2] :: s
  box? :: q
end record
function make(int :: n) -> box
  box :: b
  b.g = V1
  b.g[1, n] = V2
  return b
end function
function count_of(KIND[,] :: x) -> int
  return size(x)
end function
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
subroutine two(inout KIND[] :: x, inout KIND[] :: y)
  @x = V5
  @y[1] = V6
end subroutine
subroutine vec(inout KIND[] :: x)
  @x[2] = V6
end subroutine
subroutine block(inout KIND[,] :: x)
  @x[2, 2] = V6
end subroutine
subroutine one(inout KIND :: x)
  @x = V5
end subroutine
subroutine change(inout box :: b)
  @b.g[1, 2] = V6
  @b.g[:, 3] = V4
end subroutine
program t
  use store: saved, kept
  box :: b
  box :: c
  sq :: s
  cube :: u
  outer :: o
  saved :: z
  figure :: f
  box? :: q
  box[2] :: bs
  KIND[2, 3] :: a = [V1, V2, V3; V4, V5, V6]
  allocatable KIND[,] :: al
  allocatable KIND[] :: v
  int :: i
  int :: j
  b.g = a
"""


def program(kind, *lines):
    source = DEFS + "".join(f"  {x.strip()}\n" for line in lines for x in line.split(" & ")) + "end program\n"
    for i, v in enumerate(VALUES[kind]):
        source = source.replace(f"V{i + 1}", v)
    return source.replace("KIND", kind)


class MatrixFields(unittest.TestCase):
    def each(self, *lines, kinds=VALUES):
        out = {}
        for kind in kinds:
            with self.subTest(kind=kind):
                r = same_as_interpreter(self, program(kind, *lines))
                self.assertEqual(r.returncode, 0, r.stderr)
                out[kind] = r.stdout
        return out

    def stops(self, message, *lines, kind="int"):
        with self.subTest(message=message, kind=kind):
            r = same_as_interpreter(self, program(kind, *lines))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(message, r.stderr)

    def test_what_it_prints(self):
        out = self.each("println(b, c.g) & c.g[2, 1] = c.g[1, 1] & c.g[1, 3] = V4 & println(c)", "println(s)", kinds=["int", "string"])
        self.assertEqual(out["int"], "box(before=1, g=[[1, 2, 3], [4, 5, 6]], after=2) [[0, 0, 0], [0, 0, 0]]\n"
                                     "box(before=1, g=[[0, 0, 4], [0, 0, 0]], after=2)\nsq(g=[[1, 2], [3, 4]], h=[[5, 5], [5, 5]])\n")

    def test_elements_and_whole_fields(self):
        self.each("do i = 1, 2 & do j = 1, 3 & print(b.g[i, j], \"\") & c.g[i, j] = b.g[i, 1] & end do & end do & println(c)",
                  "b.g[2, 3] = b.g[1, 1] & a = b.g & al = b.g & al[1, 1] = V6 & println(a, al, b) & b.g = b.g & b.g = V2 & println(b)",
                  "c = b & c.g[1, 1] = V6 & println(b, c, c.g == b.g, size(b.g), size(b.g, 2), shape(b.g))",
                  "s.g = transpose(s.g) & println(s) & s.g[1, :] = s.g[:, 1] & s.h = s.g & println(s, count_of(b.g), count_of(make(1).g))",
                  "b.g[idx(1), idx(2)] = make(3).g[idx(2), idx(3)] & println(b)")

    def test_sections(self):
        self.each("println(b.g[1, :], b.g[:, 2:3], b.g[2, 3:1:-1], b.g[1:0, :], make(2).g[1, :])",
                  "b.g[1, :] = V6 & println(b) & b.g[:, 1] = b.g[2, 1:2] & println(b) & b.g[:, :] = b.g[2:1:-1, :] & println(b)",
                  "b.g[:, 2:3] = [V6, V5; V4, V3] & println(b) & b.g[:, 2:3] = b.g[:, 1:2] & println(b)")

    def test_constructors_and_defaults(self):
        self.each("b = box(5, a, 6) & println(b) & b = box(g = [V6, V5, V4; V3, V2, V1]) & println(b, sq(), sq(h = [V1, V2; V3, V4]))",
                  "s.g[1, 1] = V6 & s = sq() & println(s)")

    def test_three_dimensions_and_none(self):
        self.each("println(u, size(u.none), size(u.none, 2)) & u.g = V2 & u.g[2, 1, 2] = V5 & println(u, u.g[2, 1, 2], u.g[:, 1, :], size(u.g, 3))",
                  "u.g[:, :, 1] = V1 & u.none = V1 & println(u, u.none[:, 1])")

    def test_records_in_records_arrays_and_optionals(self):
        self.each("o.b.g = a & o.b.g[1, :] = V6 & o.s[2].g[2, 1] = V6 & println(o, o.b.g[2, 3], o.s[2].g[:, 1])",
                  "bs[2] = b & bs[1].g[2, :] = bs[2].g[1, :] & println(bs, bs[1].g[2, 2]) & o.q = b & println(o.q, need(o.q).g[2, 1])",
                  "q = b & if present(q) then & println(q.g[2, 3]) & end if & f = b & println(f, f.tell(), b.row(2)) & v = b.row(2) & call @b.setrow(1, v) & println(b)")

    def test_passed_as_inout(self):
        self.each("call vec(@b.g[2, :]) & call vec(@b.g[:, 1]) & println(b) & call block(@b.g) & call block(@b.g[:, 2:3]) & println(b)",
                  "call one(@b.g[1, 1]) & call change(@b) & call change(@bs[2]) & println(b, bs) & call two(@b.g[1, 2:3], @b.g[:, 1]) & println(b)")

    def test_modules(self):
        self.each("println(kept) & @kept.g = a & @kept.g[1, 2] = V6 & println(kept.g, kept.g[2, 3]) & @kept.g[2, :] = V1 & z = kept & println(kept, z)")

    def test_made_again_and_again(self):
        self.each("do i = 1, 20 & b.g = a & c = b & bs[1] = c & o.q = b & q = o.q & call block(@b.g[:, 1:2]) & b = make(2) & al = make(3).g & v = b.row(1) & end do",
                  "println(b, bs, o, al, v)", kinds=["string", "complex"])

    def test_mistakes(self):
        self.stops("index 4 out of bounds 1..3 in dimension 2", "i = 4 & println(b.g[1, i])")
        self.stops("index 9 out of bounds 1..2 in dimension 1", "i = 9 & b.g[idx(i), idx(i)] = V1")
        self.stops("slice 1:4 out of bounds 1..3 in dimension 2", "i = 4 & println(b.g[1, 1:i])")
        self.stops("'b.g' has 2 dimension(s) but 1 subscript(s) were given", "println(b.g[1])")
        self.stops("'bs.g' has 2 dimension(s) but 1 subscript(s) were given", "bs[1].g[1] = V1")
        self.stops("array shape mismatch", "al = [V1, V2; V3, V4] & b.g = al")
        self.stops("field 'g' of box is an array of shape (2, 3), got shape (2, 2)", "al = [V1, V2; V3, V4] & b = box(g = al)")
        for kind in ("int", "string"):
            self.stops("'b.g' is passed as inout and also as another argument to two", "call two(@b.g[1, :], @b.g[:, 1])", kind=kind)

    def test_a_matrix_of_interface_values_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.bor")
            with open(path, "w") as f:
                f.write("interface p\n  function x(self) -> int\nend interface\nrecord r\n  p[2, 2] :: g\nend record\nprogram t\n  r :: a\n  println(a)\nend program\n")
            self.assertIn("field 'g' of record 'r'", boreas("emit-c", path).stderr)


if __name__ == "__main__":
    unittest.main()
