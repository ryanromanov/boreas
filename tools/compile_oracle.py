"""Check the compiler against the interpreter on a whole collection of programs.

    python3 tools/compile_oracle.py [-j N] [DIRECTORY]   (default: a collection made by running the test suite)

With no directory it runs the test suite (tools/run_tests.py) with BOREAS_COMPILE_CORPUS set, so that every program
the tests run is saved, and prints where; give that directory next time to skip collecting. Then it tries to compile
each program, several at a time (-j, default one per core). A program the compiler refuses is counted by the reason; one
with a mistake `boreas check` is sure of must stop the interpreter with the same message before any output;
one it compiles is run and its output, error text and exit code are compared with the interpreter's. Each program
runs in a scratch directory of its own, so programs that write files do not disturb each other or the repository.
Prints how many programs compiled and every difference (there should be none; a program it accepts but cannot turn
into valid C counts as one)."""
import argparse, collections, concurrent.futures, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = {**os.environ, "PYTHONPATH": ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}


def collect(directory):
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "run_tests.py")], cwd=ROOT,
                   env={**os.environ, "BOREAS_COMPILE_CORPUS": directory}, capture_output=True)


def run(args, cwd, timeout=40):
    return subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def check(path):
    """('refused', reason), ('compiled', None), ('rejected', None) (a sure mistake, the same in both), ('skipped', None), ('different', why) or ('invalid C', why)."""
    work = tempfile.mkdtemp()
    try:
        exe = os.path.join(work, "prog")
        built = run([sys.executable, "-m", "boreas", "build", path, "-o", exe], work)
        if built.returncode != 0:
            if "the C compiler failed" in built.stderr:      # accepted, then not valid C: a bug, not a refusal
                return "invalid C", built.stderr.strip()[:200]
            if built.stderr.startswith("error: line "):      # a sure mistake: the interpreter must stop the same way, at once
                want = run([sys.executable, "-m", "boreas", path], work)
                if (want.stdout, want.stderr, want.returncode) == ("", built.stderr, built.returncode):
                    return "rejected", None
                return "different", f"build {built.stderr.strip()[:60]!r}, interpreter {want.returncode} {want.stderr.strip()[:60]!r}"
            m = re.search(r"yet: (.*?)( \(line \d+\))?$", built.stderr.strip().split("\n")[-1])
            return "refused", re.sub(r"'[^']*'", "'..'", m.group(1))[:70] if m else built.stderr.strip()[:80]
        here, there = os.path.join(work, "i"), os.path.join(work, "c")     # each in a directory of its own: a file one run
        os.mkdir(here)                                                     # writes is not there for the other
        os.mkdir(there)
        try:
            want = run([sys.executable, "-m", "boreas", path], here)
        except subprocess.TimeoutExpired:
            return "skipped", None                         # the interpreter itself did not finish
        try:
            got = run([exe], there, timeout=120)
        except subprocess.TimeoutExpired:
            return "different", "the compiled program did not finish"
        if (got.stdout, got.stderr, got.returncode) != (want.stdout, want.stderr, want.returncode):
            return "different", (f"interpreter {want.returncode} {want.stderr.strip()[:60]!r}, "
                                  f"compiled {got.returncode} {got.stderr.strip()[:60]!r}")
        return "compiled", None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2, help="programs at a time (default: one per core)")
    ap.add_argument("directory", nargs="?", help="the saved programs (default: collect them by running the tests)")
    args = ap.parse_args()
    directory = args.directory
    if directory is None:
        directory = os.path.join(tempfile.mkdtemp(), "corpus")
        collect(directory)
        print(f"programs saved in {directory}")
    directory = os.path.abspath(directory)
    files = sorted(f for f in os.listdir(directory) if f.endswith(".bor"))
    refused, compiled, different, skipped, rejected = collections.Counter(), 0, [], 0, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.j)) as pool:
        for name, (kind, why) in zip(files, pool.map(check, [os.path.join(directory, f) for f in files])):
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
