"""Applies the fixes from the Graphify review of pull request 1 to backend/app/main.py and backend/app/db/schema.sql.
Run from the project root (the folder that contains backend and frontend):   python patch_review_fixes.py
Every change is checked first. If a piece of code is not where it should be, nothing is written and the script says which.
Already-applied changes are skipped, so it is safe to run twice. A backup (.bak) is kept next to each file.
"""
import re
import sys
from pathlib import Path

def load(path):
    p = Path(path)
    if not p.exists():
        sys.exit(f"Cannot find {path}. Run this from the project root.")
    return p, p.read_text(encoding="utf-8")

def apply(text, label, old, new, marker, problems, regex=False):
    if marker in text:
        print(f"  skip   {label} (already applied)")
        return text
    found = len(re.findall(old, text)) if regex else text.count(old)
    if found != 1:
        problems.append(f"{label}: expected to find the original code once, found {found}")
        return text
    print(f"  apply  {label}")
    return re.sub(old, lambda _m: new, text, count=1) if regex else text.replace(old, new, 1)

def finish(path, original, text, problems):
    if problems:
        print("\nNOTHING WAS WRITTEN to " + str(path) + ". Fix these first:")
        for item in problems:
            print("  - " + item)
        return False
    if text != original:
        backup = Path(str(path) + ".bak")
        if not backup.exists():
            backup.write_text(original, encoding="utf-8")
        Path(path).write_text(text, encoding="utf-8")
        print(f"Saved {path} (backup: {backup.name})")
    else:
        print(f"{path} already up to date")
    return True

def commit(items):
    """Writes every file or none of them, so main.py and paper_ai.py never end up out of step."""
    bad = [(str(path), problems) for path, _o, _t, problems in items if problems]
    if bad:
        print("\\nNOTHING WAS WRITTEN. Fix these first:")
        for name, problems in bad:
            for item in problems:
                print(f"  - {name}: {item}")
        return False
    for path, original, text, _p in items:
        if text != original:
            backup = Path(str(path) + ".bak")
            if not backup.exists():
                backup.write_text(original, encoding="utf-8")
            Path(path).write_text(text, encoding="utf-8")
            print(f"Saved {path} (backup: {backup.name})")
        else:
            print(f"{path} already up to date")
    return True


def dedupe_imports(text):
    """Removes import lines that appear twice in the top import block, and a narrower datetime import."""
    out, seen, top = [], set(), True
    for line in text.split("\n"):
        if top and (line.startswith("from ") or line.startswith("import ")) and "(" not in line:
            if line in seen:
                continue
            seen.add(line)
        elif top and line.strip() and not line.startswith(("from ", "import ", "#", " ", ")")):
            top = False
        out.append(line)
    text = "\n".join(out)
    if "from datetime import datetime, timedelta, timezone" in text:
        text = text.replace("from datetime import datetime, timezone\n", "", 1)
    return text

def fix_comment_semicolons(text):
    """apply_schema splits the file at every semicolon, so a semicolon in a comment breaks it."""
    return "\n".join(line.replace(";", ",") if line.lstrip().startswith("--") and ";" in line else line for line in text.split("\n"))

results = []
path, original = load("backend/app/main.py")
text, problems = original, []
def a(label, old, new, marker):
    global text
    text = apply(text, label, old, new, marker, problems)
a("pair changes wait for each other",
  'others = connection.execute(text("SELECT COUNT(*) FROM currency_pairs WHERE enabled = TRUE AND symbol <> :symbol"), {"symbol": symbol}).scalar_one()',
  'connection.execute(text("SELECT 1 FROM currency_pairs WHERE enabled = TRUE FOR UPDATE"))  # a second admin request waits here, then sees the first one\'s result\n        others = connection.execute(text("SELECT COUNT(*) FROM currency_pairs WHERE enabled = TRUE AND symbol <> :symbol"), {"symbol": symbol}).scalar_one()',
  "FROM currency_pairs WHERE enabled = TRUE FOR UPDATE")
a("open positions always included in equity",
  "ORDER BY position.opened_at DESC LIMIT 200",
  "ORDER BY (position.closed_at IS NULL) DESC, position.opened_at DESC LIMIT 200",
  "ORDER BY (position.closed_at IS NULL) DESC")
before = text
text = dedupe_imports(text)
print("  apply  duplicate imports removed" if text != before else "  skip   duplicate imports (none found)")
results.append((path, original, text, problems))

path2, original2 = load("backend/app/db/schema.sql")
fixed = fix_comment_semicolons(original2)
print("  apply  semicolons in comments replaced with commas" if fixed != original2 else "  skip   comments (no semicolons found)")
results.append((path2, original2, fixed, []))
sys.exit(0 if commit(results) else 1)
