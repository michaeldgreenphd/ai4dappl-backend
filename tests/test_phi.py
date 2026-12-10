"""Tests for the PHI check. Every value here is synthetic and uses a reserved
range where one exists: 555-01xx phone numbers, example.com addresses, and
Social Security numbers that start with 9, which are never issued."""

import itertools

import pytest

from app.uploads.phi import KIND_LABELS, REDACTION_MARKERS, find_phi, redact_all

POISON_CONTROL = "1-800-222-1222"


def kinds(text: str, **kwargs: object) -> list[tuple[str, str]]:
    return [(finding.kind, finding.text) for finding in find_phi(text, **kwargs)]  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("My name is Jordan Avery.", ("name", "Jordan Avery")),
        ("Dr. Okafor told me to rest.", ("name", "Okafor")),
        ("Mrs Alvarez-Reyes called.", ("name", "Alvarez-Reyes")),
        ("My daughter Maya has a fever.", ("name", "Maya")),
        ("my husband, Tomas, takes warfarin", ("name", "Tomas")),
        ("I asked Patricia Nguyen about it.", ("name", "Patricia Nguyen")),
        ("Thanks,\nRiley Stone", ("name", "Riley Stone")),
        ("DOB: 03/14/1962", ("date_of_birth", "03/14/1962")),
        ("I was born on March 14, 1962.", ("date_of_birth", "March 14, 1962")),
        ("date of birth 1962-03-14", ("date_of_birth", "1962-03-14")),
        ("Seen on 14 March 2024 for a cough.", ("date", "14 March 2024")),
        ("Call me at (415) 555-0134.", ("phone", "(415) 555-0134")),
        ("my cell is 415-555-0199", ("phone", "415-555-0199")),
        ("text +1 415.555.0102 after five", ("phone", "+1 415.555.0102")),
        ("phone 4155550142", ("phone", "4155550142")),
        ("You can reach me at 555-0142 after work.", ("phone", "555-0142")),
        ("My number is 555 0177.", ("phone", "555 0177")),
        ("Write to pat.lee@example.com please.", ("email", "pat.lee@example.com")),
        ("I live at 42 Maple Street, Apt 3B.", ("address", "42 Maple Street, Apt 3B")),
        ("The clinic is at 1200 N. Harbor Blvd.", ("address", "1200 N. Harbor Blvd.")),
        ("Send it to PO Box 771.", ("address", "PO Box 771")),
        ("Springfield, IL 62704", ("address", "IL 62704")),
        ("MRN: 00123456", ("record_number", "00123456")),
        ("medical record number 77-4411-A", ("record_number", "77-4411-A")),
        ("My member ID is XJ4400912.", ("record_number", "XJ4400912")),
        ("SSN 900-12-3456", ("ssn", "900-12-3456")),
        ("social security number: 900123456", ("ssn", "900123456")),
    ],
)
def test_each_kind_is_found(text: str, expected: tuple[str, str]) -> None:
    assert expected in kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "I take 500 mg of metformin twice a day and my blood pressure was 140/90.",
        "My blood sugar was 126 this morning. I am 45 years old.",
        "The answer told me to take 2 tablets every 6 hours for 3 days.",
        "I started the tablets in March and stopped in May.",
        "Is it safe to take ibuprofen with lisinopril? The doctor said yes.",
        "If this is an emergency, call 911 or 988.",
        "My temperature was 101.5 and my pulse was 110.",
        "The label says to take 500-1000 mg, and my doctor said to call if it gets worse.",
    ],
)
def test_ordinary_health_text_has_no_findings(text: str) -> None:
    assert kinds(text) == []


def test_public_emergency_number_is_allowed_only_when_listed() -> None:
    text = f"Call Poison Control at {POISON_CONTROL}."
    assert kinds(text, allowed_values=[POISON_CONTROL]) == []
    assert [kind for kind, _ in kinds(text)] == ["phone"]
    # A different number in the same sentence is still found.
    other = "Call Poison Control at 1-415-555-0111."
    assert [kind for kind, _ in kinds(other, allowed_values=[POISON_CONTROL])] == ["phone"]


def test_findings_are_ordered_and_do_not_overlap() -> None:
    text = (
        "My name is Jordan Avery, DOB 03/14/1962, phone (415) 555-0134, "
        "email jordan.avery@example.com, MRN 00123456."
    )
    findings = find_phi(text)
    assert [finding.kind for finding in findings] == [
        "name",
        "date_of_birth",
        "phone",
        "email",
        "record_number",
    ]
    for earlier, later in itertools.pairwise(findings):
        assert earlier.end <= later.start
    for finding in findings:
        assert text[finding.start : finding.end] == finding.text


def test_a_date_of_birth_is_reported_once_not_also_as_a_date() -> None:
    assert kinds("DOB 03/14/1962") == [("date_of_birth", "03/14/1962")]


def test_redaction_removes_every_finding() -> None:
    text = (
        "My name is Jordan Avery and I live at 42 Maple Street. "
        "Call (415) 555-0134 or write to jordan.avery@example.com. SSN 900-12-3456."
    )
    redacted = redact_all(text)
    assert find_phi(redacted) == []
    assert "Jordan" not in redacted
    assert "555-0134" not in redacted
    assert "[REDACTED NAME]" in redacted
    assert "[REDACTED PHONE]" in redacted
    assert "[REDACTED EMAIL]" in redacted
    assert "[REDACTED ADDRESS]" in redacted
    assert "[REDACTED SSN]" in redacted


def test_redaction_markers_are_not_findings() -> None:
    assert find_phi(" ".join(REDACTION_MARKERS.values())) == []


def test_every_kind_has_a_label_and_a_marker() -> None:
    assert set(KIND_LABELS) == set(REDACTION_MARKERS)
    assert {"name", "date_of_birth", "phone", "email", "address", "record_number", "ssn"} <= set(
        KIND_LABELS
    )


def test_known_limit_lowercase_name_is_missed() -> None:
    # The check finds a name only when it is capitalized. This test records the limit.
    assert kinds("my name is jordan") == []
