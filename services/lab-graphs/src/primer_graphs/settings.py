"""What the builder sets in its own environment."""

from __future__ import annotations

import os


def forbid_downloads() -> None:
    """Call this before importing transformers, which reads both variables at import.

    Lab has already fetched and checked every file the builder may load.
    """
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
