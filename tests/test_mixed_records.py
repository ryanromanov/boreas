"""An array literal holds one type of record; records of several types go together only into an array of an interface they fit."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import same_as_interpreter
from boreas import run_source
from boreas.cli import check_errors
from boreas.lexer import LangError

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
function total(shp[] :: s) -> int
  return size(s)
end function
function pas(pa[] :: s) -> int
  return size(s)
end function
program t
  shp :: i = pa(5)
  pa :: a = pa(6)
  pb :: b = pb(7)
  shp[2] :: s
"""

ALLOWED = {
    'decl': 'shp[2] :: q = [pa(1), pb(1)]\nprintln(q)',
    'assign': 's = [a, b]\nprintln(s)',
    'iface': 's = [i, b]\nprintln(s)',
    'iface2': 's = [b, i]\nprintln(s)',
    'arg': 'println(total([a, b]))',
    'field': 'h :: r = h([b, a])\nprintln(r)\nr.s = [a, b]\nprintln(r)',
    'def': 'h :: r\nprintln(r)',
    'same': 'println([a, pa(2)])',
    'mat': 'shp[2,2] :: m = [a, b; b, a]\nprintln(m)',
    'ifaces': 'println([i, i])',
    'sel': 'int :: k = 1\ns = select case k\n  case 1 -> [a, b]\n  case default -> [b, b]\nend select\nprintln(s)',
    'eachi': 'int :: k\ndo k = 1, 2\n  s = [a, b]\n  println(s[k].area())\nend do',
    'update': 's[1:2] = [b, a]\nprintln(s)',
}

MISTAKES = {
    'println([a, b])':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println(size([a, b]))':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println([a, b; b, a])':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println([a, (b do k = 1, 1)])':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println([a, null, b])':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println(text([a, b]))':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'do x in [a, b]\n  println(1)\nend do':
        'the items of the array literal have different types (pa and pb); only an array of an interface they fit can hold both',
    'println([a, i])':
        'the items of the array literal have different types (pa and shp); only an array of an interface they fit can hold both',
    'println([i, a])':
        'the items of the array literal have different types (shp and pa); only an array of an interface they fit can hold both',
    'println([a, 1])':
        'the items of the array literal have different types (pa and int)',
    'println([1, a])':
        'the items of the array literal have different types (int and pa)',
    'pa[2] :: q = [a, b]':
        'cannot assign pb to pa',
    'println(pas([a, b]))':
        'cannot assign pb to pa',
    'hp :: r = hp([a, b])':
        'cannot assign pb to pa',
    's = [a, pc(1)]':
        "pc cannot be used as shp: it has no function 'area'",
    's = [a, 1]':
        'cannot assign int to shp',
}


class MixedRecordTests(unittest.TestCase):
    def test_an_array_of_an_interface_takes_them(self):
        for name, body in ALLOWED.items():
            with self.subTest(name):
                same_as_interpreter(self, START + body + "\nend program\n")

    def test_anywhere_else_they_are_a_mistake(self):
        line = START.count("\n") + 1
        for body, message in MISTAKES.items():
            with self.subTest(body):
                src, out = START + "println(0)\n" + body + "\nend program\n", []
                with self.assertRaises(LangError) as cm:
                    run_source(src, out.append)
                self.assertEqual((str(cm.exception), out), (f"line {line + 1}: {message}", []))
                self.assertIn((line + 1, message), [(at, text) for at, _, text, _ in check_errors(src)])


if __name__ == "__main__":
    unittest.main()
