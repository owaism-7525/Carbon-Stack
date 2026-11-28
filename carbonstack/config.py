"""Settings. Everything here is sandbox-safe by default."""
import os
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/carbonstack")
SANDBOX = os.environ.get("SANDBOX", "1") == "1"          # enables fake payments and failure injection
CERT_DIR = Path(os.environ.get("CERT_DIR", ROOT / "var" / "certificates"))
PLEDGE_WINDOW_DAYS = 90                                    # an uncovered pledge is refunded this long after it is made
STRANDED_NOTICE_DAYS = 30                                  # the sponsor is warned this long before expiry (day 60 of 90)
VERIFY_BASE_URL = os.environ.get("VERIFY_BASE_URL", "http://localhost:8000")
PLEDGE_STEP_T = Decimal("0.01")                     # smallest pledge through the partner API. Direct orders stay whole tonnes
QUOTE_TTL_MINUTES = int(os.environ.get("QUOTE_TTL_MINUTES", "15"))
CENT = Decimal("0.01")
