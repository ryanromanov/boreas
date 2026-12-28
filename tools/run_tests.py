"""Run the test suite in parallel: a few tests of one class per `python -m unittest` process, several processes at a time.

    python3 tools/run_tests.py            # all tests, one process per core
    python3 tools/run_tests.py -j 4       # at most 4 at a time
    python3 tools/run_tests.py test_compile test_check     # only these modules
    python3 tools/run_tests.py --part 1/3                  # a third of them; 2/3 and 3/3 are the rest (CI)

The result is the same as `python3 -m unittest discover -s tests`; only the order differs, and a
test class that one module imports from another runs once rather than twice. Modules listed in SERIAL
depend on timing (they send signals and wait), so they run alone after everything else."""
import argparse, concurrent.futures, os, re, subprocess, sys, tempfile, time, unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TESTS = os.path.join(ROOT, "tests")
SERIAL = {"test_interrupt"}
CACHE = tempfile.TemporaryDirectory()          # the programs the tests build, away from the user's own


def units(only, batch=4):
    """The tests to run, as lists of test ids of one class, at most `batch` in a list, biggest classes first, so
    that one slow class cannot hold up the whole run."""
    sys.path.insert(0, TESTS)
    by_class = {}

    def walk(suite):
        for t in suite:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                module = type(t).__module__
                tid = t.id()
                if module == "unittest.loader":           # a module that failed to import: run it to see the error
                    tid = module = tid.split(".")[-1]
                key = tid.rsplit(".", 1)[0] if module != tid else tid
                ids = by_class.setdefault(key, [])
                if tid not in ids:                        # a class imported into another module is listed twice
                    ids.append(tid)

    walk(unittest.TestLoader().discover(TESTS, top_level_dir=TESTS))
    groups = [ids for key, ids in by_class.items() if not only or key.split(".")[0] in only]
    groups.sort(key=len, reverse=True)
    return [ids[i:i + batch] for ids in groups for i in range(0, len(ids), batch)]


def part_of(work, part):
    """The units of one part, given as (which, how many): every n-th, so that each part gets some of every big class."""
    which, count = part
    return work[which - 1::count]


def part(text):
    m = re.fullmatch(r"(\d+)/(\d+)", text)
    if not m or not 1 <= int(m.group(1)) <= int(m.group(2)):
        raise argparse.ArgumentTypeError(f"{text!r} is not a part such as 1/3")
    return int(m.group(1)), int(m.group(2))


def run(ids):
    env = dict(os.environ, PYTHONPATH=TESTS + os.pathsep + os.environ.get("PYTHONPATH", ""), BOREAS_CACHE=os.environ.get("BOREAS_CACHE", CACHE.name))
    start = time.time()
    p = subprocess.run([sys.executable, "-m", "unittest", *ids], cwd=ROOT, env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    return name(ids), p.returncode, p.stdout + p.stderr, time.time() - start


def name(ids):
    return ids[0] if len(ids) == 1 else f"{ids[0].rsplit('.', 1)[0]} ({len(ids)} tests)"


def tally(text):
    ran = re.search(r"^Ran (\d+) tests?", text, re.M)
    skipped = re.search(r"skipped=(\d+)", text)
    return int(ran.group(1)) if ran else 0, int(skipped.group(1)) if skipped else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2, help="processes at a time (default: one per core)")
    ap.add_argument("modules", nargs="*", help="only these test modules (e.g. test_compile)")
    ap.add_argument("--part", type=part, default=(1, 1), help="only one part of the tests, such as 1/3")
    args = ap.parse_args()

    start = time.time()
    work = part_of(units(set(args.modules)), args.part)
    parallel = [u for u in work if u[0].split(".")[0] not in SERIAL]
    serial = [u for u in work if u[0].split(".")[0] in SERIAL]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.j)) as pool:
        for f in concurrent.futures.as_completed([pool.submit(run, u) for u in parallel]):
            r = f.result()
            results.append(r)
            if r[1] != 0:
                print(f"FAILED {r[0]}\n{r[2]}", flush=True)
    for u in serial:
        r = run(u)
        results.append(r)
        if r[1] != 0:
            print(f"FAILED {r[0]}\n{r[2]}", flush=True)

    ran = sum(tally(r[2])[0] for r in results)
    skipped = sum(tally(r[2])[1] for r in results)
    failed = [r[0] for r in results if r[1] != 0]
    print("slowest:", ", ".join(f"{u} {t:.0f}s" for u, _, _, t in sorted(results, key=lambda r: -r[3])[:5]))
    print(f"Ran {ran} tests in {len(results)} processes, {time.time() - start:.0f}s"
          + (f" (skipped={skipped})" if skipped else ""))
    if failed:
        print(f"FAILED: {len(failed)} of {len(results)}: " + ", ".join(failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
