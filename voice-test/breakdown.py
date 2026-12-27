"""Show where the time went in each reply of the current ARCON run."""
import json
import re

for line in open("logs/voice.log", encoding="utf-8"):
    line = re.sub(r"\x1b\[[\d;]*m", "", line)
    if "BREAKDOWN " in line:
        parts = json.loads(line.split("BREAKDOWN ")[1])["contributions"]
        print("  ".join(f"{p['label']} {p['duration_secs']:.2f}" for p in parts))
    elif "LATENCY " in line:
        print(line[11:19], "TOTAL", line.split("LATENCY ")[1].strip())
