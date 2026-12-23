"""Records: matrices of records and sections of arrays of them, `out` records with array fields, `where` on a field, fields of an
optional record, and the stack a program runs on. Each program is run compiled and by the interpreter, and the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import same_as_interpreter

VALUES = {"int": ["1", "2", "3", "4", "5", "6"],
          "string": ['"ab"', '"c"', '""', '"d"', '"a much longer piece of text than the others"', '"z"'],
          "complex": ["cmplx(1.0, 2.0)", "cmplx(0.0, 1.0)", "cmplx(2.0, 0.0)", "cmplx(3.0, 3.0)", "cmplx(4.0, 0.5)", "cmplx(5.0, 0.0)"]}

# In the programs T is the kind of the values and L1 to L6 are values of it; `; ` ends a line.
MATRIX_DEFS = """module store
  public record spot
    T :: x
    int :: n = 3
  end record
  public spot[2, 2] :: field
  public const spot[2, 2] :: fixed = spot(L1, 2)
end module
interface shown
  function show(self) -> T
end interface
record pt
  T :: x
  T[2] :: v
  function show(self) -> T
    return self.x
  end function
  subroutine set(inout self, T :: x)
    @self.x = x
  end subroutine
end record
record grid
  pt[2, 3] :: g
  pt[2] :: row
  int :: n
end record
record deep
  grid[2, 1] :: gs
  pt[2, 1, 2] :: cube
end record
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
function p(T :: x) -> pt
  return pt(x, [x, L2])
end function
function make() -> pt[,]
  pt[2, 2] :: r
  r[1, 2] = p(L5)
  return r
end function
function cnt(pt[,] :: x) -> int
  return size(x, 2)
end function
function cnt1(pt[] :: x) -> int
  return size(x)
end function
function pick(grid :: g) -> pt
  return g.g[2, 3]
end function
subroutine touch(inout pt :: q)
  @q.x = L6
  @q.v[2] = L5
end subroutine
subroutine all(inout pt[,] :: q)
  @q[1, 2] = p(L6)
  @q[2, 1].x = L5
end subroutine
subroutine vec(inout pt[] :: q)
  @q[1].x = L6
end subroutine
subroutine two(inout pt :: q, inout pt :: r)
  @q = r
end subroutine
subroutine mix(inout pt :: q, inout T :: x)
  @x = L5
  @q.x = L1
end subroutine
subroutine twosec(inout pt[] :: q, inout pt[] :: r)
  @q[1] = r[2]
  @r[1].x = L5
end subroutine
subroutine fresh(out pt :: q)
  @q.x = L4
  @q.v = L5
end subroutine
subroutine num(inout T :: x)
  @x = L3
end subroutine
program t
  use store: spot, field, fixed
  pt[2, 3] :: a
  pt[2, 3] :: b
  pt[2, 2] :: c
  pt[2, 1, 2] :: d
  pt[3] :: v
  pt[2] :: w
  pt :: q
  grid :: m
  grid :: m2
  deep :: e
  shown :: f
  spot :: z
  int :: i
  int :: j
