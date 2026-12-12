#!/usr/bin/env python3
"""Hook the step-A paper AI into the analysis cycle.

Run from the repo root:  python apply_paper_ai_patch.py
Needs the earlier analysis patch (the `_analyze_candle` loop) to be in place.
Nothing is written unless every edit matches. Review with `git diff`; undo with `git checkout backend/app`.
"""
import re
import sys
from pathlib import Path

AR = Path("backend/app/analysis_runner.py")
text = AR.read_text(encoding="utf-8")

if "from app.paper_ai import" in text:
    sys.exit("Already applied (analysis_runner.py already imports app.paper_ai). Nothing was written.")
if "logger = logging.getLogger" not in text:
    sys.exit("analysis_runner.py has no `logger`; apply the earlier analysis patch first. Nothing was written.")

# 1. Drop the old call (it ran before the regime and patterns of this candle were stored).
match = re.search(r"^[ \t]*ai_actions \+= _run_paper_ai\(.*\)[ \t]*\n", text, flags=re.M)
if not match or match.group(0).count("(") != match.group(0).count(")"):
    sys.exit("Could not find the one-line `ai_actions += _run_paper_ai(...)` call. Nothing was written.")
text = text[:match.start()] + text[match.end():]

# 2. Call the new AI after the regime and patterns are stored, guarded so an AI error cannot block analysis.
anchor = "                        patterns_saved += saved_patterns\n"
if text.count(anchor) != 1:
    sys.exit(f"Expected 1 `patterns_saved += saved_patterns` line, found {text.count(anchor)}. Nothing was written.")
call = '''                    try:
                        with active_connection.begin_nested():
                            ai_actions += run_paper_ai(
                                active_connection, int(pair["pair_id"]), str(pair["symbol"]), timeframe,
                                latest["candle_time"], series, values,
                            )
                    except Exception:
                        logger.exception("Paper AI failed for %s %s; analysis continues", pair["symbol"], timeframe)
'''
text = text.replace(anchor, anchor + call)

# 3. Import it.
lines = text.split("\n")
first_app_import = next((i for i, line in enumerate(lines) if line.startswith("from app.")), None)
if first_app_import is None:
    sys.exit("No `from app.` import found to place the new import next to. Nothing was written.")
lines.insert(first_app_import, "from app.paper_ai import run_paper_ai")
AR.write_text("\n".join(lines), encoding="utf-8")
print("Patched analysis_runner.py. Review with: git diff")
