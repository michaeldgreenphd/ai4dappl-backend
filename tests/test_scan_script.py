"""Tests for the repo scan. The values are built at run time or use reserved
ranges, so that this file itself passes the scan."""

from scripts.check_secrets_phi import scan_text


def kinds(text: str, **kwargs: bool) -> list[str]:
    return [kind for _, kind, _ in scan_text(text, **kwargs)]


def test_finds_key_patterns() -> None:
    anthropic_key = "-".join(["sk", "ant", "x" * 40])
    aws_key = "AKIA" + "A" * 16
    assert "Anthropic API key" in kinds(f"ANTHROPIC_API_KEY={anthropic_key}")
    assert "AWS access key" in kinds(f"aws = {aws_key}")
    assert "Private key" in kinds("-----BEGIN " + "RSA PRIVATE KEY-----")


def test_finds_obvious_phi_patterns() -> None:
    phone = "-".join(["415", "867", "5309"])
    ssn = "-".join(["123", "45", "6789"])
    email = "someone" + "@" + "hospital.org"
    found = kinds(f"call {phone}\nssn {ssn}\nwrite {email}\nMRN: 0012345\nDOB: 3/14/1962")
    assert found == [
        "Phone number",
        "Social Security number",
        "Email address",
        "Record number",
        "Date of birth",
    ]


def test_reserved_and_public_values_pass() -> None:
    text = "call 415-555-0134, write pat@example.com, Poison Control 1-800-222-1222"
    assert kinds(text) == []


def test_allow_marker_and_key_only_mode() -> None:
    phone = "-".join(["415", "867", "5309"])
    assert kinds(f"call {phone}  # scan: allow") == []
    assert kinds(f"call {phone}", check_phi=False) == []