MAIN
end program
"""
MATRIX = {
    'el': 'a[1, 2] = p(L1); a[2, 3].x = L4; a[2, 3].v[1] = L5; println(a, a[1, 2], a[2, 3].v[1], a[1, 2].v)',
    'fill': 'a = p(L1); a[1, 1] = p(L2); println(a); a = a[1, 1]; println(a)',
    'copy': 'a = p(L1); b = a; b[1, 1].x = L6; println(a, b)',
    'lit': 'c = [p(L1), p(L2); p(L3), p(L4)]; println(c); println([p(L1), p(L2); p(L3), p(L4)])',
    'litself': 'c = [p(L1), p(L2); p(L3), p(L4)]; c = [c[2, 2], c[2, 1]; c[1, 2], c[1, 1]]; println(c)',
    'init': 'pt[2, 2] :: k = [p(L1), p(L2); p(L3), p(L4)]; pt[2, 2] :: l = p(L5); println(k, l)',
    'bad': 'println(a[3, 1])',
    'bad2': 'i = 4; a[1, i] = p(L1)',
    'bad3': 'println(a[1])',
    'bad4': 'a[1] = p(L1)',
    'badsh': 'a = make()',
    'badsh2': 'm.g = make()',
    'badsh3': 'm = grid(make(), w, 1)',
    'badlit': 'm.row = v',
    'order': 'a[idx(1), idx(2)] = p(L1); println(a[idx(2), idx(1)].x, a[idx(1), idx(4)].x)',
    'sec': 'a[1, 2] = p(L1); println(a[1, :], a[:, 2], a[:, 2:3], a[1, 3:1:-1])',
    'secset': 'a[1, :] = p(L1); println(a); a[2, :] = a[1, :]; a[1, 1:2] = [p(L4), p(L5)]; println(a)',
    'secself': 'a[1, 1] = p(L1); a[1, 2] = p(L2); a[1, 3] = p(L3); a[1, 1:3] = a[1, 3:1:-1]; println(a); a[:, :] = a[2:1:-1, :]; println(a); a[1, 1:2] = a[1, 2:3]; println(a); a[1:2, 1] = a[2, 3]; println(a)',
    'secbad': 'a[1, :] = w',
    'secbad2': 'println(a[1, 2:5])',
    'vsec': 'v[1] = p(L1); v[2] = p(L2); println(v[2:3], v[1:0]); v[2:3] = v[1:2]; println(v); v[1:3] = v[3:1:-1]; println(v); v[1:3] = v; v = v[3:1:-1]; println(v); v[:] = p(L6); println(v)',
    'vsec2': 'v[1] = p(L1); v[3:1:-1] = v; println(v)',
    'fld': 'm.g[1, 2] = p(L1); m.g[2, 3].x = L2; m.g[2, 3].v[2] = L4; println(m, m.g, m.g[2, 3].v)',
    'fldsec': 'm.g[1, :] = p(L1); m.g[2, 1:2] = m.g[1, 2:3]; println(m.g[2, :], m.g); m.g[1, 1:2] = m.row; m.row = m.g[2, 1:2]; m.row[1:1] = p(L6); println(m)',
    'fldself': 'm.g[1, 1] = p(L1); m.g = m.g[2:1:-1, :]; println(m.g); m.g = m.g; m.g = m.g[2, 1]; println(m)',
    'fldcopy': 'm.g[1, 1] = p(L1); m2 = m; m2.g[1, 1].x = L6; a = m.g; a[1, 1].x = L5; println(m, m2, a)',
    'cons': 'm = grid(a, w, 1); println(m); m = grid(g = [p(L1), p(L2), p(L3); p(L4), p(L5), p(L6)], n = 2, row = [p(L1), p(L2)]); println(m, pick(m))',
    'deep': 'e.gs[2, 1].g[1, 3].v[2] = L5; e.gs[1, 1] = m; e.cube[2, 1, 2] = p(L4); println(e, e.gs[2, 1].g[1, 3], e.cube[2, 1, 2].x); println(e.gs[2, 1].g[1, 3].v[2])',
    'r3': 'd[2, 1, 2] = p(L1); println(d, d[:, 1, 2], d[2, :, :], size(d, 3)); d[:, :, 1] = p(L2); println(d)',
    'size': 'println(size(a), size(a, 2), size(m.g), size(m.g, 2), size(make(), 1), cnt(a), cnt(make()), cnt1(a[1, :]), cnt1(m.g[:, 1]), cnt(m.g))',
    'res': 'c = make(); println(c, make()); println(make())',
    'inout': 'call touch(@a[1, 2]); call touch(@m.g[2, 1]); call touch(@m.row[1]); println(a, m); call all(@c); call all(@m.g); println(c, m)',
    'inoutsec': 'call vec(@a[2, :]); call vec(@v[2:3]); call vec(@m.g[1, :]); println(a, v, m)',
    'two': 'a[1, 1] = p(L1); a[1, 2] = p(L2); i = 1; call two(@a[1, 1], @a[i, 2]); println(a)',
    'twobad': 'i = 1; call two(@a[1, 1], @a[1, i])',
    'out': 'call fresh(@a[1, 2]); call fresh(@m.g[2, 2]); println(a, m); call fresh(@m.row[2]); println(m.row)',
    'two3': 'm.g[1, 1] = p(L1); i = 2; call two(@m.g[1, i], @m.g[1, 1]); println(m); call two(@m.g[1, 1], @m.row[2]); println(m); call two(@m.g[1, i], @m.g[1, 2])',
    'two4': 'v[1] = p(L1); i = 3; call two(@v[i], @v[1]); println(v); call two(@v[i], @v[3])',
    'two7': 'call twosec(@a[1, :], @a[2, :]); println(a); call twosec(@a[1, :], @a[:, 1])',
    'num': 'call num(@a[1, 2].x); call num(@a[2, 2].v[1]); println(a)',
    'meth': 'a[1, 2] = p(L1); println(a[1, 2].show()); call @a[2, 1].set(L4); println(a); f = a[1, 2]; println(f.show())',
    'each': 'a[1, 2] = p(L1); do q in a; println(q); a = p(L2); end do; do q in a[1, :]; print(q.x, ""); end do; do q in m.g; print(q.x, ""); q = p(L1); end do; do q in v; print(q.v[1], ""); end do; println()',
    'loop': 'do i = 1, 2; do j = 1, 3; a[i, j] = p(L1); a[i, j].v[2] = a[i, j].x; end do; end do; println(a)',
    'mod': 'println(field, fixed, fixed[1, 2].x); @field[1, 2] = spot(L1); @field[2, 1].x = L5; println(field, field[1, 2].x); z = field[2, 1]; println(z); @field = fixed; println(field)',
    'modsec': 'println(field[1, :]); @field[2, :] = spot(L6); println(field)',
    'many': 'do i = 1, 200; a[1, :] = p(L5); b = a; m.g = b; m2 = m; a = m2.g; c = make(); v = a[1, :]; a[1, 1:2] = a[2, 2:3]; e.gs[1, 1] = m; call all(@c); call vec(@a[1, :]); do q in a; m.row[1] = q; end do; end do; println(a, b, c, m, m2, e, v)',
}

OUT_DEFS = """record inner
  T[2] :: w
  int :: m
