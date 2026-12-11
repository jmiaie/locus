"""The three quick-start notes from the README, indexed into a temp store."""

import tempfile
from pathlib import Path

from locus import LocusEngine

NOTES = {
    "auth.md": "# Auth\n\nJWT tokens are validated on every request by the gateway.\n",
    "billing.md": "# Billing\n\nInvoices are sent on the first of the month.\n",
    "deploy.md": "# Deploy\n\nProduction deploys require a green CI run.\n",
}


def quickstart_engine() -> LocusEngine:
    root = Path(tempfile.mkdtemp(prefix="locus-integrations-"))
    notes = root / "notes"
    notes.mkdir()
    for name, text in NOTES.items():
        (notes / name).write_text(text)
    engine = LocusEngine(store_path=root / ".locus")
    engine.index(notes)
    return engine
