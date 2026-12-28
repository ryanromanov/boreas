"""`boreas FILE`: build the program and run it. The built program is kept in a cache folder and used again until the source, Boreas
or the C compiler changes; one that was not used for KEEP_DAYS is deleted."""
import glob
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

from .files import Files

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP_DAYS = 30
BUILT = re.compile(r".*-[0-9a-f]{32}(\.\d+\.part)?$")          # the name of a built program (or of one being written)
NO_COMPILER = """error: Boreas needs a C compiler to run a program, and found none. To install one:
  Mac:             xcode-select --install
  Debian, Ubuntu:  sudo apt install gcc
  Fedora:          sudo dnf install gcc
or set CC to the compiler to use."""


def cache_folder():
    if os.environ.get("BOREAS_CACHE"):
        return os.environ["BOREAS_CACHE"]
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/boreas")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "boreas")


def compiler_version():
    """What the C compiler says it is, or None when there is none that works (a Mac without the developer tools has a `cc` that
    only says so)."""
    from .cgen import find_compiler
    cc = find_compiler()
    if cc is None:
        return None
    try:
        r = subprocess.run([cc, "--version"], capture_output=True, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    return cc.encode() + b"\0" + r.stdout if r.returncode == 0 else None


def built_name(src, path, compiler, others=()):
    """The name of the built program: the source file's, and a hash of everything the program depends on (`others`: the (name,
    text) of the other files it may use)."""
    h = hashlib.sha256()
    for part in (src.encode("utf-8", "surrogateescape"), repr(sys.version_info[:2]).encode(), compiler,
                 *(x.encode("utf-8", "surrogateescape") for other in others for x in other)):
        h.update(hashlib.sha256(part).digest())
    for name in sorted(glob.glob(os.path.join(HERE, "*.py")) + [os.path.join(HERE, "cruntime.h")]):
        with open(name, "rb") as f:
            h.update(hashlib.sha256(f.read()).digest())
    stem = re.sub(r"[^A-Za-z0-9_]", "_", os.path.splitext(os.path.basename(path))[0])[:40]
    return f"{stem}-{h.hexdigest()[:32]}"


def tidy(folder):
    """Once a day, delete the built programs that were not used for KEEP_DAYS."""
    stamp, now = os.path.join(folder, "last-tidied"), time.time()
    try:
        if os.path.exists(stamp) and now - os.path.getmtime(stamp) < 86400:
            return
        with open(stamp, "w"):
            pass
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if BUILT.match(name) and os.path.isfile(path) and now - os.path.getmtime(path) > KEEP_DAYS * 86400:
                os.remove(path)
    except OSError:
        pass                                                  # another run is doing the same, or the folder cannot be written


class NotBuilt(Exception):
    """The program cannot be built; the text says why, as the user should see it."""


def build_into(folder, src, path, files):
    """The built program for `src` (with the other files it uses, a Files), from `folder` or put there now."""
    from .cgen import build
    from .cli import source_to_c
    if os.environ.get("BOREAS_COMPILE_CORPUS"):
        save_program(src, os.environ["BOREAS_COMPILE_CORPUS"])
    compiler = compiler_version()
    program = os.path.join(folder, built_name(src, path, compiler or b"", files.everything()))
    if compiler is not None and os.access(program, os.X_OK):
        os.utime(program)                                     # used today
        return program
    text, problem = source_to_c(src, path, False, files)              # (a mistake in the program comes before a missing compiler)
    if problem:
        raise NotBuilt(problem)
    if compiler is None:
        raise NotBuilt(NO_COMPILER)
    part = f"{program}.{os.getpid()}.part"
    complaint = build(text, part)
    if complaint:
        raise NotBuilt(f"error: the C compiler failed:\n{complaint}")
    os.replace(part, program)                                 # (whole at once: another run may be looking)
    return program


def save_program(src, directory):
    """Development only (BOREAS_COMPILE_CORPUS=<directory>): keep every program that is run, for tools/compile_oracle.py."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, hashlib.sha1(src.encode()).hexdigest()[:12] + ".bor")
    if not os.path.exists(path):                              # several test processes may save the same program at once
        part = f"{path}.{os.getpid()}.part"
        with open(part, "w") as f:
            f.write(src)
        os.replace(part, path)


def usable_cache():
    """The cache folder, or None when it cannot be written."""
    folder = cache_folder()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return None
    return folder if os.access(folder, os.W_OK | os.X_OK) else None


def environment():
    return {**os.environ, "BOREAS_RUN": "1"}                  # shows each line at once, and leaves quietly at Control-C


def run_file(path, args):
    """Run the program in the file `path` with the arguments `args`; does not return."""
    try:
        with open(path) as f:
            src = f.read()
    except OSError as err:
        sys.exit(f"error: cannot read {path}: {err.strerror}")
    except UnicodeDecodeError:
        sys.exit(f"error: cannot read {path}: it is not a text file in UTF-8")
    files = Files(src, path)
    folder = usable_cache()
    try:
        if folder is not None:
            program = build_into(folder, src, path, files)
            tidy(folder)
            signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # (Python ignores it, and the program would too)
            os.execve(program, [path, *args], environment())
        with tempfile.TemporaryDirectory() as folder:          # no cache: a program for this run only
            program = build_into(folder, src, path, files)
            running = subprocess.Popen([path, *args], executable=program, env=environment())
            signal.signal(signal.SIGINT, signal.SIG_IGN)       # the program's to answer
            code = running.wait()
    except NotBuilt as err:
        sys.exit(str(err))
    sys.exit(code if code >= 0 else 128 - code)


def run_source(src, out=print, args=(), stdin=None):
    """Build and run the program `src` and return its exit code. Each line it prints is given to `out`; `args` are its name and
    arguments, `stdin` the text it reads (None: this process's own input). An error that stops it is raised as a LangError."""
    from .lexer import LangError
    with tempfile.TemporaryDirectory() as spare:
        try:
            program = build_into(usable_cache() or spare, src, args[0] if args else "program", Files(src, None))
        except NotBuilt as err:
            raise LangError(str(err)) from None
        straight = out is print and sys.stdout is sys.__stdout__
        r = subprocess.run([args[0] if args else "program", *args[1:]], executable=program, env=environment(),
                           stdout=None if straight else subprocess.PIPE, stderr=subprocess.PIPE,
                           **({} if stdin is None else {"input": stdin.encode()}))
    lines = [] if straight else r.stdout.decode().split("\n")
    for line in lines[:-1] + [x for x in lines[-1:] if x]:
        out(line)
    problem = r.stderr.decode()
    if problem.startswith("error: "):
        raise LangError(problem[len("error: "):].rstrip("\n"))
    return r.returncode