end record
record box
  T[3] :: v
  T[2, 2] :: g
  T[2] :: d = L4
  T[0] :: z
  inner :: r
  int :: n
end record
record outer
  box :: b
  box[2] :: bs
end record
subroutine rest(inout box :: b)
  @b.n = 0
end subroutine
subroutine one(inout T :: x)
  @x = L6
end subroutine
subroutine vec(inout T[] :: x)
  @x[1] = L6
end subroutine
subroutine outone(out T :: x)
  @x = L6
end subroutine
subroutine outvec(out T[] :: x)
  @x = L6
end subroutine
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
subroutine s(out box :: b, int :: k)
  int :: i
  int :: j
  T[3] :: a
  T :: x
  a = L2
  if k < 90 then
    @b.g = L1
    @b.r.w = L2
    @b.r.m = 4
    @b.n = 1
  end if
BODY
end subroutine
program t
  box :: b
  box[2] :: bs
  outer :: o
  int :: k
  T :: x
  T[3] :: a
  k = 1
MAIN
end program
"""
OUT = {
    'whole': '@b.v = L1',
    'lit': '@b.v = [L1, L2, L3]',
    'loop': 'do i = 1, 3; @b.v[i] = L5; println(b.v[i]); end do; println(b.v)',
    'loop2': 'do i = 1, 2; do j = 1, 2; @b.g[i, j] = L5; end do; end do; @b.v = L1',
    'part': '@b.v[1] = L1',
    'part2': '@b.v[1:2] = L1',
    'twice': '@b.v[1] = L1; @b.v[1] = L2; @b.v[1] = L3',
    'two': '@b.v[1:2] = L1; @b.v[3] = L2; @b.v[2] = L6',
    'sect': '@b.v[3:1:-2] = [L1, L2]; println(b.v[1:3:2]); println(b.v[1:2])',
    'sect2': '@b.v[1:2] = [L1, L2]; println(b.v[1:2]); println(b.v)',
    'readel': 'println(b.v[2])',
    'readel2': '@b.v[2] = L1; println(b.v[2], b.v[1])',
    'read': 'println(b.v)',
    'size': 'println(size(b.v), shape(b.v), ubound(b.v, 1), lbound(b.v)); do i = 1, size(b.v); @b.v[i] = L4; end do; do i = 1, size(b.g, 2); @b.g[:, i] = L6; end do',
    'dflt': 'println(b.d, b.d[1]); @b.d[1] = L1; println(b.d); @b.v = b.d[1]',
    'zero': 'println(b.z, size(b.z)); @b.v = L1',
    'inout': '@b.v[1] = L1; call one(@b.v[1]); println(b.v[1]); call one(@b.v[2])',
    'inoutw': '@b.v = L1; call vec(@b.v); println(b.v); call vec(@b.v[2:3]); println(b.v)',
    'inoutu': '@b.v[1] = L1; call vec(@b.v)',
    'inouts': '@b.v[1:2] = L1; call vec(@b.v[1:2]); call vec(@b.v[2:3])',
    'where': '@b.v = L1; where b.v == L1 then; @b.v = L2; end where; println(b.v)',
    'where2': 'where a == L2 then; @b.v = L2; end where',
    'copyin': 'a = b.v',
    'copyin2': '@b.v[1] = L2; @b.v = b.v[1]; a = b.v; println(a)',
    'self': '@b.v[1] = b.v[2]',
    'self2': '@b.v = b.v',
    'order': '@b.v[idx(1)] = b.v[idx(2)]',
    'order2': 'i = 9; @b.v[i] = b.v[1]',
    'order3': 'i = 9; println(b.v[i])',
    'nested': '@b.r.w[1] = L4; println(b.r.w, b.r.w[1]); @b.v = L1',
    'mat': 'println(b.g, b.g[1, :], b.g[2, 1]); @b.v = L1',
    'each': '@b.v = L3; do x in b.v; println(x); end do',
    'sum': '@b.v[1] = L1; println(b.v == L1)',
    'branch': 'if k > 0 then; @b.v = L1; else; @b.v[1] = L2; end if',
    'incr': 'do i = 1, 3; @b.v[i] = L1; if i > 1 then; @b.v[i] = b.v[i - 1] + b.v[i]; end if; end do',
    'whole2': '@b = box([L1, L2, L3], [L1, L2; L3, L4], [L1, L2], n = 3); println(b.v[2], b.v); @b.v[1] = L6',
}
OUT_ALONE = {
    'u1': '@b.v = L1; @b.g[1, 1] = L1; @b.n = 1; @b.r.w = L1; @b.r.m = 1',
    'u2': '@b.v = L1; @b.g[1, :] = L1; @b.g[2, :] = L2; println(b.g); @b.n = 1; @b.r.w[1] = L1; @b.r.m = 1',
    'u3': '@b.g[:, 1] = L1; println(b.g[:, 1]); println(b.g[1, :])',
    'u4': 'println(b.r.w)',
    'u5': '@b.v = L1; @b.g = L1; @b.n = 1; @b.r = inner([L1, L2], 3); println(b.r.w, b.r)',
    'u6': '@b.g[2, 1] = L1; println(b.g[2, 1], b.g[1, 2])',
}
OUT_PLACES = {
    'el': 'call s(@bs[2], k); println(bs)',
    'elv': 'k = 2; call s(@bs[k], k); println(bs)',
    'fld': 'call s(@o.b, k); println(o)',
    'fld2': 'call s(@o.bs[2], k); println(o)',
    'again': 'call s(@b, 1); call s(@b, 2); println(b)',
    'elbad': 'k = 5; call s(@bs[k], k)',
    'of': 'call outone(@b.v[2]); call outone(@bs[1].v[3]); println(b, bs)',
    'ofw': 'call outvec(@b.v); call outvec(@bs[2].v); println(b, bs)',
    'ofn': 'call outvec(@b.r.w); call outone(@o.b.r.w[1]); println(b, o)',
    'aliasb': 'call s(@bs[k], size(bs))',
}


def lines(text):
    out, depth, quoted, cur = [], 0, False, ""
    for ch in text:
        quoted ^= ch == '"'
        depth += 0 if quoted else (ch in "[(") - (ch in "])")
        if ch == ";" and depth == 0 and not quoted:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return "\n".join("  " + x for x in [*out, cur.strip()])


def filled(source, kind):
    source = re.sub(r"\bL(\d)\b", lambda m: VALUES[kind][int(m[1]) - 1], source)
    return re.sub(r"\bT\b", kind, source)


class Records(unittest.TestCase):
    def agree(self, name, source):
        with self.subTest(name):
            return same_as_interpreter(self, source)

    def test_matrices_of_records(self):
        for kind in ("int", "string"):
            for name, body in MATRIX.items():
                if kind == "int" or name in ("lit", "secself", "vsec", "fldsec", "deep", "inoutsec", "each", "many", "modsec"):
                    self.agree(f"{name} {kind}", filled(MATRIX_DEFS.replace("MAIN", lines(body)), kind))

    def test_out_records_with_arrays(self):
        call = "call s(@b, k); println(b)"
        for kind in VALUES:
            programs = {n: (p, call) for n, p in OUT.items()} | {n: (p, "k = 99; " + call) for n, p in OUT_ALONE.items()} \
                | {n: ("@b.v = L1; @b.v[k] = L5", p) for n, p in OUT_PLACES.items()}
            for name, (body, main) in programs.items():
                if kind == "int" or name in ("whole2", "copyin2", "inoutw", "two", "u5", "u6", "el", "fld"):
                    self.agree(f"{name} {kind}", filled(OUT_DEFS.replace("BODY", lines(body)).replace("MAIN", lines(main)), kind))

    def test_an_element_with_no_value_is_an_error_however_it_is_read(self):
        for read in ("println(b.v[2])", "println(b.v)", "println(b.v + 1)", "println(sum(b.v))", "println(b.v[2:3])", "a = b.v", "call vec(@b.v)"):
            r = self.agree(read, filled(OUT_DEFS.replace("BODY", lines("@b.v[1] = 4; " + read)).replace("MAIN", "  call s(@b, k)"), "int"))
            self.assertIn("field 'b.v' is used before it is assigned", r.stderr)


FIELD_DEFS = """record pt
  int :: x
  int[3] :: v
  string[2] :: s
