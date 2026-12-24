"""Two modules may each have a record or an interface of one name, or one a record and the other a function (boreas/samename.py)."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import same_or_rejected
from boreas import run_source
from boreas.cli import check_errors, source_to_c
from boreas.lexer import LangError

MODULES = """module a
  public interface shp
    function area(self) -> real
  end interface
  public record point is shp
    real :: x = 1.5
    string :: n = "from a"
    function area(self) -> real
      return self.x
    end function
  end record
  public point :: origin = point(9.0, "o")
  public function make() -> point
    return point(1.0, "made")
  end function
  public function many() -> point[]
    return [point(1.0, "m1"), point(2.0, "m2")]
  end function
  public function show(point :: p) -> string
    return text(p)
  end function
  public function shps() -> shp
    return point(4.0, "s")
  end function
end module
module b
  use a: make, show
  public interface shp
    function side(self) -> int
  end interface
  public record point is shp
    int :: k = 7
    int[2] :: v = 3
    function side(self) -> int
      return self.k
    end function
  end record
  public record holds
    point :: p = point(k = 5, v = [1, 2])
    point? :: q
  end record
  public point :: start = point(8, [8, 8])
  public function bmake(int :: k) -> point
    return point(k, [k, k])
  end function
  public function both() -> (point, string)
    return bmake(3), show(make())
  end function
  public subroutine grow(inout point :: p)
    @p.k = p.k + 1
  end subroutine
  public function kind(shp :: s) -> string
    select type s as c
    case point
      return "b point " + text(c.k)
    case default
      return "other"
    end select
  end function
  public function apply(function(point) -> int :: f, point :: p) -> int
    return f(p)
  end function
end module
"""

FUNCTION = """module a
  record point
    int :: x
  end record
  public function f() -> int
    point :: p = point(3)
    return p.x
  end function
end module
module b
  public function point(int :: k) -> int
    return k * 2
  end function
end module
"""

PROGRAMS = {
    'base': MODULES + """program t
  use a: make, show, many
  use b: bmake
  println(make())
  println(show(make()))
  println(bmake(3))
  println(many())
end program
""",
    'impb': MODULES + """program t
  use b: point, grow, kind
  use a: make, show
  point :: p = point(4, [1, 2])
  call grow(@p)
  println(p, p.side())
  println(show(make()))
  println(kind(p))
end program
""",
    'impa': MODULES + """program t
  use b: bmake, kind
  use a: point, many
  point :: p = point(4.0, "z")
  println(p, p.area())
  println(kind(bmake(6)))
  point[2] :: q
  q = many()
  println(q)
  println(size(many()))
end program
""",
    'hold': MODULES + """program t
  use b: holds, bmake
  holds :: h
  println(h)
  h.q = bmake(2)
  println(h, h.p == null)
end program
""",
    'start': MODULES + """program t
  use b: start
  use a: origin
  println(start, origin)
end program
""",
    'own': MODULES + """record point
  string :: only
end record
program t
  use a: make
  use b: bmake
  point :: p = point("own")
  println(p)
  println(make(), bmake(1))
end program
""",
    'shps': MODULES + """program t
  use a: shp, shps, point
  shp :: s = shps()
  println(s.area())
  if s is point as p then
    println(p)
  end if
  println(s)
end program
""",
    'many': MODULES + """program t
  use b: both
  string :: s
  (_, s) = both()
  println(s)
end program
""",
    'cb': MODULES + """function side(point :: p) -> int
  use b: point
  return p.k
end function
program t
  use b: point, apply
  println(apply(side, point(12, [0, 0])))
end program
""",
    'cb2': MODULES + """function side(bp :: p) -> int
  return 1
end function
record bp
  int :: k
end record
program t
  use b: apply, bmake
  println(apply(side, bmake(12)))
end program
""",
    'err': MODULES + """program t
  use b: point
  point :: p = point(1, [1, 2])
  int :: i = 3
  println(p.v[i])
end program
""",
    'err2': MODULES + """program t
  use b: shp
  shp :: s
  println(s.side())
end program
""",
    'fnname': FUNCTION + """program t
  use a: f
  use b: point
  println(f(), point(4))
end program
""",
    'varname': FUNCTION + """program t
  use a: f
  int[3] :: point = 2
  println(f(), point[2], point)
end program
""",
    'varname2': FUNCTION + """program t
  use a: f
  int :: point = 2
  println(f(), point + 1)
end program
""",
    'own2': FUNCTION + """function point(int :: k) -> int
  return k
end function
program t
  use a: f
  println(f(), point(4))
end program
""",
    'mix': FUNCTION + """module c
  public interface point
    function g(self) -> int
  end interface
  record r is point
    int :: k = 1
    function g(self) -> int
      return self.k
    end function
  end record
  public function q() -> point
    return r()
  end function
end module
program t
  use a: f
  use c: point, q
  point :: p = q()
  println(p.g())
  println(f())
end program
""",
}

MISTAKES = {
    MODULES + """program t
  use a: show
  use b: bmake
  println(show(bmake(1)))
end program
""":
        "line 67: argument 'p': cannot assign point to point (two types share that name)",
    MODULES + """program t
  use a: point
  use b: bmake
  point :: p = bmake(1)
  println(p)
end program
""":
        'line 67: cannot assign point to point (two types share that name)',
    MODULES + """program t
  use a: point, make
  use b: bmake
  point :: p = make()
  println(p)
  p = bmake(1)
end program
""":
        'line 69: cannot assign point to point (two types share that name)',
    MODULES + """program t
  use a: shp
  use b: bmake
  shp :: p = bmake(1)
  println(p.area())
end program
""":
        "line 67: point cannot be used as shp: it has no function 'area'",
}


class SameNameTests(unittest.TestCase):
    def test_programs(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name):
                same_or_rejected(self, src)

    def test_types_of_one_name_are_not_mixed_up(self):
        for src, message in MISTAKES.items():
            with self.subTest(message):
                with self.assertRaises(LangError) as cm:
                    run_source(src)
                self.assertEqual(str(cm.exception), message)
                self.assertEqual([f"line {line}: {text}" for line, _, text, _ in check_errors(src)], [message])

    def test_a_text_that_looks_like_a_new_name_is_kept(self):
        src = MODULES + 'program t\n  use b: bmake\n  println("point_2x shp_3x", bmake(1))\nend program\n'
        out = []
        run_source(src, out.append)
        self.assertEqual(out, ["point_2x shp_3x point(k=1, v=[1, 1])"])

    def test_nothing_is_renamed_without_need(self):
        text, _ = source_to_c("record point\n  int :: x\nend record\nprogram t\n  println(point(1))\nend program\n", "t.bor", False)
        self.assertIn("r_point", text)
        self.assertNotIn("r_point_", text)

    def test_arrays_of_different_records(self):
        defs = "record pa\n  int :: x\nend record\nrecord pb\n  int :: y\nend record\n"
        with self.assertRaisesRegex(LangError, "^line 10: cannot assign pb to pa$"):
            run_source(defs + "program t\n  pa[2] :: p\n  pb[2] :: q = pb(1)\n  p = q\nend program\n")


if __name__ == "__main__":
    unittest.main()
