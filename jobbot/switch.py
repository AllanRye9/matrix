"""On/off switches for the two bots."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
JOBS = "PIITRADE_JOB_POSTING"
LISTINGS = "PIITRADE_STATUS"


def is_on(name: str) -> bool:
    """Read on every call, so editing .env takes effect without a restart. Unset means off."""
    value = dotenv_values(ENV_FILE).get(name) or os.getenv(name) or ""
    return value.strip().lower() in ("on", "true", "1", "yes")
