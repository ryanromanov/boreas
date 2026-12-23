"""Optional module variables (`public int? :: limit`), and an `in` parameter given a module variable that the subroutine changes.
Each program is run compiled and by the interpreter, and the two must agree."""
import os, re, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, rejected_alike, same_as_interpreter

VALUES = {"int": ("5", "7", "9"), "int8": ("5", "7", "9"), "real32": ("1.5", "2.5", "3.5"), "complex": ("cmplx(1.0, 2.0)", "cmplx(3.0, 4.0)", "cmplx(5.0, 6.0)"),
          "logical": ("true", "false", "true"), "string": ('"ab"', '"cd"', '"a longer text that is stored elsewhere"'),
          "pt": ('pt(1, "x")', 'pt(2, "yy")', 'pt(3, "z")')}
# T is the kind of the variables and V1 to V3 are values of it; `; ` ends a line.
OPTIONAL = """module store
  public record pt
    int :: a
    string :: s
  end record
  public record bag
    T? :: f
  end record
  public T? :: g
  public T? :: h = V1
  public const T? :: c = V2
  public const T? :: cn = null
  T? :: hidden
  public subroutine put(T? :: x)
    @hidden = x
  end subroutine
  public function got() -> T?
    return hidden
  end function
  public subroutine setg(T? :: x)
    @g = x
  end subroutine
  public function gor(T :: x) -> T
    return g ?? x
  end function
end module
subroutine show(T? :: x)
  use store: g, setg, pt
  if present(x) then
    print("has", x)
  else
    print("none")
  end if
end subroutine
subroutine plain(T :: x)
  use store: g, setg, pt
  print("plain", x)
end subroutine
subroutine both(T? :: x)
  use store: g, setg, pt
  call setg(V3)
  print(x)
  print(g)
end subroutine
program t
  use store: g, h, c, cn, put, got, setg, gor, bag, pt
  T? :: l
  T :: v = V1
  T[2] :: arr
  bag :: b
  int :: i = 2
  arr = V1
"""
CHANGED = """module store
  public record pt
    int :: a
    string :: s
    string? :: o
  end record
  public string :: st = "a long text that is stored on the heap"
  public string? :: so = "another long text that is stored on the heap"
  public pt :: p = pt(1, "a third long text that is on the heap", "opt opt opt opt opt opt opt opt")
  public pt? :: po = pt(2, "a fourth long text that is on the heap", null)
  public int[3] :: ia = [1, 2, 3]
  public allocatable int[] :: al
  public string[2] :: sa = ["one one one one one one one one", "two"]
  public pt[2] :: pa
  public map[string, int] :: m = {"a": 1}
  public map[string, string] :: ms = {"a": "a text in a map that is long enough"}
  public map[string, int[]] :: ma = {"a": [1, 2]}
  public set[int] :: se = {1, 2}
  public int? :: io = 4
  public complex[2] :: ca = [cmplx(1.0, 2.0), cmplx(3.0, 4.0)]
  public int[2, 2] :: im = [1, 2; 3, 4]
  public subroutine wipe()
CHANGE
  end subroutine
  public subroutine ps(string :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pso(string? :: x)
    call wipe()
    print(x)
    print(x ?? "none")
  end subroutine
  public subroutine pp(pt :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine ppo(pt? :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pia(int[] :: x)
    call wipe()
    print(x, sum(x))
  end subroutine
  public subroutine pim(int[,] :: x)
    call wipe()
    print(x, shape(x))
  end subroutine
  public subroutine psa(string[] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine ppa(pt[] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pm(map[string, int] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pms(map[string, string] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pma(map[string, int[]] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pse(set[int] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pio(int? :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine pca(complex[] :: x)
    call wipe()
    print(x)
  end subroutine
  public subroutine deep2(string? :: x, pt :: y)
    call pso(x)
    print(x, y)
  end subroutine
end module
record r
  string? :: o = "a record text that is long enough to be on the heap"
  string :: s = "s"
  subroutine go(self, string? :: x)
    use store: wipe
    call wipe()
    print(self.s, x)
  end subroutine
end record
subroutine chr(inout r :: x, string :: y)
  @x = r(null, "new")
  print(y)
end subroutine
subroutine chrs(inout r :: x, string? :: y, string[] :: z)
  @x = r(null, "new")
  print(y, z)
end subroutine
program t
  use store: pt, st, so, p, po, ia, al, sa, pa, m, ms, ma, se, io, ca, im, wipe, ps, pso, pp, ppo, pia, pim, psa, ppa, pm, pms, pma, pse, pio, pca, deep2
  r :: x
  int :: i = 1
  @pa[1] = pt(4, "an element text long enough for the heap", "its optional text, also long enough")
"""
WHOLE = """    @st = "x"
    @so = null
    @p = pt(9, "z", null)
    @po = null
    @ia = 0
    @al = [9]
    @sa = "q"
    @pa = pt(8, "y", "yy")
    @m = {"b": 2}
    @ms = {"b": "2"}
    @ma = {"b": [5]}
    @se = {7}
    @io = null
    @ca = cmplx(0.0, 0.0)
    @im = 0
"""
IN_PLACE = """    @st[1:1] = "X"
    @so = "Q"
    @p.a = 9
    @p.s = "changed"
    @p.o = null
    @po = pt(5, "e", "f")
    @ia[1] = 0
    @ia[2:3] = 7
    if allocated(al) then
      @al[1] = 77
    end if
    @sa[1] = "q"
    @pa[1].a = 8
    @pa[1].s = "y"
    @m["a"] = 2
    @ms["a"] = "2"
    @ma["a"][1] = 5
    @ma["z"] = [1]
    call add(@se, 7)
    @io = 8
    @ca[1] = cmplx(0.0, 0.0)
    @im[1, 2] = 0
"""


