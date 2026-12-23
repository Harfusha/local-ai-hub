from __future__ import annotations


def decode_rag_text(raw: bytes) -> str | None:
    """Decode bounded source bytes while recognizing Unicode BOMs.

    NUL code points are rejected instead of being silently stripped, since
    they can indicate binary input or actual source data loss.
    """
    if raw.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        text = raw.decode("utf-32", errors="replace")
    elif raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        text = raw.decode("utf-16", errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8-sig", errors="replace")
    else:
        text = raw.decode("utf-8", errors="replace")
    if "\x00" in text:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def source_override_matches(raw: bytes, decoded_text: str, override: str) -> bool:
    """Accept current text or exact splitlines cache forms derived from raw bytes."""
    cached = str(override).replace("\r\n", "\n")
    if (
        cached == decoded_text
        or cached + "\n" == decoded_text
        or cached == decoded_text + "\n"
    ):
        return True
    normalized = "\n".join(decoded_text.splitlines())
    if cached in {normalized, normalized + "\n"}:
        return True
    # Older source snapshots normalize bytes as UTF-8 even when the file has a
    # UTF-16/32 BOM. Accept that exact raw-byte-derived cache, but index only
    # the correctly decoded live text above.
    if raw.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00", b"\xfe\xff", b"\xff\xfe", b"\xef\xbb\xbf")):
        legacy_utf8 = "\n".join(raw.decode("utf-8", errors="replace").splitlines())
        return cached in {legacy_utf8, legacy_utf8 + "\n"}
    return False
