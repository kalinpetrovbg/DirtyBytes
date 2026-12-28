"""Single source of scan settings shared with the web client."""
import json
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent / "web" / "config.json").read_text(encoding="utf-8"))
THRESHOLDS = CONFIG["thresholds"]
VIDEO_INTERVALS = CONFIG["intervals"]
RULES = CONFIG["rules"]
REASONS = {rule["reason"]: rule["description"] for rule in RULES}


def extensions(kind):
    return {"." + suffix for suffix in CONFIG["extensions"][kind]}
