"""Prepares FOREX-AI for cloud hosting: allowed website address, optional built-in scheduler, configurable API address.
Run from the project root (the folder that contains backend and frontend):   python patch_cloud.py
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
    """Writes every file or none of them."""
    bad = [(str(path), problems) for path, _o, _t, problems in items if problems]
    if bad:
        print("\nNOTHING WAS WRITTEN. Fix these first:")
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

LIFESPAN = """@asynccontextmanager
async def lifespan(_: FastAPI):
    # RUN_SCHEDULER=1 runs the collector and analysis inside this process (for one free always-on web service).
    # Leave it unset on your own computer and keep using python -m app.scheduler.
    stop = threading.Event()
    worker = None
    if os.getenv("RUN_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        from app.cloud_scheduler import run_loop

        worker = threading.Thread(target=run_loop, args=(stop,), name="forex-ai-scheduler", daemon=True)
        worker.start()
    yield
    stop.set()


app = FastAPI(title="FOREX-AI API", version="0.1.0", lifespan=lifespan)"""

CORS_OLD = 'allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],'
CORS_NEW = ('allow_origins=[origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if origin.strip()],')
API_OLD = "const apiBase = 'http://127.0.0.1:8000';"
API_NEW = "const apiBase = ((import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000').replace(/\\/+$/, '');"
ENV_NOTE = """
# --- Cloud hosting (leave these out on your own computer) ---
# DB_SSLMODE=require
# CORS_ORIGINS=https://your-website.onrender.com
# RUN_SCHEDULER=1
# CLOUD_CYCLE_SECONDS=900
# INGEST_TIMEFRAMES=H1,H4,D1
# ANALYSIS_TIMEFRAMES=H1,H4
# PAPER_AI_TIMEFRAMES=H1,H4
"""

results = []
path, original = load("backend/app/main.py")
text, problems = original, []
def a(label, old, new, marker):
    global text
    text = apply(text, label, old, new, marker, problems)
a("imports", "from enum import Enum", "import threading\nfrom contextlib import asynccontextmanager\nfrom enum import Enum", "from contextlib import asynccontextmanager")
a("built-in scheduler hook", 'app = FastAPI(title="FOREX-AI API", version="0.1.0")', LIFESPAN, "lifespan=lifespan)")
a("allowed website addresses", CORS_OLD, CORS_NEW, 'os.getenv("CORS_ORIGINS"')
results.append((path, original, text, problems))

src = Path("frontend/src")
if not src.exists():
    sys.exit("Cannot find frontend/src. Run this from the project root.")
for file in sorted(src.glob("*.tsx")):
    original = file.read_text(encoding="utf-8")
    if "apiBase" not in original:
        continue
    text, problems = original, []
    a(f"API address in {file.name}", API_OLD, API_NEW, "import.meta.env.VITE_API_BASE")
    results.append((file, original, text, problems))

env_path = Path("backend/.env.example")
if env_path.exists():
    original = env_path.read_text(encoding="utf-8")
    text = original if "Cloud hosting" in original else original.rstrip("\n") + "\n" + ENV_NOTE
    results.append((env_path, original, text, []))

for need in ("backend/app/cloud_scheduler.py",):
    if not Path(need).exists():
        print(f"  WARNING {need} is missing. Copy it there before deploying.")
sys.exit(0 if commit(results) else 1)
