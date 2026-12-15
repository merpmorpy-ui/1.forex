"""Fixes the missing paper account: Enable AI creates it, the simulator page saves it, and the AI creates it if it is still missing.
Run from the project root (the folder that contains backend and frontend):   python patch_account_fix.py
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

def replace_lines(text, label, start_line, end_line_prefix, new, marker, problems):
    """Replaces from the line equal to start_line through the line that begins with end_line_prefix."""
    if marker in text:
        print(f"  skip   {label} (already applied)")
        return text
    lines = text.split("\\n")
    starts = [i for i, line in enumerate(lines) if line == start_line]
    if len(starts) != 1:
        problems.append(f"{label}: expected to find the start line once, found {len(starts)}")
        return text
    ends = [i for i in range(starts[0], len(lines)) if lines[i].startswith(end_line_prefix)]
    if not ends:
        problems.append(f"{label}: could not find where the old code ends")
        return text
    print(f"  apply  {label}")
    return "\\n".join(lines[:starts[0]] + new.rstrip("\\n").split("\\n") + lines[ends[0] + 1:])

results = []
path, original = load("backend/app/main.py")
text, problems = original, []
def a(label, old, new, marker):
    global text
    text = apply(text, label, old, new, marker, problems)
a("Enable AI creates the paper account",
  'row = connection.execute(text("""INSERT INTO paper_ai_settings (user_id, enabled, timeframes, updated_at)',
  'connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})\n    row = connection.execute(text("""INSERT INTO paper_ai_settings (user_id, enabled, timeframes, updated_at)',
  'ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})\n    row = connection.execute')
a("simulator page saves the account it creates",
  'account = connection.execute(text("SELECT account_id, starting_balance, created_at FROM paper_accounts WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one()',
  'connection.commit()  # keep the account that was just created: without this it is rolled back when the request ends\n    account = connection.execute(text("SELECT account_id, starting_balance, created_at FROM paper_accounts WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one()',
  "keep the account that was just created")
results.append((path, original, text, problems))

path2, original2 = load("backend/app/paper_ai.py")
text, problems = original2, []
a("AI creates a missing account",
  'accounts = connection.execute(text("""SELECT account.account_id FROM paper_accounts AS account',
  '# Safety net: switching the AI on must always leave the user with a paper account to trade with.\n    connection.execute(text("INSERT INTO paper_accounts (user_id) SELECT user_id FROM paper_ai_settings WHERE enabled = TRUE ON CONFLICT (user_id) DO NOTHING"))\n    accounts = connection.execute(text("""SELECT account.account_id FROM paper_accounts AS account',
  "Safety net: switching the AI on")
results.append((path2, original2, text, problems))
sys.exit(0 if commit(results) else 1)
