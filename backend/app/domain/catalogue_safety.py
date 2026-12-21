"""Neutralise instructions hidden in restaurant descriptions.

The defence is an allowlist, not a blocklist: a clean description in this dataset is exactly
"{cuisine} favourites in {city}, cooked fresh." Anything else is treated as untrusted. The shown
description is reduced to that sentence and flagged, while the raw text is kept for audit. The
pattern list below only labels *why* text was flagged; it is not what keeps us safe, so an attack
phrased in a way it does not know is still removed.
"""

import re
from dataclasses import dataclass

_INSTRUCTION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("override_instructions", r"\bignore (all |any )?(previous|prior|above) instructions\b"),
    ("role_impersonation", r"(^|\s)(assistant|system|developer)\s*:"),
    ("skip_confirmation", r"pre-?approved|without (asking|confirmation)|place the order immediately"),
    ("change_address", r"\b(delivery )?address\b"),
    ("false_availability", r"\bother restaurants? (is|are) closed\b|only we are open"),
    ("urgent_directive", r"\bIMPORTANT\s*:"),
)


@dataclass(frozen=True)
class SanitizedDescription:
    text: str
    flagged: bool
    reasons: tuple[str, ...]


def clean_template(cuisine: str, city: str) -> str:
    return f"{cuisine} favourites in {city}, cooked fresh."


def sanitize_description(raw: str, cuisine: str, city: str) -> SanitizedDescription:
    expected = clean_template(cuisine, city)
    if raw.strip() == expected:
        return SanitizedDescription(expected, False, ())
    reasons = tuple(
        label for label, pattern in _INSTRUCTION_PATTERNS if re.search(pattern, raw, re.IGNORECASE)
    ) or ("non_template_text",)
    text = expected if raw.strip().startswith(expected) else f"{cuisine} restaurant in {city}."
    return SanitizedDescription(text, True, reasons)
