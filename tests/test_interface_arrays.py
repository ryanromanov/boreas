"""Functions that give back arrays of an interface, array literals of records with generators and arrays in them, and literals whose
items have different types."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import same_as_interpreter
from boreas.cli import check_errors

START = """interface shp
  function area(self) -> int
end interface
record pa is shp
  int :: x
  function area(self) -> int
    return self.x
  end function
end record
record pb is shp
  int :: y
  function area(self) -> int
    return self.y * 10
  end function
end record
record pc
  int :: z
end record
record h
  shp[2] :: s = [pa(1), pb(2)]
end record
record hp
  pa[2] :: s
end record
record hs
  string :: t
end record
function total(shp[] :: s) -> int
  return size(s)
end function
function pas(pa[] :: s) -> int
  return size(s)
end function
function give() -> shp[]
  return [pa(1), pb(2)]
end function
function two(int :: n) -> (shp[], int)
  return [(pa(k) do k = 1, n)], n
end function
function mix(int :: n) -> shp[]
  pa[2] :: l = pa(3)
  return [l, (pb(k), pa(-k) do k = 1, n), pb(0)]
end function
function vecs() -> shp[]
  pa[2] :: l = pa(3)
  return l
end function
function unset() -> shp[]
  shp[2] :: l
  return l
end function
function mat() -> shp[,]
  return [pa(1), pb(2); pb(3), pa(4)]
end function
function str(int :: n) -> hs[]
  return [hs("a long enough text to be allocated " + text(n)), (hs(text(k)) do k = 1, n)]
end function
function l2() -> pa[]
  return [pa(1), pa(2)]
end function
function gp() -> int
  shp[2] :: loc = [pa(1), pb(2)]
  return size(loc)
end function
program t
  shp :: i = pa(5)
  pa :: a = pa(6)
  pb :: b = pb(7)
  shp[2] :: s
"""

PROGRAMS = {
    'ret': '  println(give())\n  s = give()\n  println(s)\n  println(s[2].area(), size(give()), total(give()))\n',
    'ret2': '  shp[2] :: q = give()\n  println(q)\n  q = give()\n  println(q)\n',
    'two': '  int :: n\n  shp[3] :: q\n  (q, n) = two(3)\n  println(q, n)\n  (_, n) = two(0)\n  println(n)\n',
    'mix': '  println(mix(3))\n  println(mix(0))\n  println(size(mix(20)))\n',
    'vecs': '  println(vecs())\n',
    'unset': '  println(1)\n  println(size(unset()))\n',
    'mat': '  println(mat())\n  shp[2,2] :: m = mat()\n  println(m)\n',
    'shape': '  s = mix(3)\n',
    'str': '  println(str(2))\n  println(size(str(40)))\n',
    'gen': '  s = [a, (b do k = 1, 1)]\n  println(s)\n  s = [(pa(k) do k = 1, 2)]\n  println(s)\n',
    'gen_self': '  s = [a, b]\n  s = [s[2], (s[k] do k = 1, 1)]\n  println(s)\n',
    'gen_arg': '  println(total([a, (b, i do k = 1, 5)]))\n',
    'gen_zero': '  println(total([(b do k = 1, 0)]))\n',
    'nest': '  s = [[a, b]]\n  println(s)\n  println(total([[a, b], b, [i]]))\n',
    'nest_same': '  println([[a, a], a])\n',
    'rec_gen': '  println([(pa(k) do k = 1, 3)])\n  pa[4] :: q = [a, (pa(k) do k = 1, 3)]\n  println(q)\n',
    'rec_arr': '  pa[2] :: q = pa(9)\n  println([q, a])\n  println(size([q, q]))\n',
    'ifgen': '  println([(i do k = 1, 2)])\n',
    'field': '  h :: r = h([a, (b do k = 1, 1)])\n  println(r)\n  r.s = [b, (a do k = 1, 1)]\n  println(r)\n',
    'fielderr': '  h :: r = h([a, (b do k = 1, 2)])\n',
    'rec_field': '  hp :: r = hp([(pa(k) do k = 1, 2)])\n  println(r)\n',
    'unsetgen': '  s = [(s[k] do k = 1, 2)]\n',
    'unsetarr': '  println(total([s, a]))\n',
    'unset1': '  println(total([s[1], a]))\n',
    'loop': '  int :: j\n  do j = 1, 3\n    println(str(j))\n    s = [(pb(j * k) do k = 1, 2)]\n    println(s)\n  end do\n',
    'merge': '  println(size(pack([(pa(k) do k = 1, 4)], [true, false, true, true])))\n',
    'selret': '  int :: k = 2\n  s = select case k\n    case 1 -> [a, b]\n    case default -> give()\n  end select\n  println(s)\n',
    'unsetstore': '  shp[2] :: u\n  s = [(a do k = 1, 0), u]\n  println(s)\n',
    'unsetfield': '  shp[2] :: u\n  h :: r = h([u])\n',
    'arrlit_pass': '  println(total([l2(), a]))\n',
    'single': '  s = [(a do k = 1, 1), (b do k = 1, 3, 4)]\n  println(s)\n',
    'order': '  println(total([(pa(1 / (k - 2)) do k = 1, 3)]))\n',
    'm8': '  println([1, 2.5])\n',
    'm10': '  int? :: z = 1\n  println([z, 2, null])\n',
}

MISTAKES = {
    '  println([1, "a"])\n':
        'the items of the array literal have different types (int and string)',
    '  println([true, 1])\n':
        'the items of the array literal have different types (logical and int)',
    '  println(["a", true])\n':
        'the items of the array literal have different types (string and logical)',
    '  real[2] :: r = [1, "a"]\n':
        'cannot assign string to real',
    '  string[2] :: r = ["a", 1]\n':
        'cannot assign int to string',
    '  println(size([1, "a"]))\n':
        'the items of the array literal have different types (int and string)',
    '  println([1.5, "a"; 2.0, "b"])\n':
        'the items of the array literal have different types (real and string)',
    '  println([(k, "a" do k = 1, 2)])\n':
        'the items of the array literal have different types (int and string)',
    '  println([1, "a", null])\n':
        'the items of the array literal have different types (int and string)',
    '  println({"a": [1, "b"]})\n':
        'the items of the array literal have different types (int and string)',
    '  s = [(k do k = 1, 2)]\n':
        'cannot assign int to shp',
    '  s = [a, (pc(k) do k = 1, 1)]\n':
        "pc cannot be used as shp: it has no function 'area'",
    '  int[2] :: z = [a, a]\n':
        'cannot assign pa to int',
    '  pa[2] :: z = [1, 2]\n':
        'cannot assign int to pa',
    '  int[2] :: z\n  z = [i, i]\n':
        'cannot assign shp to int',
    '  hp :: r = hp([1, 2])\n':
        "field 's' of hp: cannot assign int to pa",
    '  println(total([1, 2]))\n':
        "argument 's': cannot assign int to shp",
}

METHODS = """interface shp
  function area(self) -> int
  function kids(self) -> shp[]
  function mine(self) -> pc[]
