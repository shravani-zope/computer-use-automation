"""In-memory stand-in for a core banking member information system.

All records are obviously synthetic. Nothing here is real PII.
"""

from __future__ import annotations

from typing import Any

# Two "tenants" running the same vendor product with different labels.
# This is the multi-tenant reuse stand-in: same app family, different chrome.
TENANTS: dict[str, dict[str, str]] = {
    "lakeside": {
        "institution": "Lakeside Credit Union",
        "member_label": "Member Number",
        "search_label": "Search",
        "results_caption": "Search results",
        "open_label": "Open",
    },
    "riverside": {
        "institution": "Riverside Credit Union",
        "member_label": "Member #",
        "search_label": "Find",
        "results_caption": "Inquiry results",
        "open_label": "Select",
    },
}

MEMBERS: dict[str, dict[str, Any]] = {
    "10001": {
        "name": "A. Rivera",
        "status": "active",
        "accounts": [
            {"id": "SV-10001-01", "type": "Savings", "balance": "4218.55"},
            {"id": "CK-10001-01", "type": "Checking", "balance": "890.12"},
        ],
    },
    "10002": {
        "name": "J. Chen",
        "status": "locked",
        "accounts": [
            {"id": "SV-10002-01", "type": "Savings", "balance": "150.00"},
        ],
    },
    "10003": {
        "name": "M. Patel",
        "status": "active",
        "accounts": [
            {"id": "SV-10003-01", "type": "Savings", "balance": "10240.00"},
            {"id": "CK-10003-01", "type": "Checking", "balance": "44.19"},
        ],
    },
}
