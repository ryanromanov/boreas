"""Check the compiler against the interpreter on a whole collection of programs.

    python3 tools/compile_oracle.py [-j N] [DIRECTORY]   (default: a collection made by running the test suite)

With no directory it runs the test suite (tools/run_tests.py) with BOREAS_COMPILE_CORPUS set, so that every program
the tests run is saved, and prints where; give that directory next time to skip collecting. Then it tries to compile
each program, several at a time (-j, default one per core). A program the compiler refuses is counted by the reason; one
with a mistake `boreas check` is sure of must stop the interpreter with the same message before any output;
one it compiles is run and its output, error text and exit code are compared with the interpreter's. Each program
runs in a scratch directory of its own, so programs that write files do not disturb each other or the repository.
With --save FILE it only runs the interpreter and writes what each program prints to FILE; with --against FILE the compiled
programs are compared with that, and the interpreter is not run.
Prints how many programs compiled and every difference (there should be none; a program it accepts but cannot turn
into valid C counts as one)."""
import argparse, collections, concurrent.futures, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = {**os.environ, "PYTHONPATH": ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}


def collect(directory):
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "run_tests.py")], cwd=ROOT,
                   env={**os.environ, "BOREAS_COMPILE_CORPUS": directory}, capture_output=True)


def run(args, cwd, timeout=40):
    return subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def interpret(path):
    """What the interpreter prints for the program in `path`: [stdout, stderr, exit code], or None when it does not finish."""
    work = tempfile.mkdtemp()                              # (a directory of its own: a file one run writes is not there for the other)
    try:
        r = run([sys.executable, "-m", "boreas", "--interpret", path], work)
        return [r.stdout, r.stderr, r.returncode]
    except subprocess.TimeoutExpired:
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(path, saved=None):
    """('refused', reason), ('compiled', None), ('rejected', None) (a sure mistake, the same in both), ('skipped', None), ('different', why) or ('invalid C', why)."""
    work = tempfile.mkdtemp()
    if saved is not None and os.path.basename(path) not in saved:
        return "different", "nothing is saved for this program"
    answer = (lambda: interpret(path)) if saved is None else (lambda: saved[os.path.basename(path)])
    try:
        exe = os.path.join(work, "prog")
        built = run([sys.executable, "-m", "boreas", "build", path, "-o", exe], work)
        if built.returncode != 0:
            if "the C compiler failed" in built.stderr:      # accepted, then not valid C: a bug, not a refusal
                return "invalid C", built.stderr.strip()[:200]
            if built.stderr.startswith("error: line "):      # a sure mistake: the interpreter must stop the same way, at once
                want = answer()
                if want == ["", built.stderr, built.returncode]:
                    return "rejected", None
                return "different", f"build {built.stderr.strip()[:60]!r}, interpreter {want and (want[2], want[1].strip()[:60])}"
            m = re.search(r"yet: (.*?)( \(line \d+\))?$", built.stderr.strip().split("\n")[-1])
            return "refused", re.sub(r"'[^']*'", "'..'", m.group(1))[:70] if m else built.stderr.strip()[:80]
        there = os.path.join(work, "c")
        os.mkdir(there)
        want = answer()
        if want is None:
            return "skipped", None                         # the interpreter itself did not finish
        try:
            got = run([exe], there, timeout=120)
        except subprocess.TimeoutExpired:
            return "different", "the compiled program did not finish"
        if [got.stdout, got.stderr, got.returncode] != want:
            return "different", (f"interpreter {want[2]} {want[1].strip()[:60]!r}, "
                                  f"compiled {got.returncode} {got.stderr.strip()[:60]!r}")
        return "compiled", None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2, help="programs at a time (default: one per core)")
    ap.add_argument("directory", nargs="?", help="the saved programs (default: collect them by running the tests)")
    ap.add_argument("--save", metavar="FILE", help="only run the interpreter, and write what it prints to FILE")
    ap.add_argument("--against", metavar="FILE", help="compare with what --save wrote, not with the interpreter")
    args = ap.parse_args()
    directory = args.directory
    if directory is None:
        directory = os.path.join(tempfile.mkdtemp(), "corpus")
        collect(directory)
        print(f"programs saved in {directory}")
    directory = os.path.abspath(directory)
    files = sorted(f for f in os.listdir(directory) if f.endswith(".bor"))
    if args.save:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.j) as pool:
            found = dict(zip(files, pool.map(interpret, [os.path.join(directory, f) for f in files])))
        with open(args.save, "w") as f:
            json.dump(found, f, indent=0, sort_keys=True)
        print(f"{len(found)} programs saved in {args.save}")
        return
    saved = json.load(open(args.against)) if args.against else None
    refused, compiled, different, skipped, rejected = collections.Counter(), 0, [], 0, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.j)) as pool:
        for name, (kind, why) in zip(files, pool.map(lambda f: check(os.path.join(directory, f), saved), files)):
            if kind == "refused":
                refused[why] += 1
                continue
            if kind == "rejected":
                rejected += 1
                continue
            if kind != "invalid C":
                compiled += 1
            if kind in ("different", "invalid C"):
                different.append((name, why))
            skipped += kind == "skipped"
    print(f"{len(files)} programs: {compiled} compiled, {rejected} stopped before running in both, {sum(refused.values())} refused")
    print(f"{len(different)} differences" + (f" ({skipped} skipped: the interpreter did not finish)" if skipped else ""))
    for name, why in different[:30]:
        print("  ", name, why)
    print("most common reasons for refusing:")
    for why, n in refused.most_common(int(os.environ.get("ORACLE_TOP", "15"))):
        print(f"  {n:5} {why}")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
