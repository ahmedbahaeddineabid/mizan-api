"""Mizan: the consultation service (service.py), Mizan's own engine (engine.py) and the shared core
(legal_assistant.py: search, intake, Claude; report_view.py: the paper's HTML)."""
import sys
from pathlib import Path

_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here))  # the core modules import each other by plain name
if not (_here / "legal_assistant.py").exists():  # the source tree: the core lives in saudi-legal/
    sys.path.insert(1, str(_here.parent.parent))


def load_env(path):
    """Read KEY=VALUE lines from a .env file into the environment (settings already set win).
    MIZAN_ENV_FILE overrides the path; an empty MIZAN_ENV_FILE turns this off (the tests do)."""
    import os
    chosen = os.environ.get("MIZAN_ENV_FILE")
    if chosen is not None:
        if not chosen.strip():
            return
        path = chosen
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value
