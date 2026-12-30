import re
from dataclasses import dataclass


FILE_LINES = 1_000_000      # the lines of a program's second file are numbered from here on, of its third from twice this (files.py)


class LangError(Exception):
    col = None      # 1-based column, set only by the lexer and parser errors that know it
    length = None   # of what the error is about, from `col` on; set only by the parser errors that know it


@dataclass
class Token:
    kind: str  # int, real, str, ident, op, nl, eof
    text: str
    line: int
    col: int = 0


TOKEN_RE = re.compile(r"""
    (?P<ws>[ \t\r]+)
  | (?P<comment>!.*)
  | (?P<cont>&[ \t]*\n)
  | (?P<nl>\n)
  | (?P<real>\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+|\d+[eE][+-]?\d+)
  | (?P<int>\d+)
  | (?P<str>"[^"\n]*"|'[^'\n]*')
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>::|\*\*|->|\?\?|\+%|-%|\*%|==|/=|<=|>=|[-+*/<>=(),:;\[\].?@{}])
""", re.X)


def lex(src, before=0):
    """The tokens of `src`, its first line numbered `before` + 1."""
    tokens, pos, line, bol = [], 0, before + 1, 0   # bol: offset where the current line starts
    while pos < len(src):
        m = TOKEN_RE.match(src, pos)
        if not m:
            from .hints import lexer_hint
            hint = lexer_hint(src, pos)
            err = LangError(f"line {line}: {hint}" if hint else f"line {line}: unexpected character {src[pos]!r}")
            err.col = pos - bol + 1
            raise err
        kind, text, start = m.lastgroup, m.group(), pos
        pos = m.end()
        if kind in ("ws", "comment"):
            continue
        if kind == "cont":
            line += 1
            bol = pos
            continue
        if kind == "nl":
            if tokens and tokens[-1].kind != "nl":
                tokens.append(Token("nl", "\n", line, start - bol + 1))
            line += 1
            bol = pos
            continue
        if kind == "ident":
            text = text.lower()  # the language is case-insensitive
        tokens.append(Token(kind, text, line, start - bol + 1))
    tokens.append(Token("nl", "\n", line))
    tokens.append(Token("eof", "", line))
    return tokens
