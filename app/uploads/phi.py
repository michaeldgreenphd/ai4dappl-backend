"""The PHI check: look for personal identifiers in uploaded text.

The check looks for names, dates of birth and other full dates, phone numbers,
email addresses, street addresses, record numbers and Social Security numbers.
The save route runs it on the text that it receives, and a finding blocks the
save until the uploader redacts the text or confirms that the text is synthetic
or de-identified.

Limits: the check matches patterns. It finds a name only next to a cue (a
title, "my name is", a family word) or when a common given name is followed by
a capitalized word, so it misses many names. It does not find rare formats,
identifiers in other languages, or details that identify a person only in
combination. It also flags text that is not PHI, for example a clinician's
name in a published guideline. A clean result does not show that the text is
de-identified.

Hard rule: do not remove a kind or narrow a pattern without written approval
from the researchers (AGENTS.md, hard rule 3). Adding a pattern is fine.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

KIND_LABELS = {
    "ssn": "Social Security number",
    "record_number": "Record number",
    "email": "Email address",
    "phone": "Phone number",
    "date_of_birth": "Date of birth",
    "date": "Full date",
    "address": "Street address",
    "name": "Name",
}

REDACTION_MARKERS = {
    "ssn": "[REDACTED SSN]",
    "record_number": "[REDACTED RECORD NUMBER]",
    "email": "[REDACTED EMAIL]",
    "phone": "[REDACTED PHONE]",
    "date_of_birth": "[REDACTED DATE OF BIRTH]",
    "date": "[REDACTED DATE]",
    "address": "[REDACTED ADDRESS]",
    "name": "[REDACTED NAME]",
}


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    text: str

    @property
    def label(self) -> str:
        return KIND_LABELS[self.kind]


_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
# A full date: day, month and year.
_DATE = (
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.](?:\d{4}|\d{2})"
    r"|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}"
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH},?\s+\d{{4}})"
)
_NAME_WORD = r"[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?"
_FULL_NAME = rf"{_NAME_WORD}(?:\s+(?:[A-Z]\.\s+)?{_NAME_WORD}){{0,2}}"
_STREET_SUFFIX = (
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Court|Ct|Way|Place|Pl|"
    r"Terrace|Ter|Circle|Cir|Highway|Hwy|Parkway|Pkwy|Trail|Trl|Square|Sq|Drive)"
)
_FAMILY_WORD = (
    r"(?:husband|wife|son|daughter|mother|father|mom|mum|dad|brother|sister|partner|"
    r"boyfriend|girlfriend|fianc[eé]e?|grandmother|grandfather|grandma|grandpa|aunt|uncle|"
    r"cousin|niece|nephew|friend|roommate|neighbou?r|boss|coworker|colleague|doctor|"
    r"physician|pediatrician|cardiologist|therapist|psychiatrist|surgeon|dentist|nurse|"
    r"pharmacist|caregiver|baby|child|kid|toddler|patient)"
)
# Common given names. A given name followed by a capitalized word counts as a name.
_GIVEN_NAMES = (
    "Aaron|Abigail|Adam|Adrian|Aisha|Alan|Albert|Alejandro|Alex|Alexander|Alexandra|Alexis|"
    "Alice|Alicia|Allison|Amanda|Amber|Amy|Ana|Andrea|Andrew|Angela|Anita|Ann|Anna|Anne|"
    "Anthony|Antonio|Arthur|Ashley|Austin|Barbara|Benjamin|Beth|Betty|Beverly|Brandon|"
    "Brenda|Brian|Brittany|Bruce|Bryan|Carl|Carlos|Carmen|Carol|Carolyn|Catherine|Charles|"
    "Charlotte|Cheryl|Chris|Christian|Christina|Christine|Christopher|Cindy|Claire|Cynthia|"
    "Daniel|Danielle|David|Deborah|Debra|Denise|Dennis|Diana|Diane|Diego|Donald|Donna|"
    "Doris|Dorothy|Douglas|Dylan|Edward|Elena|Elizabeth|Ellen|Emily|Emma|Eric|Ethan|Eugene|"
    "Evelyn|Fatima|Frances|Francisco|Frank|Gabriel|Gary|George|Gerald|Gloria|Gregory|"
    "Hannah|Harold|Heather|Helen|Henry|Isabella|Jack|Jacob|Jacqueline|James|Jamie|Janet|"
    "Janice|Jason|Jean|Jeffrey|Jennifer|Jeremy|Jerry|Jesse|Jessica|Joan|Joe|John|Jonathan|"
    "Jordan|Jorge|Jose|Joseph|Joshua|Joyce|Juan|Judith|Judy|Julia|Julie|Justin|Karen|"
    "Katherine|Kathleen|Kathryn|Kayla|Keith|Kelly|Kenneth|Kevin|Kimberly|Kyle|Larry|Laura|"
    "Lauren|Lawrence|Linda|Lisa|Logan|Louis|Lucas|Luis|Madison|Margaret|Maria|Marie|"
    "Marilyn|Martha|Mary|Mason|Matthew|Megan|Melissa|Michael|Michelle|Miguel|Mohammed|"
    "Nancy|Natalie|Nathan|Nicholas|Nicole|Noah|Olivia|Pamela|Patricia|Patrick|Paul|Pedro|"
    "Peter|Philip|Priya|Rachel|Ralph|Raymond|Rebecca|Richard|Robert|Roger|Ronald|Roy|Russell|"
    "Ruth|Ryan|Samantha|Samuel|Sandra|Sara|Sarah|Scott|Sean|Sharon|Shirley|Sofia|Sophia|"
    "Stephanie|Stephen|Steven|Susan|Teresa|Terry|Theresa|Thomas|Timothy|Tyler|Victoria|"
    "Vincent|Virginia|Walter|Wayne|William|Zachary"
)

# Order matters: when two findings overlap, the earlier kind wins.
_PATTERNS: list[tuple[str, re.Pattern[str], int]] = [
    ("ssn", re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])"), 0),
    (
        "ssn",
        re.compile(
            r"(?i)\b(?:SSN|social security(?: number| no\.?| #)?)\s*(?:is|:|#)?\s*(\d{9})\b"
        ),
        1,
    ),
    (
        "record_number",
        re.compile(
            r"(?i)\b(?:MRN|medical record(?: number| no\.?| #)?|record (?:number|no\.?|#)|"
            r"chart (?:number|no\.?|#)|patient (?:id|number|no\.?|#)|member (?:id|number|no\.?|#)|"
            r"policy (?:number|no\.?|#)|account (?:number|no\.?|#)|insurance (?:id|number|no\.?|#))"
            r"\s*(?:is|:|#)?\s*#?\s*((?=[A-Z0-9\-]*\d)[A-Z0-9][A-Z0-9\-]{3,})"
        ),
        1,
    ),
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), 0),
    (
        "phone",
        re.compile(
            r"(?<![\w.\-/])(?:\+?1[\s.\-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.\-])\d{3}[\s.\-]\d{4}(?![\w\-])"
        ),
        0,
    ),
    (
        "phone",
        re.compile(
            r"(?i)\b(?:phone|cell|mobile|tel|telephone|call me at|text me at|reach me at|fax)"
            r"\s*(?:number|no\.?|#)?\s*(?:is|:)?\s*(\+?\d{10,11})\b"
        ),
        1,
    ),
    (
        # A local number without an area code, such as 555-0142. Seven digits
        # alone also match a dose range ("500-1000 mg"), so a cue is needed.
        "phone",
        re.compile(
            r"(?i)\b(?:phone|cell|mobile|tel|telephone|fax|my number|"
            r"(?:call|text|reach|contact|phone|ring)\s+(?:me|us|him|her|them)(?:\s+back)?"
            r"(?:\s+(?:at|on))?)"
            r"\s*(?:number|no\.?|#)?\s*(?:is|:)?\s*(\d{3}[\s.\-]\d{4})(?![\w\-])"
        ),
        1,
    ),
    (
        "date_of_birth",
        re.compile(
            r"(?i)\b(?:DOB|D\.O\.B\.?|date of birth|birth ?date|birthday|born(?: on)?)"
            rf"\s*(?:is|was|:|-)?\s*({_DATE})"
        ),
        1,
    ),
    ("date", re.compile(rf"(?<![\w/.\-])(?i:{_DATE})(?![\w/\-])"), 0),
    (
        "address",
        re.compile(
            rf"\b\d{{1,6}}[A-Za-z]?\s+(?:(?:[NSEW]|North|South|East|West)\.?\s+)?"
            rf"(?:[A-Z][A-Za-z']+\s+|\d{{1,3}}(?:st|nd|rd|th)\s+){{1,3}}{_STREET_SUFFIX}\b\.?"
            r"(?:,?\s+(?:Apt|Apartment|Unit|Suite|Ste|#)\.?\s*[A-Za-z0-9\-]+)?"
        ),
        0,
    ),
    # "Dr" as a street suffix, but not "5 mg Dr Lee": no capitalized word may follow.
    (
        "address",
        re.compile(r"\b\d{1,6}\s+(?:[A-Z][A-Za-z']+\s+){1,3}Dr\b\.?(?!\s+[A-Z])"),
        0,
    ),
    ("address", re.compile(r"(?i)\bP\.?\s?O\.?\s+Box\s+\d+\b"), 0),
    ("address", re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b"), 0),
    (
        "name",
        re.compile(rf"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\.?\s+({_FULL_NAME})"),
        1,
    ),
    (
        "name",
        re.compile(rf"\b(?:Doctor|Professor|Nurse|Sister|Father|Pastor|Rabbi)\s+({_FULL_NAME})"),
        1,
    ),
    (
        "name",
        re.compile(
            r"(?i:\bmy name is|\bmy name's|\bname is|\bname\s*:|\bi am called|\bi'm called|"
            r"\bthey call me|\bsigned\s*,?)"
            rf"\s+({_FULL_NAME})"
        ),
        1,
    ),
    (
        "name",
        re.compile(
            rf"(?i:\b(?:my|our|his|her|their)\s+(?:\w+\s+)?{_FAMILY_WORD})(?:,|\s+named|\s+called)?"
            rf"\s+({_FULL_NAME})"
        ),
        1,
    ),
    (
        "name",
        re.compile(
            r"(?im)\b(?:thanks|thank you|regards|best wishes|sincerely|cheers)\s*,?\s*\n\s*"
            rf"((?-i:{_FULL_NAME}))\s*$"
        ),
        1,
    ),
    ("name", re.compile(rf"\b(?:{_GIVEN_NAMES})\s+(?:[A-Z]\.\s+)?{_NAME_WORD}\b"), 0),
]

# Capitalized words that follow a cue but are not names.
_NOT_NAMES = {
    "I", "The", "A", "An", "It", "He", "She", "They", "We", "You", "My", "Is", "Was", "Has",
    "Had", "And", "But", "Who", "That", "This", "What", "When", "If", "So", "Then", "Also",
}  # fmt: skip


def find_phi(text: str, *, allowed_values: Iterable[str] = ()) -> list[Finding]:
    """Return the findings in the text, in order, without overlaps.

    allowed_values lists public values that are not personal, such as the Poison
    Control number that the emergency guidance shows.
    """
    allowed = {_digits_or_lower(value) for value in allowed_values}
    candidates: list[tuple[int, Finding]] = []
    for priority, (kind, pattern, group) in enumerate(_PATTERNS):
        for match in pattern.finditer(text):
            start, end = match.span(group)
            value = text[start:end]
            if not value.strip():
                continue
            if kind == "name":
                first_word = value.split()[0]
                if first_word in _NOT_NAMES:
                    continue
            if kind == "phone" and _digits_or_lower(value) in allowed:
                continue
            candidates.append((priority, Finding(kind, start, end, value)))

    # Keep the higher-priority finding when two overlap; then the longer one.
    candidates.sort(key=lambda item: (item[0], -(item[1].end - item[1].start), item[1].start))
    kept: list[Finding] = []
    for _, finding in candidates:
        if all(finding.end <= other.start or finding.start >= other.end for other in kept):
            kept.append(finding)
    return sorted(kept, key=lambda finding: finding.start)


def redact(text: str, findings: Iterable[Finding]) -> str:
    """Replace each finding with a marker such as [REDACTED NAME]."""
    out = text
    for finding in sorted(findings, key=lambda item: item.start, reverse=True):
        out = out[: finding.start] + REDACTION_MARKERS[finding.kind] + out[finding.end :]
    return out


def redact_all(text: str, *, allowed_values: Iterable[str] = ()) -> str:
    """Redact until the check finds nothing. A redaction can uncover a new match,
    so the check runs again on the result."""
    allowed = list(allowed_values)
    for _ in range(5):
        findings = find_phi(text, allowed_values=allowed)
        if not findings:
            break
        text = redact(text, findings)
    return text


def _digits_or_lower(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits or value.strip().lower()
