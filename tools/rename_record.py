"""Renames `record` to `struct` in Boreas source written before the word changed: `python3 tools/rename_record.py FILE...`
rewrites the files in place. Only `record point` and `end record` change, never comments, text or a name.
`rename(text)` does one string and returns (new text, how many words it changed)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.lexer import lex


def rename(text):
    lines = text.split("\n")
    toks = lex(text)
    count = 0
    for i, t in enumerate(toks):
        if t.kind != "ident" or t.text != "record":
            continue
        before = [p.text for p in toks[max(0, i - 2):i] if p.line == t.line]
        opens = before in ([], ["public"], ["private"]) and toks[i + 1].kind == "ident"
        if opens or before == ["end"]:
            row, col = t.line - 1, t.col - 1
            lines[row] = lines[row][:col] + "struct" + lines[row][col + 6:]
            count += 1
    return "\n".join(lines), count


def main(args):
    for path in args:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        try:
            out, count = rename(text)
        except Exception as err:
            print(f"{path}: {err}", file=sys.stderr)
            continue
        if count:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(out)
            print(f"{path}: {count} word(s) renamed")


if __name__ == "__main__":
    main(sys.argv[1:])