def lines(rows):
    return "\n".join("  " + x for x in rows.replace("\n", "|").replace("|", "; ").split("; ") if x.strip())


class OptionalModuleVariables(unittest.TestCase):
    def run_all(self, rows):
        for kind, values in VALUES.items():
            with self.subTest(kind):
                text = OPTIONAL + lines(rows) + "\nend program\n"
                for n, v in enumerate(values, 1):
                    text = text.replace(f"V{n}", v)
                text = re.sub(r"\bT(?=\??(\[2\])?( ::|\n))", kind, text)
                done = same_as_interpreter(self, text)
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_start_values_and_assignments(self):
        self.run_all("""print(g, h, c, cn)|@g = V1|print(g)|@h = null|print(h)|@h = V2|@g = h|@h = V3|print(g, h)|l = h|print(l)|@g = null|@g = l|print(g)
                     @g = v|@h = h|print(g, h)|b.f = h|@g = b.f|b.f = null|print(g, b)|@g = arr[i]|print(g)|@h = null|@g = h|print(g)""".replace("                     ", ""))

    def test_reading(self):
        self.run_all("""print(present(g), present(h), present(c), g == null, h /= null)|print(g ?? V3, h ?? V3, cn ?? c ?? V1)|v = need(h)|print(v, need(c))
if present(h) then|print(h)|end if|l = h|if present(l) then|v = l|print(v)|end if|arr = need(h)|arr[2] = g ?? V2|print(arr)""")

    def test_procedures(self):
        self.run_all("""call show(g)|call show(h)|call show(c)|call plain(need(h))|call plain(h ?? V2)|call put(h)|print(got())|call put(null)|print(got())|call setg(V2)
print(g, gor(V3))|call setg(h)|call setg(g)|print(g)|call both(h)|call both(g)|@g = got() ?? V3|print(g)|do i = 1, 3|@g = V3|@h = null|@g = h|end do|print(g, h)""")

    def test_stops(self):
        for row, message in (("print(need(g))", "need(): there is no value (null)"), ("@h = 1 / (i - 2)", "integer division by zero")):
            with self.subTest(row):
                text = re.sub(r"\bT(?=\??(\[2\])?( ::|\n))", "int", OPTIONAL + lines(row) + "\nend program\n").replace("V1", "5").replace("V2", "7").replace("V3", "9")
                done = same_as_interpreter(self, text)
                self.assertEqual(done.returncode, 1)
                self.assertIn(message, done.stderr)

    def test_an_optional_file(self):
        done = same_as_interpreter(self, """module store
  public file? :: log
  public subroutine openit(string :: name)
    @log = try_open(name, "read")
  end subroutine
end module
program t
  use store: log, openit
  print(present(log))
  call openit("/no/such/file")
  print(present(log))
end program
""")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_optional_variable_as_inout_is_reported_before_running(self):
        for decl, use in (("  int? :: n = 3\n", "  call s(@n)\n"), ("  int? :: n = 3\n", "  if present(n) then\n    call s(@n)\n  end if\n")):
            with self.subTest(use), tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "p.bor")
                with open(path, "w") as f:
                    f.write("subroutine s(inout int :: x)\n  @x = 4\nend subroutine\nprogram t\n" + decl + "  print(1)\n" + use + "end program\n")
                done = boreas("emit-c", path)
                self.assertTrue(rejected_alike(self, path, done), done.stderr)
                self.assertIn("argument 'x' is int but 'n' is int?", done.stderr)


