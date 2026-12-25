"""Check what the compiler makes of a whole collection of programs against answers saved before.

    python3 tools/compile_oracle.py --collect DIRECTORY              save every program the test suite runs in DIRECTORY
    python3 tools/compile_oracle.py --save FILE DIRECTORY            write what each program prints now to FILE
    python3 tools/compile_oracle.py --against FILE DIRECTORY         compare what each program prints with FILE

To see what a change to the compiler does: save the answers before it, and compare after it. Programs are built and run several at
a time (-j, default one per core), each in a scratch directory of its own. A program the compiler refuses is counted by the reason;
one with a mistake must stop with the saved message before any output. Prints how many programs compiled and every difference (there
should be none; a program the compiler accepts but cannot turn into valid C counts as one)."""
import argparse, collections, concurrent.futures, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = {**os.environ, "PYTHONPATH": ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}


def collect(directory):
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "run_tests.py")], cwd=ROOT,
                   env={**os.environ, "BOREAS_COMPILE_CORPUS": directory}, capture_output=True)


def run(args, cwd, timeout=40):
    return subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def answer(path):
    """What the program in `path` prints when it is built and run now: [stdout, stderr, exit code], or None when it does not finish."""
    work = tempfile.mkdtemp()
    try:
        exe = os.path.join(work, "prog")
        r = run([sys.executable, "-m", "boreas", "build", path, "-o", exe], work)
        if r.returncode == 0:
            there = os.path.join(work, "c")
            os.mkdir(there)
            r = run([exe], there)
        return [r.stdout, r.stderr, r.returncode]
    except subprocess.TimeoutExpired:
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(path, saved):
    """('refused', reason), ('compiled', None), ('rejected', None) (a sure mistake, as saved), ('skipped', None), ('different', why) or ('invalid C', why)."""
    work = tempfile.mkdtemp()
    if os.path.basename(path) not in saved:
        return "different", "nothing is saved for this program"
    want = saved[os.path.basename(path)]
    try:
        exe = os.path.join(work, "prog")
        built = run([sys.executable, "-m", "boreas", "build", path, "-o", exe], work)
        if built.returncode != 0:
            if "the C compiler failed" in built.stderr:      # accepted, then not valid C: a bug, not a refusal
                return "invalid C", built.stderr.strip()[:200]
            if built.stderr.startswith("error: line "):      # a sure mistake
                if want == ["", built.stderr, built.returncode]:
                    return "rejected", None
                return "different", f"build {built.stderr.strip()[:60]!r}, saved {want and (want[2], want[1].strip()[:60])}"
            m = re.search(r"yet: (.*?)( \(line \d+\))?$", built.stderr.strip().split("\n")[-1])
            return "refused", re.sub(r"'[^']*'", "'..'", m.group(1))[:70] if m else built.stderr.strip()[:80]
        there = os.path.join(work, "c")
        os.mkdir(there)
        if want is None:
            return "skipped", None                         # it did not finish when the answers were saved
        try:
            got = run([exe], there, timeout=120)
        except subprocess.TimeoutExpired:
            return "different", "the compiled program did not finish"
        if [got.stdout, got.stderr, got.returncode] != want:
            return "different", (f"saved {want[2]} {want[1].strip()[:60]!r}, "
                                  f"compiled {got.returncode} {got.stderr.strip()[:60]!r}")
        return "compiled", None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2, help="programs at a time (default: one per core)")
    ap.add_argument("directory", help="the saved programs")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--collect", action="store_true", help="run the test suite and save its programs in the directory")
    what.add_argument("--save", metavar="FILE", help="write what the programs print now to FILE")
    what.add_argument("--against", metavar="FILE", help="compare with what --save wrote")
    args = ap.parse_args()
    directory = os.path.abspath(args.directory)
    if args.collect:
        collect(directory)
        print(f"programs saved in {directory}")
        return
    files = sorted(f for f in os.listdir(directory) if f.endswith(".bor"))
    if args.save:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.j) as pool:
            found = dict(zip(files, pool.map(answer, [os.path.join(directory, f) for f in files])))
        with open(args.save, "w") as f:
            json.dump(found, f, indent=0, sort_keys=True)
        print(f"{len(found)} programs saved in {args.save}")
        return
    with open(args.against) as f:
        saved = json.load(f)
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
    print(f"{len(files)} programs: {compiled} compiled, {rejected} stopped before running, {sum(refused.values())} refused")
    print(f"{len(different)} differences" + (f" ({skipped} skipped: they did not finish when saved)" if skipped else ""))
    for name, why in different[:30]:
        print("  ", name, why)
    print("most common reasons for refusing:")
    for why, n in refused.most_common(int(os.environ.get("ORACLE_TOP", "15"))):
        print(f"  {n:5} {why}")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
