import json
import os
import re
import sys
from .lexer import LangError
from .files import Files
from .link import Linker
from .names import undeclared_names, unused_variables

USAGE = """usage:
  boreas FILE.bor [ARGUMENT...]      build a program and run it (the built program is kept until something changes)
  boreas check FILE.bor [--json]     parse and check without running; exit 1 on errors (not on warnings)
  boreas check - [--path FILE.bor] [--json]
                                     the same for the text on standard input; --path says which file it is
                                     the text of, so that the other files of the program are found beside it
  boreas emit-c FILE.bor [--release] print the C the compiler writes for a program
  boreas build FILE.bor -o PROGRAM [--release] [--keep]
                                     compile to a native program (the numeric part of the language so far;
                                     --release leaves out the integer overflow checks; --keep also writes PROGRAM.c)
  boreas lsp                         language server on stdin/stdout (errors as diagnostics)
  boreas fmt [--check] [--indent N | --tabs] FILE.bor [FILE...]
                                     re-indent files in place (2 spaces a level unless told);
                                     --check changes nothing and exits 1 if a file would change
  boreas convert [--define NAME[=VALUE]]... FILE.f90 [FILE...] [-o OUT]
                                     convert Fortran (free or fixed form; several files make one program);
                                     #if/#ifdef lines are evaluated with the macros you --define
  boreas convert --verify [--timeout SECONDS] [--input FILE] FILE.f90 [FILE...] [-o OUT]
                                     also run the original with gfortran and compare output"""


def run_source(src, out=print, args=(), stdin=None):
    """Build and run a program; returns its exit code (see run.py)."""
    from .run import run_source as build_and_run
    return build_and_run(src, out, args, stdin)


def check_source(src, path=None, read=None):
    """Parse, link and look for mistakes without running. Returns (errors, warnings), each a list of
    (line, col, message, length). A parse or link error stops the check, so it comes alone, and
    its line and col are None when it does not carry them; its length is always None. A mistake in another file of the
    program is given at the `use` that leads to that file."""
    files = Files(src, path, read)
    errors, warnings = check_files(files)
    return [at_use(files, err)[1] for err in errors], warnings


def at_use(files, err):
    """(the error where it is, as (file, line, col, message, length) with the file None for the program's own; the error as one of
    the program's own file)."""
    line, col, message, length = err
    file, own = files.place(line or 0)
    message = files.references(message, file)
    if file is None:
        return (None, line, col, message, length), (line, col, message, length)
    return (file, own, col, message, length), (files.via[files.names.index(file)], None, f"{file}, line {own}: {message}", None)


def check_files(files):
    """check_source for a program in several files, its lines still numbered as files.py does."""
    try:
        unit = files.load(need_program=False)
        linked = Linker(unit)
        errors = undeclared_names(unit, linked)
        try:
            from .typecheck import type_errors
            errors = sorted(errors + type_errors(unit, linked), key=lambda err: (err[0] or 0, err[1] or 0))
        except Exception:                      # the type check never stops the check of names
            pass
        warnings = [w for w in unused_variables(unit) if files.place(w[0])[0] is None]      # (another file's are for its own check)
        if not errors:
            from .samename import Apart
            from .typecheck import type_errors
            apart = Apart(unit)                # types of one name from two modules, mixed up
            if apart.written:
                try:
                    errors = [(line, col, apart.shown(message), length)
                              for line, col, message, length in type_errors(unit, Linker(unit))]
                except Exception:
                    pass
        return errors, warnings
    except LangError as e:
        m = re.match(r"line (\d+): (.*)", str(e), re.S)
        return [(int(m.group(1)) if m else None, e.col, m.group(2) if m else str(e), None)], []


def check_errors(src, path=None, read=None):
    """The errors of check_source, without the warnings."""
    return check_source(src, path, read)[0]