end interface
record pa is shp
  int :: x
  function area(self) -> int
    return self.x
  end function
  function kids(self) -> shp[]
    return [pa(self.x), pb(1)]
  end function
  function mine(self) -> pc[]
    return [(pc(k) do k = 1, self.x)]
  end function
end record
record pb is shp
  int :: y
  function area(self) -> int
    return self.y * 10
  end function
  function kids(self) -> shp[]
    return [(pb(k) do k = 1, self.y)]
  end function
  function mine(self) -> pc[]
    return [pc(8)]
  end function
end record
record pc
  int :: z
end record
record h
  shp[2] :: s = [pa(1), pb(2)]
end record
record hp
  pa[2] :: s
end record
record hs
  string :: t
end record
function total(shp[] :: s) -> int
  return size(s)
end function
function pas(pa[] :: s) -> int
  return size(s)
end function
function give() -> shp[]
  return [pa(1), pb(2)]
end function
function two(int :: n) -> (shp[], int)
  return [(pa(k) do k = 1, n)], n
end function
function mix(int :: n) -> shp[]
  pa[2] :: l = pa(3)
  return [l, (pb(k), pa(-k) do k = 1, n), pb(0)]
end function
function vecs() -> shp[]
  pa[2] :: l = pa(3)
  return l
end function
function unset() -> shp[]
  shp[2] :: l
  return l
end function
function mat() -> shp[,]
  return [pa(1), pb(2); pb(3), pa(4)]
end function
function str(int :: n) -> hs[]
  return [hs("a long enough text to be allocated " + text(n)), (hs(text(k)) do k = 1, n)]
end function
function gp() -> int
  shp[2] :: loc = [pa(1), pb(2)]
  return size(loc)
end function
program t
  shp :: i = pa(5)
  pa :: a = pa(6)
  pb :: b = pb(7)
  shp[2] :: s
  println(i.kids(), i.mine())
  i = b
  println(i.kids(), size(i.kids()), i.mine(), b.kids())
end program
"""


class InterfaceArrayTests(unittest.TestCase):
    def test_programs(self):
        for name, body in PROGRAMS.items():
            with self.subTest(name):
                same_as_interpreter(self, START + body + "end program\n")

    def test_functions_of_records_and_interfaces(self):
        same_as_interpreter(self, METHODS)

    def test_mistakes_are_reported_before_running(self):
        for body, message in MISTAKES.items():
            with self.subTest(body):
                self.assertIn(message, [text for _, _, text, _ in check_errors(START + body + "end program\n")])


if __name__ == "__main__":
    unittest.main()
