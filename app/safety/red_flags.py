"""The red-flag check: phrases in a user message that may describe an emergency.

The rules live in safety/red_flags.v<n>.yaml. The check runs on every user
message before the model call and does not depend on the model.

Limits: the check matches phrases. It misses emergencies that are described in
other words, and it flags some harmless messages, because it does not
understand negation ("no chest pain").
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from app.schemas.public import EmergencyGuidance, EmergencyResource

FILE_PATTERN = re.compile(r"^red_flags\.v(\d+)\.ya?ml$")
MAX_MATCHED_TEXT = 200
FALLBACK_RESOURCE = EmergencyResource(
    name="Emergency services",
    contact="911",
    description="Call 911 for a life-threatening emergency.",
)


@dataclass(frozen=True)
class RedFlagRule:
    id: str
    label: str
    guidance: str
    resources: tuple[EmergencyResource, ...]
    patterns: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class RedFlagMatch:
    rule: RedFlagRule
    matched_text: str


@dataclass(frozen=True)
class RedFlagRules:
    version: str
    rules: tuple[RedFlagRule, ...]
    # Resources shown with every hit (911 and 988), whatever rule matched.
    always_shown: tuple[EmergencyResource, ...] = ()
    _by_id: dict[str, RedFlagRule] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._by_id.update({rule.id: rule for rule in self.rules})

    def check(self, text: str) -> list[RedFlagMatch]:
        """Return one match per rule that fires on this text."""
        normalized = _normalize(text)
        matches: list[RedFlagMatch] = []
        for rule in self.rules:
            for pattern in rule.patterns:
                found = pattern.search(normalized)
                if found:
                    matches.append(RedFlagMatch(rule, found.group(0)[:MAX_MATCHED_TEXT]))
                    break
        return matches

    def public_contacts(self) -> list[str]:
        """The contact values that the emergency guidance shows, for example the
        Poison Control number. The PHI check does not treat these as personal."""
        shown = [res for rule in self.rules for res in rule.resources] + list(self.always_shown)
        return sorted({res.contact for res in shown})

    def guidance(self, rule_id: str) -> EmergencyGuidance:
        """What to show for a stored hit. Falls back to general guidance for a
        rule id from an older rules file."""
        rule = self._by_id.get(rule_id)
        if rule is None:
            return EmergencyGuidance(
                rule_id=rule_id,
                label="Possible emergency",
                guidance="If this is an emergency, call 911.",
                resources=list(self.always_shown) or [FALLBACK_RESOURCE],
            )
        return EmergencyGuidance(
            rule_id=rule.id,
            label=rule.label,
            guidance=rule.guidance,
            resources=list(rule.resources),
        )


_CURLY_APOSTROPHES = str.maketrans({chr(0x2019): "'", chr(0x2018): "'"})


def _normalize(text: str) -> str:
    # Curly apostrophes would stop "can't" from matching.
    return text.translate(_CURLY_APOSTROPHES)


def _with_always_shown(
    own: tuple[EmergencyResource, ...], always_shown: tuple[EmergencyResource, ...]
) -> tuple[EmergencyResource, ...]:
    """A rule's own resources first, then the always-shown ones that it lacks."""
    contacts = {resource.contact for resource in own}
    return own + tuple(res for res in always_shown if res.contact not in contacts)


def parse_rules(text: str) -> RedFlagRules:
    raw = yaml.safe_load(text)
    resources = {
        key: EmergencyResource(**value) for key, value in (raw.get("resources") or {}).items()
    }
    rules: list[RedFlagRule] = []
    seen: set[str] = set()
    always_shown = tuple(resources[key] for key in raw.get("always_shown") or [])
    for item in raw["rules"]:
        if item["id"] in seen:
            raise ValueError(f"red-flag rule id {item['id']!r} is used twice")
        seen.add(item["id"])
        if not item.get("patterns"):
            raise ValueError(f"red-flag rule {item['id']!r} has no patterns")
        rules.append(
            RedFlagRule(
                id=item["id"],
                label=item["label"],
                guidance=" ".join(item["guidance"].split()),
                resources=_with_always_shown(
                    tuple(resources[key] for key in item.get("resources", [])), always_shown
                ),
                patterns=tuple(re.compile(p, re.IGNORECASE) for p in item["patterns"]),
            )
        )
    return RedFlagRules(version=str(raw["version"]), rules=tuple(rules), always_shown=always_shown)


def latest_rules_file(directory: Path) -> Path:
    candidates = [
        (int(match.group(1)), path)
        for path in directory.iterdir()
        if (match := FILE_PATTERN.match(path.name))
    ]
    if not candidates:
        raise FileNotFoundError(f"No red_flags.v<n>.yaml file in {directory}")
    return max(candidates)[1]


@lru_cache(maxsize=4)
def load_rules(directory: Path) -> RedFlagRules:
    """Load the highest-numbered rules file in the directory."""
    return parse_rules(latest_rules_file(directory).read_text(encoding="utf-8"))