def check_command(args):
    as_json, path, names = False, None, []
    it = iter(args)
    for a in it:
        if a == "--json":
            as_json = True
        elif a == "--path":
            path = next(it, None)
            if not path:
                sys.exit("error: --path needs the name of the file the text belongs to")
        elif a.startswith("-") and a != "-":
            sys.exit(USAGE)
        else:
            names.append(a)
    if len(names) != 1:
        sys.exit(USAGE)
    if names[0] == "-":                       # the text on standard input: an editor's, which may not be saved
        try:
            src = sys.stdin.buffer.read().decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError:
            sys.exit("error: cannot read the text on standard input: it is not UTF-8")
        files = Files(src, path)
        path = path or "untitled"
    elif path is not None:
        sys.exit("error: --path is for a text on standard input: boreas check - --path FILE.bor")
    else:
        path = names[0]
        try:
            with open(path) as f:
                src = f.read()
        except OSError as e:
            sys.exit(f"error: {e}")
        files = Files(src, path)
    errors, warnings = check_files(files)
    errors = [at_use(files, err) for err in errors]
    if as_json:                                # (an editor shows the program's own file: another file's mistake is at the `use`)
        def listed(found):
            return [{"line": line, "col": col, "message": msg} for line, col, msg, _ in found]
        print(json.dumps({"file": path, "errors": listed([own for _, own in errors]), "warnings": listed(warnings)}))
    else:
        found = [(file or "", line or 1, col or 1, msg) for (file, line, col, msg, _), _ in errors]
        found += [("", line, col or 1, "warning: " + msg) for line, col, msg, _ in warnings]
        for file, line, col, msg in sorted(found, key=lambda f: f[:3]):
            print(f"{os.path.join(os.path.dirname(path), file) if file else path}:{line}:{col}: {msg}")
    sys.exit(1 if errors else 0)


def fmt_command(args):
    from .formatter import DEFAULT_INDENT, format_source
    check, tabs, indent, files = False, False, DEFAULT_INDENT, []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--check":
            check = True
        elif a == "--tabs":
            tabs = True
        elif a == "--indent" and i + 1 < len(args) and args[i + 1].isdigit() and int(args[i + 1]) > 0:
            indent = int(args[i + 1])
            i += 1
        elif a.startswith("-"):
            sys.exit(USAGE)
        else:
            files.append(a)
        i += 1
    if not files:
        sys.exit(USAGE)
    would_change = []
    for path in files:
        try:
            with open(path, newline="") as f:
                src = f.read()
        except OSError as e:
            sys.exit(f"error: {e}")
        try:
            formatted = format_source(src, indent, tabs)
        except LangError as e:
            sys.exit(f"error: {path}: {e}")
        if formatted == src:
            continue
        would_change.append(path)
        if not check:
            with open(path, "w", newline="") as f:
                f.write(formatted)
    if check:
        for path in would_change:
            print(f"{path}: would be reformatted")
        sys.exit(1 if would_change else 0)


def convert_command(args):
    from .fortran import convert_files
    paths, out_path, do_verify, timeout, input_path = [], None, False, None, None
    defines = {}
    it = iter(args)
    for a in it:
        if a == "--verify":
            do_verify = True
        elif a in ("--define", "-D"):
            spec = next(it, None)
            name, _, value = (spec or "").partition("=")
            if not re.fullmatch(r"[A-Za-z_]\w*", name):
                sys.exit("error: --define needs NAME or NAME=VALUE")
            defines[name] = value if "=" in spec else "1"
        elif a == "--timeout":
            try:
                timeout = float(next(it, None))
                if not timeout > 0:
                    raise ValueError
            except (TypeError, ValueError):
                sys.exit("error: --timeout needs a positive number of seconds")
        elif a == "--input":
            input_path = next(it, None)
            if input_path is None:
                sys.exit("error: --input needs a file name")
        elif a == "-o":
            out_path = next(it, None)
            if out_path is None:
                sys.exit("error: -o needs a file name")
        elif a.startswith("-") and len(a) > 1:
            sys.exit(USAGE)
        else:
            paths.append(a)
    if not paths or ((timeout is not None or input_path is not None) and not do_verify):
        sys.exit(USAGE)
    sources = []
    for path in paths:
        try:
            with open(path) as f:
                sources.append((os.path.basename(path), f.read(), os.path.dirname(os.path.abspath(path))))
        except OSError as e:
            sys.exit(f"error: {e}")
    text, findings, where = convert_files(sources, defines)
    path = paths[0] if len(paths) == 1 else ", ".join(paths)
    if out_path:
        with open(out_path, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)

    todos = [f for f in findings if f[1] == "todo"]
    notes = [f for f in findings if f[1] == "note"]
    report = sys.stderr
    for line, kind, msg in sorted(findings, key=lambda f: (f[0], f[1] != "todo")):
        which, local = where(line) if line else (0, 0)
        place = f"{paths[which]}:{local}" if line else path
        print(f"{place}: {'TODO' if kind == 'todo' else 'note'}: {msg}", file=report)
    print(f"converted {path}: {len(todos)} TODO(s), {len(notes)} note(s)"
          + (f" -> {out_path}" if out_path else ""), file=report)
    if do_verify:
        from .verify import verify, DEFAULT_TIMEOUT
        sys.stdout.flush()
        stdin_text = ""
        if input_path is not None:
            try:
                with open(input_path) as f:
                    stdin_text = f.read()
            except OSError as e:
                sys.exit(f"error: {e}")
        sys.exit(verify(paths[0] if len(paths) == 1 else paths, text, bool(todos), timeout or DEFAULT_TIMEOUT, stdin_text=stdin_text, defines=defines))


