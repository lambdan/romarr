"""Safe file and folder names: valid on ext4, exFAT, NTFS and SMB shares."""

import re
import unicodedata

# Characters Windows/exFAT refuse, plus control characters.
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}  # fmt: skip
MAX_NAME_BYTES = 255


def sanitize_filename(name: str, replacement: str = "_") -> str:
    """Make `name` usable as a single path component on any common filesystem.

    No-Intro and Redump names are almost always unchanged by this.
    """
    cleaned = unicodedata.normalize("NFC", name)
    # Redump writes "Title - Subtitle" where the real title has a colon; do the same.
    cleaned = cleaned.replace(": ", " - ")
    cleaned = _FORBIDDEN.sub(replacement, cleaned)
    cleaned = cleaned.strip().rstrip(". ")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = replacement
    stem, dot, ext = cleaned.rpartition(".")
    if (stem if dot else cleaned).upper() in _RESERVED:
        cleaned = f"_{cleaned}"
    return _truncate(cleaned)


def _truncate(name: str) -> str:
    """Shorten to MAX_NAME_BYTES of UTF-8, keeping the extension."""
    if len(name.encode()) <= MAX_NAME_BYTES:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 10:
        stem, ext = name, ""
    suffix = f".{ext}" if ext else ""
    budget = MAX_NAME_BYTES - len(suffix.encode())
    encoded = stem.encode()[:budget]
    return encoded.decode(errors="ignore").rstrip(". ") + suffix


def unique_name(name: str, taken: set[str]) -> str:
    """`name`, or `name (2)`, `name (3)`… compared case-insensitively (exFAT, SMB)."""
    folded = {t.casefold() for t in taken}
    if name.casefold() not in folded:
        return name
    n = 2
    while f"{name} ({n})".casefold() in folded:
        n += 1
    return f"{name} ({n})"
