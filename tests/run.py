"""All fixed tests at once, with a short report. See README.md."""

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEPT = HERE / "results"
CLOUD = {"requests": " (cloud)", "sound": ""}
PARTS = {"requests": "planner.py", "sound": "sound.py"}


def report(part: str, r: dict, old: dict | None):
    def line(name: str, value, before=None):
        print(f"  {name:<40}{value}{f'   (before: {before})' if before not in (None, value) else ''}")

    old = old or {}
    print(f"\n{part.capitalize()}")
    if part == "requests":
        line("right steps", f"{r['right']} of {r['of']}", old and f"{old['right']} of {old['of']}" or None)
        line("the cloud gave no answer", r["no answer"], old.get("no answer"))
        line("known by heart, no cloud needed", r["by heart"], old.get("by heart"))
    else:
        line("words made up from noise", f"{r['false words']} in {r['noise minutes']} minutes", old and f"{old['false words']} in {old['noise minutes']} minutes" or None)
        line("real thanks heard", f"{r['thanks heard']} of {r['thanks of']}", old and f"{old['thanks heard']} of {old['thanks of']}" or None)
        for how, n in r["wrong words of 100"].items():
            line(f"wrong words of 100, {how}", n, old.get("wrong words of 100", {}).get(how))
    line("seconds, middle" + CLOUD[part], r["middle"], old.get("middle"))
    line("seconds, slowest tenth from" + CLOUD[part], r["slowest tenth from"], old.get("slowest tenth from"))
    for w in r.get("wrong", []):
        print(f"    X {w['said']} -> {w['got'][:110]}   wanted: {w['wanted']}")
    for name, said in r.get("false", {}).items():
        print(f"    X {name}: {said[:5]}")
    for w in r.get("missed thanks", []):
        print(f"    X {w['said']} by {w['by']} -> {w['got']!r}")


def main():
    sys.stdout.reconfigure(errors="replace")
    wanted = sys.argv[1:] or list(PARTS)
    KEPT.mkdir(exist_ok=True)
    before = {p: next((json.loads(f.read_text("utf-8"))[p] for f in sorted(KEPT.glob("*.json"), reverse=True) if p in json.loads(f.read_text("utf-8"))), None) for p in wanted}
    running = {p: subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / PARTS[p])], stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8") for p in wanted}
    results, failed = {}, False
    for part, job in running.items():
        out, err = job.communicate()
        try:
            results[part] = json.loads(out.strip().splitlines()[-1])
        except (IndexError, ValueError):
            failed = True
            print(f"\n{part} did not finish:\n{err[-1500:]}")
            continue
        report(part, results[part], before[part])
    if results:
        file = KEPT / f"{time.strftime('%Y-%m-%d-%H%M%S')}.json"
        file.write_text(json.dumps(results, indent=1, ensure_ascii=False), "utf-8")
        print(f"\nKept in {file.relative_to(HERE.parent)}")
    sys.exit(failed)


if __name__ == "__main__":
    main()
