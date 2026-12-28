"""A variable belongs to the block that declares it: it is there from its declaration to the end of that block, and new each time
the block runs. No block may declare a name an outer one already has, and nothing outside may use it: both are reported before
the program runs. Also: a struct and a field of another struct of the same array, changed by one call."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from boreas.cli import source_to_c
from boreas.parser import LangError

DEFS = """struct pt
  real :: x = 1.0
  real :: y = 2.0
end struct

struct seg
  pt :: a
  pt :: b
  pt[2] :: v
  string :: s = "s"
end struct

struct item
  string :: name = "none"
  int[2] :: v = 0
  map[string, int] :: m
end struct

subroutine bump(inout pt :: p, inout real :: r)
  @p.x = p.x + 10.0
  @r = r + 1.0
end subroutine

subroutine add_to(inout pt :: p, real :: r)
  @p.x = p.x + r
end subroutine

subroutine swap(inout pt :: p, pt :: q)
  @p.x = q.y
end subroutine

"""

RUNS = {     # name -> (body, what it prints)
    "a loop": ("do i = 1, 3\n  real :: x = i * 2.0\n  println(x)\nend do", "2.0\n4.0\n6.0\n"),
    "no value given: starts again": ("do i = 1, 2\n  int :: n\n  string :: s\n  println(n, len(s))\n  n = 5\n  s = \"abc\"\nend do", "0 0\n0 0\n"),
    "do while": ("i = 0\ndo while (i < 2)\n  int :: k = i\n  i = k + 1\n  println(k)\nend do", "0\n1\n"),
    "over an array": ("do i in [4, 5]\n  int :: k = i * i\n  println(k)\nend do", "16\n25\n"),
    "two loops": ("do i = 1, 2\n  int :: k = i\n  println(k)\nend do\ndo i = 1, 2\n  int :: k = -i\n  println(k)\nend do", "1\n2\n-1\n-2\n"),
    "a block, then after it": ("if i == 0 then\n  int :: k = 1\n  println(k)\nend if\nint :: k = 2\nprintln(k)", "1\n2\n"),
    "both branches": ("do i = 1, 2\n  if i == 1 then\n    int :: k = 10\n    println(k)\n  else\n    int :: k = 20\n    println(k)\n  end if\nend do", "10\n20\n"),
    "a loop in a loop": ("int :: j\ndo i = 1, 2\n  int :: total = 0\n  do j = 1, 3\n    int :: part = i * j\n    total = total + part\n  end do\n  println(total)\nend do", "6\n12\n"),
    "cycle and exit": ("do i = 1, 4\n  int :: k = i\n  if k == 1 then\n    cycle\n  end if\n  int :: late = k * 2\n  println(late)\n  if late == 6 then\n    exit\n  end if\nend do", "4\n6\n"),
    "arrays": ("do i = 1, 3\n  int[i] :: a\n  a[i] = i\n  int[i] :: b = i\n  println(a, b)\nend do", "[1] [1]\n[0, 2] [2, 2]\n[0, 0, 3] [3, 3, 3]\n"),
    "arrays of another size in another loop": ("do i = 1, 2\n  int[2] :: a = i\n  println(a)\nend do\ndo i = 1, 2\n  int[3] :: a = i\n  println(a)\nend do",
                                               "[1, 1]\n[2, 2]\n[1, 1, 1]\n[2, 2, 2]\n"),
    "growing arrays": ("do i = 1, 2\n  allocatable string[] :: a\n  println(allocated(a))\n  a = [text(i), \"longer than that\"]\n  println(a)\nend do",
                       "false\n[1, longer than that]\nfalse\n[2, longer than that]\n"),
    "maps and sets": ("do i = 1, 2\n  map[string, int] :: m\n  set[int] :: s = {i}\n  m[text(i)] = i\n  call add(@s, 9)\n  println(m, s)\nend do",
                      "{1: 1} {1, 9}\n{2: 2} {2, 9}\n"),
    "structs": ("do i = 1, 2\n  item :: it\n  println(it.name, it.v, size(it.m))\n  it.name = \"changed\"\n  it.v[1] = 3\n  it.m[\"k\"] = 1\nend do", "none [0, 0] 0\nnone [0, 0] 0\n"),
    "optional values": ("do i = 1, 2\n  int? :: o\n  println(present(o))\n  o = i\nend do", "false\nfalse\n"),
    "constants": ("do i = 1, 2\n  const int :: k = i * 3\n  println(k)\nend do", "3\n6\n"),
    "a generator's own variable": ("do i = 1, 2\n  int :: k = i\n  println(k)\nend do\nint :: n\nprintln([(n * 2 do n = 1, 2)])", "1\n2\n[2, 4]\n"),
    "two elements": ("pt[3] :: a\ncall bump(@a[2], @a[1].x)\nprintln(a[1].x, a[2].x)", "2.0 11.0\n"),
    "two fields": ("seg :: s\ncall bump(@s.a, @s.b.x)\nprintln(s.a.x, s.b.x)", "11.0 2.0\n"),
    "a field in an array field": ("seg[2] :: s\ncall bump(@s[1].v[2], @s[1].v[1].y)\nprintln(s[1].v[2].x, s[1].v[1].y)", "11.0 3.0\n"),
    "read from another element": ("pt[3] :: a\na[3].y = 7.0\ni = 3\ncall add_to(@a[2], a[i].y)\nprintln(a[2].x)\ncall swap(@a[1], a[i])\nprintln(a[1].x)", "8.0\n7.0\n"),
    "the same element, a field changed": ("pt[3] :: a\ni = 2\ncall bump(@a[2], @a[i].x)", "!line %d: 'a' is passed as inout and also as another argument to bump; arguments must not alias"),
    "the same, the field first": ("seg[2] :: s\ni = 1\ncall bump(@s[1].v[2], @s[i].v[2].y)", "!line %d: 's.v' is passed as inout and also as another argument to bump; arguments must not alias"),
    "the same, a field read": ("pt[3] :: a\ni = 2\ncall add_to(@a[2], a[i].x)", "!line %d: 'a' is passed as inout and also as another argument to add_to; arguments must not alias"),
    "the same, the struct read": ("pt[3] :: a\ni = 2\ncall swap(@a[2], a[i])", "!line %d: 'a' is passed as inout and also as another argument to swap; arguments must not alias"),
}

MISTAKES = {     # name -> (body, line in the body, message)
    "hides an outer one": ("real :: x = 1.0\ndo i = 1, 3\n  real :: x = 2.0\nend do", 3, "'x' already declared on line {1}"),
    "in an if": ("real :: x = 1.0\nif x > 0.0 then\n  real :: x = 2.0\nend if", 3, "'x' already declared on line {1}"),
    "twice in one block": ("int :: n\nint :: n", 2, "'n' already declared on line {1}"),
    "hides a loop's": ("int :: j\ndo i = 1, 2\n  int :: k = 1\n  do j = 1, 2\n    int :: k = 2\n  end do\nend do", 5, "'k' already declared on line {3}"),
    "after the loop": ("do i = 1, 2\n  int :: k = i\nend do\nprintln(k)", 4, "'k' is only inside the block that declares it on line {2}; to use it here, declare it outside the block"),
    "in the other branch": ("if i == 0 then\n  int :: k = i\nelse\n  k = 2\nend if", 4, "'k' is only inside the block that declares it on line {2}; to use it here, declare it outside the block"),
    "too early": ("k = 2\nint :: k", 1, "'k' is used before its declaration on line {2}"),
    "too early, in a loop": ("do i = 1, 2\n  println(k)\n  int :: k = 1\nend do", 2, "'k' is used before its declaration on line {3}"),
    "in itself": ("int :: k = k + 1", 1, "'k' is used in its own declaration"),
    "a loop variable": ("do k = 1, 2\nend do\nint :: k", 1, "'k' is used before its declaration on line {3}"),
}


def program(body, inside=False):
    """The body in a program, or in a subroutine that is called twice (its memory must all be freed)."""
    text = "  int :: i = 0\n" + "".join(f"  {line}\n" for line in body.split("\n"))
    if inside:
        return DEFS + "subroutine work()\n" + text + "end subroutine\n\nprogram t\n  call work()\n  call work()\nend program\n"
    return DEFS + "program t\n" + text + "end program\n"


FIRST = program("@@").split("\n").index("  @@") + 1        # the line of the body's first line


class Blocks(unittest.TestCase):
    def check(self, flags, inside):
        with tempfile.TemporaryDirectory() as tmp:
            started = []
            for n, (name, (body, want)) in enumerate(RUNS.items()):
                text, refused = source_to_c(program(body, inside), "p.bor", False)
                self.assertFalse(refused, name)
                c, exe = os.path.join(tmp, f"p{n}.c"), os.path.join(tmp, f"p{n}")
                with open(c, "w") as f:
                    f.write(text)
                started.append((name, body, want, exe, subprocess.Popen(["cc", "-w", *flags, "-o", exe, c, "-lm"], stderr=subprocess.PIPE, text=True)))
                if len(started) % 6 == 0:
                    started[-6][4].wait()
            for name, body, want, exe, cc in started:
                with self.subTest(name):
                    errors = cc.communicate()[1]
                    self.assertEqual(cc.returncode, 0, errors[-1500:])
                    r = subprocess.run([exe], capture_output=True, text=True, timeout=120, env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"})
                    if want.startswith("!"):
                        last = FIRST + body.count("\n")
                        self.assertEqual((r.returncode, r.stderr), (1, "error: " + want[1:] % last + "\n"))
                    else:
                        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, want * (2 if inside else 1), ""))

    def test_what_they_print(self):
        self.check(["-O1"], False)

    def test_in_a_subroutine_with_the_memory_checker(self):
        self.check(["-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"], True)

    def test_mistakes_are_reported_before_running(self):
        for name, (body, line, message) in MISTAKES.items():
            with self.subTest(name):
                for at in range(1, 8):
                    message = message.replace("{%d}" % at, str(FIRST + at - 1))
                with self.assertRaises(LangError) as caught:
                    source_to_c(program(body), "p.bor", False)
                self.assertEqual(str(caught.exception), f"line {FIRST + line - 1}: {message}")


if __name__ == "__main__":
    unittest.main()
