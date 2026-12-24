"""Save what the programs of the comparison tests print (see tests/saved.py).

    python3 tools/record_outputs.py                     # every test module that has saved outputs, or needs them
    python3 tools/record_outputs.py test_compile        # only these

What the compiled programs print is saved as the right answer, so read the difference (`git diff tests/expected`) before committing:
it says how many answers are new and lists every one that changed. Nothing is written when a test fails."""
import glob, json, os, re, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED = os.path.join(ROOT, "tests", "expected")
HELPERS = r"\b(same_as_saved|same_or_rejected|same_or_missing|rejected_alike|expected)\("


def main():
    modules = sys.argv[1:] or [os.path.basename(p)[:-3] for p in sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))
                               if re.search(HELPERS, open(p).read())]
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "run_tests.py"), *modules], env=dict(os.environ, BOREAS_RECORD=tmp))
        if done.returncode:
            sys.exit("a test failed: nothing is saved")
        found = {}
        for part in glob.glob(os.path.join(tmp, "*")):
            module = os.path.basename(part).split(".")[0]
            for line in open(part):
                key, entry = json.loads(line)
                old = found.setdefault(module, {}).setdefault(key, entry)
                if {**old, "test": ""} != {**entry, "test": ""}:
                    sys.exit(f"{entry['test']}: a program printed two different things: {old} and {entry}")
                if entry["test"] < old["test"]:
                    found[module][key] = entry
    os.makedirs(EXPECTED, exist_ok=True)
    for module in modules:
        path = os.path.join(EXPECTED, module + ".json")
        entries = sorted(found.get(module, {}).items(), key=lambda x: (x[1]["test"], x[0]))
        before = json.load(open(path)) if os.path.exists(path) else {}
        changed = [e["test"] for k, e in entries if k in before and {**before[k], "test": ""} != {**e, "test": ""}]
        if entries:
            with open(path, "w") as f:
                f.write("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(e)}" for k, e in entries) + "\n}\n")
        elif os.path.exists(path):
            os.remove(path)
        print(f"{module}: {len(entries)} programs, {len(found.get(module, {}).keys() - before.keys())} new, {len(changed)} changed")
        for test in changed:
            print("  CHANGED:", test)


if __name__ == "__main__":
    main()
