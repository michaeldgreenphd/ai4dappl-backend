"""Scan the repo for API keys and for obvious PHI patterns.

Runs in pre-commit and in CI. It uses only the standard library, so it runs
without the project's dependencies installed.

Usage: python scripts/check_secrets_phi.py [paths...]
With no paths it scans every file that git tracks or would track.

A line that must contain a matching value (a test value for the PHI check, for
example) can carry the marker `scan: allow`. Whole files that exist to hold
such values are listed in ALLOWED_FILES. Keep both to a minimum.
"""

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SECRET_PATTERNS = {
    "Anthropic API key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "OpenAI API key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    "Private key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "Hard-coded credential": re.compile(
        r"""(?i)\b(?:api[_-]?key|secret|token|passwd|password)\b\s*[:=]\s*["'][A-Za-z0-9_\-+/=]{24,}["']"""
    ),
}

PHI_PATTERNS = {
    "Social Security number": re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
    "Record number": re.compile(r"(?i)\b(?:MRN|medical record (?:number|no\.?))\s*[:#]?\s*\d{5,}"),
    "Date of birth": re.compile(
        r"(?i)\b(?:DOB|date of birth|born on)\s*[:\-]?\s*\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    ),
    "Phone number": re.compile(
        r"(?<![\d\-])\(?\b[2-9]\d{2}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b(?![\d\-])"
    ),
    "Email address": re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
}

# Values that look like PHI but are public or reserved for examples.
ALLOWED_VALUES = [
    re.compile(r"\b555[\s.\-]01\d{2}\b"),  # reserved fictional phone numbers
    re.compile(r"1?-?800-222-1222"),  # Poison Control
    re.compile(r"@(?:[A-Za-z0-9\-]+\.)*example\.(?:com|org|net)\b"),
    re.compile(r"noreply@anthropic\.com"),
    re.compile(r"@users\.noreply\.github\.com"),
]

# Files that exist to hold synthetic values for testing the PHI check.
ALLOWED_FILES = {
    "tests/test_phi.py",
    "tests/test_uploads.py",
    "tests/test_scan_script.py",
}

SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf", ".lock", ".db"}
SKIP_NAMES = {"uv.lock", "package-lock.json"}
ALLOW_MARKER = "scan: allow"


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [REPO_ROOT / line for line in result.stdout.splitlines() if line]


def is_allowed(value: str) -> bool:
    return any(pattern.search(value) for pattern in ALLOWED_VALUES)


def scan_text(text: str, *, check_phi: bool = True) -> list[tuple[int, str, str]]:
    """Return (line number, kind, matched text) for every finding."""
    findings: list[tuple[int, str, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        for kind, pattern in SECRET_PATTERNS.items():
            for match in pattern.finditer(line):
                findings.append((number, kind, match.group(0)))
        if not check_phi:
            continue
        for kind, pattern in PHI_PATTERNS.items():
            for match in pattern.finditer(line):
                # Check the value with a little context, so that "1-800-..." is recognized.
                context = line[max(0, match.start() - 6) : match.end() + 2]
                if not is_allowed(match.group(0)) and not is_allowed(context):
                    findings.append((number, kind, match.group(0)))
    return findings


def redact(value: str) -> str:
    return value[:4] + "..." if len(value) > 8 else "..."


def main() -> None:
    paths = [Path(arg).resolve() for arg in sys.argv[1:]] or tracked_files()
    failures = 0
    for path in paths:
        if not path.is_file() or path.suffix in SKIP_SUFFIXES or path.name in SKIP_NAMES:
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, kind, value in scan_text(text, check_phi=relative not in ALLOWED_FILES):
            failures += 1
            # Print only the start of the value, so that the log does not repeat a secret.
            print(f"{relative}:{number}: {kind}: {redact(value)}")
    if failures:
        print(
            f"\n{failures} finding(s). Remove the value, or if it is a synthetic test value, "
            f"use a reserved example value or mark the line with `{ALLOW_MARKER}`.",
            file=sys.stderr,
        )
        sys.exit(1)
    print("No keys or PHI patterns found.")


if __name__ == "__main__":
    main()
