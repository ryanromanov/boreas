"""A program in several files. `use geometry: area` means the module `geometry` of the program's own file, or else the file
geometry.bor in the folder of the program's file; that file holds this one module and nothing else. The last place is the folder
`modules` here, with the modules that come with Boreas (weather.bor, plot.bor); a program that has the name of one of these
(weather.bor beside the program, but with a program in it) does not hide it.

Everything after the parser sees one Unit with all the modules in it. The lines of the first other file are numbered from
FILE_LINES + 1, those of the second from 2 * FILE_LINES + 1, and so on, so a line number also says which file it is in; `shown`
and `place` turn it back into what the user knows. The C program does the same when it stops (rt_fail)."""
import os
import re

from . import parser as P
from .lexer import FILE_LINES, LangError
from .tree import walk

USE_RE = re.compile(r"\buse\b(?:[ \t\r]|&[ \t]*\n)+([A-Za-z_]\w*)", re.I)
PROGRAM_RE = re.compile(r"^[ \t]*program\b", re.I | re.M)
LINE_RE = re.compile(r"\bline (\d+)")
SHIPPED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules")


class Files:
    """The program `src` from the file `path` (None: a text without a folder, which finds no other files). `read(path)` gives the
    text of another file (the language server has texts that are not saved yet)."""
    def __init__(self, src, path, read=None):
        self.src, self.path = src, path
        self.folder = os.path.dirname(os.path.abspath(path)) if path else None
        self.read = read or read_text
        self.texts = {}                    # module name -> the text of its file, None (no such file), or a LangError
        self.names = []                    # the other files of the program, in the order of their line numbers
        self.via = []                      # for each of them: the line of the program's file whose `use` leads to it
        self.listed = None

    def text(self, name):
        if name not in self.texts:
            self.texts[name] = self.find(name)
        return self.texts[name]

    def find(self, name):
        """The file beside the program, or else the one that comes with Boreas (also for a program that is called weather.bor
        itself: a program is never the module it uses)."""
        ours = name + ".bor" in shipped()
        text = None if ours and self.path and os.path.basename(self.path) == name + ".bor" else self.beside(name)
        if ours and (text is None or isinstance(text, str) and only_a_program(text, name)):
            text = shipped_text(name)
        return text

    def is_shipped(self, name):
        """Is the module `name`, for the program, the one that comes with Boreas?"""
        return name + ".bor" in shipped() and self.text(name) == shipped_text(name)

    def where(self, name):
        """The path of the file `name`.bor that the program uses, if there is one."""
        return shipped_path(name) if self.is_shipped(name) else os.path.join(self.folder, name + ".bor")

    def beside(self, name):
        if self.folder is None:
            return None
        wanted = os.path.join(self.folder, name + ".bor")
        if self.listed is None:
            try:
                self.listed = set(os.listdir(self.folder))
            except OSError:
                self.listed = set()
        if name + ".bor" not in self.listed:                  # (some systems would open Geometry.bor as geometry.bor, others not)
            return None
        try:
            return self.read(wanted)
        except UnicodeDecodeError:
            return LangError(f"cannot read {name}.bor: it is not a text file in UTF-8")
        except OSError as err:
            return LangError(f"cannot read {name}.bor: {err.strerror}")

    def everything(self):
        """(file, text) of every file the program may use, found without parsing any (a few too many do no harm): what a built
        program depends on."""
        found, work, seen = [], [self.src], set()
        while work:
            for name in USE_RE.findall(work.pop()):
                name = name.lower()
                if name not in seen:
                    seen.add(name)
                    text = self.text(name)
                    if isinstance(text, str):
                        found.append((name + ".bor", text))
                        work.append(text)
                        if name + ".bor" in shipped() and not self.is_shipped(name):       # what another one that comes with Boreas uses
                            found.append((name + ".bor", shipped_text(name)))
                            work.append(shipped_text(name))
        return sorted(found)

    def load(self, need_program=True):
        """The Unit of the whole program."""
        unit = P.parse(self.src, need_program=False)
        if unit.program is None:
            self.without_program(unit, need_program)
        own = set(unit.modules)
        unit.missing = {}
        ours = set()                                            # the files that come with Boreas
        work = [(u, u.line, None) for u in uses_in(unit)]       # (use, the line of the program's file that leads to it, its file)
        while work:
            u, via, home = work.pop(0)
            name = file = u.module
            if home in ours and name + ".bor" in shipped() and (name in own or not self.is_shipped(name)):
                name = u.module = "boreas_" + name                 # the program has its own `dates`, and the plot module still needs ours
            if name in own:
                if home is not None:
                    self.clash(u, name, home, unit)
                continue
            if name in unit.modules:
                continue
            text = self.text(name) if name == file else shipped_text(file)
            if text is None:
                if self.folder is not None:
                    unit.missing[name] = self.nowhere(name)
                continue
            if isinstance(text, LangError):
                raise LangError(f"line {u.line}: {text}")
            self.names.append(name + ".bor")
            self.via.append(via)
            other = P.parse(text, len(self.names) * FILE_LINES, need_program=False)
            problem = not_one_module(other, file, name + ".bor")
            if problem:
                raise LangError(f"line {u.line}: {problem[1]}")
            unit.modules[name] = other.modules[file]
            unit.modules[name].name = name
            if name != file or self.is_shipped(name):
                ours.add(name + ".bor")
            work += [(x, via, name + ".bor") for x in uses_in(other)]
        unit.files = self.names
        return unit

    def without_program(self, unit, need_program):
        """A file with no program is fine to check when it is a module's file."""
        stem = os.path.splitext(os.path.basename(self.path))[0] if self.path else None
        if need_program or not unit.modules:
            only = next(iter(unit.modules)) if len(unit.modules) == 1 else None
            raise LangError("no program found" + (f": this file holds the module '{only}', for other files to use" if only else ""))
        problem = not_one_module(unit, stem, os.path.basename(self.path) if self.path else "this file")
        if problem:
            raise LangError(f"line {problem[0]}: {problem[1]}")

    def nowhere(self, name):
        other = next((f for f in sorted(self.listed or ()) if f.lower() == name + ".bor"), None)
        if other is not None:
            return f": its file is called {other}, but must be called {name}.bor, in small letters"
        return f": it is not in this file, and there is no {name}.bor in its folder"

    def clash(self, u, name, home, unit):
        """The file `home` uses a module that the program's file has: a file cannot see that one."""
        main = os.path.basename(self.path) if self.path else "the program's file"
        if self.text(name) is None:
            raise LangError(f"line {u.line}: module '{name}' is inside {main}, where other files cannot use it; "
                            f"move it to a file called {name}.bor")
        raise LangError(f"line {u.line}: there are two modules '{name}' in this program, one in {name}.bor and one in {main} "
                        f"(line {unit.modules[name].line}); give one of them another name")

    # -- what the user is shown ----------------------------------------------------------------------------------------
    def place(self, line):
        """(file, line in it) for a line number; the file is None for the program's own."""
        which, line = divmod(line, FILE_LINES)
        return (self.names[which - 1] if 0 < which <= len(self.names) else None), line

    def references(self, text, here):
        """`text` with each line number of another file written as the user knows it; `here`: the file the text is about."""
        def one(m):
            file, line = self.place(int(m.group(1)))
            return m.group() if file is None else f"line {line}" if file == here else f"line {line} of {file}"
        return LINE_RE.sub(one, text) if self.names else text

    def shown(self, text):
        """An error message that may start with `line N: `."""
        m = re.match(r"line (\d+): ", text)
        file, line = self.place(int(m.group(1))) if m else (None, 0)
        if file is None:
            return self.references(text, None)
        return f"{file}, line {line}: " + self.references(text[m.end():], file)

    def renamed(self, err):
        """The LangError `err` as the user is shown it."""
        new = LangError(self.shown(str(err)))
        new.col, new.length = err.col, err.length
        return new