end record
record holder
  pt? :: b
  pt :: r
end record
function mk() -> pt
  return pt(1, [1, 2, 3], ["a", "b"])
end function
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
subroutine one(inout int :: x)
  @x = 9
end subroutine
subroutine vec(inout int[] :: x)
  @x[1] = 8
end subroutine
program t
  holder :: h
  holder[2] :: hs
  pt? :: q
  pt[2] :: ps
  int[3] :: a = [1, 2, 3]
  int :: i = 9
"""


class Fields(unittest.TestCase):
    def run_(self, body, message=None):
        with self.subTest(body):
            r = same_as_interpreter(self, FIELD_DEFS + lines(body) + "\nend program\n")
            self.assertEqual(r.returncode, 0 if message is None else 1, r.stderr)
            self.assertIn(message or "", r.stderr)
            return r.stdout

    def test_where(self):
        self.run_("ps[2].v = a; where ps[2].v > 1 then; ps[2].v = ps[2].v * 2; elsewhere; ps[2].v = 7; end where; println(ps)")
        self.run_("h.r.v = a; where a == h.r.v then; a = h.r.v[2]; end where; println(a); where h.r.v[1:2] == 1 then; h.r.v[1:2] = h.r.v[2:3]; end where; println(h)")
        self.run_("h.b = mk(); where a == 1 then; h.b.v = 3; end where; println(h); q = mk(); if present(q) then; where q.s == \"a\" then; q.s = \"z\"; end where; println(q); end if")
        self.run_("where a == 1 then; a = ps[i].v; end where", "index 9 out of bounds")
        self.run_("where a == 1 then; h.b.v = 3; end where", "'h.b' is null, so it has no fields")

    def test_optional_records(self):
        self.run_("q = mk(); if present(q) then; q.x = 5; q.v[2] = q.x; q.v[1:1] = 6; q.s = \"t\"; println(q.v, q.v[2:3], size(q.v), q.s, q); ps[1] = q; end if; println(ps)")
        self.run_("h.b = mk(); h.b.x = 4; h.b.v = 4; hs[2] = h; hs[2].b.v[3] = 1; hs[2].b.s[1] = \"k\"; call one(@h.b.x); call vec(@h.b.v); println(h, hs)")
        for store in ("h.b.x = idx(1)", "h.b.v = idx(1)", "h.b.v[idx(1)] = idx(2)", "h.b.v[1:2] = idx(2)", "call one(@h.b.x)"):
            self.run_(store, "'h.b' is null, so it has no fields (check with present())")

    def test_a_field_stored_in_part_of_itself(self):
        out = self.run_("ps[1] = mk(); ps[1].v[3:1:-1] = ps[1].v; ps[1].s[2:1:-1] = ps[1].s; println(ps[1]); ps[1].v = ps[1].v[1]; ps[1].s = ps[1].s[1]; println(ps[1])")
        self.assertEqual(out, "pt(x=1, v=[3, 2, 1], s=[b, a])\npt(x=1, v=[3, 3, 3], s=[b, b])\n")

    def test_size_of_a_field_of_a_call(self):
        self.run_("println(size(mk().v), size(ps[idx(2)].s)); println(size(ps[i].v))", "index 9 out of bounds")


class Stack(unittest.TestCase):
    def test_a_large_field(self):
        r = same_as_interpreter(self, "record big\n  logical[2000, 6000] :: g\nend record\nprogram t\n  big :: a\n  a.g[2000, 6000] = true\n  println(count(a.g))\nend program\n")
        self.assertEqual(r.stdout, "1\n")

    def test_out_of_room(self):
        from test_compile import boreas
        import subprocess, tempfile
        source = ("record big\n  real[9000, 9000] :: g\nend record\nfunction make(real :: x) -> big\n  big :: b\n  b.g = x\n  return b\nend function\n"
                  "program t\n  big :: a\n  a = make(1.5)\n  println(sum(a.g))\nend program\n")
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "x.bor"), "w") as f:
                f.write(source)
            self.assertEqual(boreas("build", os.path.join(d, "x.bor"), "-o", os.path.join(d, "x")).returncode, 0)
            r = subprocess.run([os.path.join(d, "x")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("the program ran out of stack space", r.stderr)


if __name__ == "__main__":
    unittest.main()
