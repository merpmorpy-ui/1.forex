"""Adds the sign-in and sign-up screen and the AI threshold and pairs panel to frontend/src/App.tsx.
Run from the project root (the folder that contains backend and frontend):   python patch_accounts_frontend.py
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

REQUIRED_FILES = ["AuthScreen.tsx", "PaperAiSettingsPanel.tsx", "SettingsPage.tsx", "SimulatorPage.tsx", "HelpPage.tsx"]
path, original = load("frontend/src/App.tsx")
for name in REQUIRED_FILES:
    if not (Path("frontend/src") / name).exists():
        print(f"  WARNING frontend/src/{name} is missing. Copy it there before starting the website.")
text, problems = original, []
def a(label, old, new, marker):
    global text
    text = apply(text, label, old, new, marker, problems)

a("imports", "import SimulatorPage from './SimulatorPage';",
  "import SimulatorPage from './SimulatorPage';\nimport AuthScreen from './AuthScreen';\nimport PaperAiSettingsPanel from './PaperAiSettingsPanel';", "import AuthScreen from './AuthScreen';")
a("sign-in and sign-up screen", "<LoginScreen onLogin={signIn} />", "<AuthScreen onLogin={signIn} />", "<AuthScreen onLogin={signIn} />")
a("AI threshold and pairs panel",
  '<section className="panel instruction-panel"><div className="panel-heading"><div><h2>Instruction repository</h2>',
  '<PaperAiSettingsPanel session={session} refreshKey={marketRefresh} />\n            <section className="panel instruction-panel"><div className="panel-heading"><div><h2>Instruction repository</h2>',
  "<PaperAiSettingsPanel session")
ok = finish(path, original, text, problems)
sys.exit(0 if ok else 1)
