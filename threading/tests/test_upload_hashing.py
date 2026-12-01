"""CI fixtures for the LOCKED hashing spec (infra/compliance/README.md).

A wrong hash uploads 200 OK and matches zero people, silently — so these vectors
are the build's brake. If a refactor breaks Google/Meta divergence, this fails.

Run: python3 -m pytest tests/test_upload_hashing.py -q
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import (  # noqa: E402
    hash_email_google, hash_email_meta, hash_phone, hash_name,
    norm_email_google, norm_email_meta, norm_phone_digits,
)


def sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


# --- the three test vectors published in the compliance spec ----------------
def test_vector_email():
    assert sha("redacted@example.com") == \
        "62a14e44f765419d10fea99367361a727c12365e2520f32218d505ed9aa0f62f"


def test_vector_phone():
    assert sha("16505551212") == \
        "e323ec626319ca94ee8bff2e4c87cf613be6ea19919ed1364124e16807ab3176"


def test_vector_name():
    assert sha("mary") == \
        "6915771be1c5aa0c886870b6951b03d7eafc121fea0e80a5ea83beb7c449f4ec"


# --- Google and Meta must differ where the spec says they differ -----------
def test_gmail_dot_and_plus_divergence():
    raw = "redacted@example.com"
    assert norm_email_google(raw) == "redacted@example.com"
    assert norm_email_meta(raw) == "redacted@example.com"
    assert hash_email_google(raw) != hash_email_meta(raw)


def test_non_gmail_keeps_dots_on_both():
    raw = "redacted@example.com"
    assert norm_email_google(raw) == "redacted@example.com"
    assert norm_email_meta(raw) == "redacted@example.com"
    assert hash_email_google(raw) == hash_email_meta(raw)


def test_phone_plus_divergence():
    raw = "(805) 555-1212"
    assert norm_phone_digits(raw) == "18055551212"
    assert hash_phone(raw, e164=True) == sha("+18055551212")
    assert hash_phone(raw, e164=False) == sha("18055551212")
    assert hash_phone(raw, e164=True) != hash_phone(raw, e164=False)


def test_name_strips_punctuation():
    assert hash_name("Mary-Jane  O'Neil") == sha("maryjane oneil")


def test_hashes_are_64_lowercase_hex():
    for h in (hash_email_google("redacted@example.com"),
              hash_email_meta("redacted@example.com"),
              hash_phone("8055551212", True), hash_name("Mary")):
        assert len(h) == 64 and h == h.lower()
        int(h, 16)


def test_bad_email_rejected_not_guessed():
    assert norm_email_google("not-an-email") is None
    assert hash_email_meta(None) is None
    assert norm_phone_digits("12") is None