def shipped_path(name):
    return os.path.join(SHIPPED, name + ".bor")


def shipped_text(name):
    return read_text(shipped_path(name))


def shipped():
    """The files of the modules that come with Boreas."""
    return {f for f in os.listdir(SHIPPED) if f.endswith(".bor")}


def only_a_program(text, name):
    """Does the file hold a program, and no module `name`? Seen without parsing it, as it may have mistakes of its own."""
    return bool(PROGRAM_RE.search(text)) and not re.search(rf"^[ \t]*module[ \t]+{name}\b", text, re.I | re.M)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def uses_in(unit):
    return [n for n in walk(unit) if isinstance(n, P.Use)]


def first_line(d):
    """The line of a definition (a procedure does not keep its own: that of its first statement)."""
    return getattr(d, "line", None) or (d.body[0].line if d.body else d.end_line) or 1


def not_one_module(unit, name, file):
    """Why the file `file` cannot be the file of the module `name` (None: any name will do), as (line, message); or None."""
    rule = f"a file that other files use holds one module{f', {name!r},' if name else ''} and nothing else"
    if unit.program is not None:
        return 1, f"{file} holds a program; {rule}"
    outside = [*unit.functions.values(), *unit.structs.values(), *unit.interfaces.values()]
    if outside:
        first = min(outside, key=first_line)
        return first_line(first), f"'{first.name}' in {file} is outside a module; {rule}"
    if unit.ieee:
        return 1, f"`use ieee` in {file}: it is for the whole program, so it belongs in the program's own file"
    if len(unit.modules) > 1:
        return list(unit.modules.values())[1].line, f"{file} holds {len(unit.modules)} modules; {rule}"
    if not unit.modules:
        return 1, f"{file} holds no module; {rule}"
    only = next(iter(unit.modules.values()))
    if name is not None and only.name != name:
        return only.line, f"the module in {file} is called '{only.name}'; a module and its file have the same name"
    return None
