"""Makes every page use the API address from VITE_API_BASE instead of the local computer.
Run from the project root (the folder that contains frontend):   python fix_api_base.py
Safe to run twice."""
import sys
from pathlib import Path

OLD = "const apiBase = 'http://127.0.0.1:8000';"
NEW = "const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\\/+$/, '');"
src = Path("frontend/src")
if not src.exists():
    sys.exit("Cannot find frontend/src. Run this from the project root.")
changed, left = [], []
for file in sorted(src.glob("*.tsx")):
    text = file.read_text(encoding="utf-8")
    if OLD in text:
        file.write_text(text.replace(OLD, NEW), encoding="utf-8")
        changed.append(file.name)
    elif "127.0.0.1:8000" in text and "VITE_API_BASE" not in text:
        left.append(file.name)
print("Fixed:", ", ".join(changed) if changed else "nothing to change")
if left:
    print("Still mentions the local address and needs a manual look:", ", ".join(left))