class AnInParameterKeepsItsValue(unittest.TestCase):
    def test_a_module_variable_changed_by_the_procedure(self):
        """Whole assignments and changes in place, of every type a module variable can have, also through an expression that hands on
        what the variable holds."""
        for change in (WHOLE, IN_PLACE):
            for call in CALLS:
                with self.subTest(call, whole=change is WHOLE):
                    same_as_interpreter(self, CHANGED.replace("CHANGE\n", change) + lines(call) + "\nend program\n")

    def test_the_value_printed_is_the_old_one(self):
        for call, shown in (("call pia(ia)", "[1, 2, 3] 6"), ("call pm(m)", "{a: 1}"), ("call pio(io)", "4"), ("call pse(se)", "{1, 2}")):
            for change in (WHOLE, IN_PLACE):
                with self.subTest(call):
                    self.assertIn(shown, same_as_interpreter(self, CHANGED.replace("CHANGE\n", change) + lines(call) + "\nend program\n").stdout)


CALLS = [
    'call ps(st)', 'call ps(so ?? "k")', 'call ps(need(so))', 'call ps(p.s)',
    'call ps(need(p.o))', 'call ps(p.o ?? "k")', 'call ps(need(po).s)', 'call ps(sa[1])',
    'call ps(sa[i])', 'call ps(pa[1].s)', 'call ps(ms["a"])', 'call ps(get(ms, "a") ?? "k")',
    'call ps(st + "!")', 'call ps(st[1:5])', 'call ps(trim(st))', 'call ps(merge(st, sa[1], true))',
    'call ps("lit")', 'call pso(st)', 'call pso(so)', 'call pso(p.s)',
    'call pso(p.o)', 'call pso(pa[1].o)', 'call pso(sa[2])', 'call pso(get(ms, "a"))',
    'call pso(ms["a"])', 'call pso(null)', 'call pso()', 'call pso(so ?? st)',
    'call pp(p)', 'call pp(need(po))', 'call pp(pa[1])', 'call pp(pa[i])',
    'call pp(po ?? p)', 'call ppo(p)', 'call ppo(po)', 'call ppo(pa[1])',
    'call ppo(null)', 'call pp(pt(1, st, so))', 'call pia(ia)', 'call pia(ia[1:2])',
    'call pia(ia[3:1:-1])', 'call pia(im[1, :])', 'call pia(im[:, 2])', 'call pia(ma["a"])',
    'call pia(get(ma, "a") ?? ia)', 'call pia(get(ma, "z") ?? ia)', 'call pia(ia + 1)', 'call pia([ia, 4])',
    '@al = [5, 6]; call pia(al)', 'call pia(al)', '@al = ia[2:1]; call pia(al)', 'call pim(im)',
    'call pim(im[1:2, 1:1])', 'call pim(transpose(im))', 'call pia(flatten(im))', 'call psa(sa)',
    'call psa(sa[1:1])', 'call psa([st, "b"])', 'call ppa(pa)', 'call ppa(pa[1:1])',
    'call ppa([p, pa[1]])', 'call pm(m)', 'call pms(ms)', 'call pma(ma)',
    'call pse(se)', 'call pio(io)', 'call pio(ia[1])', 'call pio(m["a"])',
    'call pca(ca)', 'call pca(ca[2:2])', 'call psa(keys(m))', 'call pm({"q": 3})',
    'call deep2(so, p)', 'call deep2(p.o, need(po))', 'call x.go(so)', 'call x.go(x.o)',
    'call x.go(st)', 'call chr(@x, need(x.o))', 'call chr(@x, x.o ?? "k")', 'call chrs(@x, "k", [x.s, need(x.o)])',
    'call chr(@x, x.s + "")', 'call wipe(); print(st, so, p, po, ia, al); print(sa, pa, m, ms, ma, se, io, ca, im)', 'print(so, po, io)',
]

if __name__ == "__main__":
    unittest.main()