def compile_to_c(path, release):
    with open(path) as f:
        return source_to_c(f.read(), path, release)


def source_to_c(src, path, release, files=None):
    """The C text for the program `src` (from the file `path`), and None; or None and a message for the user."""
    files = files or Files(src, path)
    try:
        text, problem = files_to_c(files, path, release)
    except LangError as err:
        raise files.renamed(err) from None
    return text, files.references(problem, None) if problem else None


def files_to_c(files, path, release):
    from .cgen import NotCompiled, compile_unit
    unit = files.load()
    linked = Linker(unit)
    from .typecheck import stop_before_running
    stop_before_running(unit, linked)                          # "error: line N: ...", exit 1
    from .samename import Apart
    apart = Apart(unit)                                        # (two modules may each have a struct of one name)
    if not apart.written:
        apart = None
    else:
        try:
            linked = Linker(unit)
            stop_before_running(unit, linked)
        except LangError as err:
            raise LangError(apart.shown(str(err))) from None
    try:
        text = compile_unit(unit, linked, release)
        return apart.c_text(text) if apart else text, None
    except NotCompiled as err:
        err = apart.shown(str(err)) if apart else err
        return None, f"{path}: {err}"


def emit_c_command(args):
    release = "--release" in args
    files = [a for a in args if a != "--release"]
    if len(files) != 1 or files[0].startswith("-"):
        sys.exit(USAGE)
    text, problem = compile_to_c(files[0], release)
    if problem:
        sys.exit(problem)
    sys.stdout.write(text)


def build_command(args):
    from .cgen import build
    release, keep = "--release" in args, "--keep" in args
    rest = [a for a in args if a not in ("--release", "--keep")]
    if "-o" not in rest or rest.index("-o") + 1 >= len(rest):
        sys.exit(USAGE)
    i = rest.index("-o")
    output = rest[i + 1]
    files = rest[:i] + rest[i + 2:]
    if len(files) != 1 or files[0].startswith("-"):
        sys.exit(USAGE)
    text, problem = compile_to_c(files[0], release)
    if problem:
        sys.exit(problem)
    complaint = build(text, output, release, keep)
    if complaint:
        sys.exit(f"error: the C compiler failed:\n{complaint}")
    print(f"built {output}" + (" (release: no integer overflow checks)" if release else ""))


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        sys.exit(USAGE)
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():    # a pipe: show each line at once
        sys.stdout.reconfigure(line_buffering=True)
    try:
        if args[0] == "check":
            check_command(args[1:])
        elif args[0] == "lsp" and len(args) == 1:
            from .lsp import serve
            serve()
        elif args[0] == "emit-c":
            emit_c_command(args[1:])
        elif args[0] == "build":
            build_command(args[1:])
        elif args[0] == "convert":
            convert_command(args[1:])
        elif args[0] == "fmt":
            fmt_command(args[1:])
        elif args[0] != "" and not args[0].startswith("-"):      # boreas FILE [ARGUMENT ...]
            from .run import run_file
            run_file(args[0], args[1:])
        else:
            sys.exit(USAGE)
    except LangError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:                    # Control-C or an editor's Stop button: leave quietly
        sys.exit(130)                            # the shell's code for SIGINT


if __name__ == "__main__":
    main()
