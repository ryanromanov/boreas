"""`record` is now `struct`: the old word gets an error that names the new one, and tools/rename_record.py rewrites a program."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from boreas import run_source
from boreas.lexer import LangError
from boreas.parser import parse
from rename_record import rename

MAIN = "program t\n  println(1)\nend program\n"
OLD = ("record point     ! a record\n  int :: x = 1\nend record\nmodule m\n  public record box\n    int :: n\n  end record point\nend module\n"
       "program t\n  int :: record = 2\n  println(\"end record\", record)\nend program\n")


class RenamedRecord(unittest.TestCase):
    def fails(self, src, line, word):
        with self.assertRaises(LangError) as err:
            parse(src)
        self.assertIn("'record' is now called 'struct': write '" + word + "'", str(err.exception))
        self.assertIn(f"line {line}", str(err.exception))

    def test_the_old_word_names_the_new_one(self):
        self.fails("record point\n  int :: x\nend record\n" + MAIN, 1, "struct point")
        self.fails("struct point\n  int :: x\nend record\n" + MAIN, 3, "end struct")
        self.fails("module m\n  record point\n    int :: x\n  end record\nend module\n" + MAIN, 2, "struct point")
        self.fails("module m\n  public record point\n    int :: x\n  end record\nend module\n" + MAIN, 2, "struct point")
        self.fails("program t\n  record point\n  end record\nend program\n", 2, "struct point")

    def test_record_is_an_ordinary_name(self):
        out = []
        run_source("struct entry\n  int :: record = 3\nend struct\nprogram t\n  int :: record\n  entry :: l\n  record = 4\n"
                   "  println(record + l.record)\nend program\n", out.append)
        self.assertEqual("".join(out).strip(), "7")

    def test_the_tool_rewrites_a_program(self):
        text, count = rename(OLD)
        self.assertEqual(count, 4)
        self.assertEqual(text.split("\n")[0], "struct point     ! a record")
        self.assertIn("  public struct box\n", text)
        self.assertIn("  end struct point\n", text)
        self.assertIn('  println("end record", record)\n', text)
        parse(text)
        self.assertEqual(rename(text), (text, 0))


if __name__ == "__main__":
    unittest.main()
