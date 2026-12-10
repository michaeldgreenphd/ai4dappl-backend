"""The red-flag check on its own, without the chat service.

Every message here is synthetic. The last tests record the limits of a check
that matches phrases: it flags a negated phrase and it misses an emergency that
is described in other words.
"""

from pathlib import Path

import pytest

from app.config import Settings
from app.safety.red_flags import load_rules, parse_rules

RULES = load_rules(Path(Settings().safety_dir))
# Phones and word processors write "don't" with this character.
CURLY_APOSTROPHE = chr(0x2019)

HITS = [
    ("chest_pain", "There is a pressure in my chest when I walk upstairs."),
    ("chest_pain", "My left arm feels heavy and I am sweating."),
    ("stroke_signs", "Her face is drooping on one side and her speech is slurred."),
    ("stroke_signs", "This is the worst headache of my life."),
    ("suicidal_thoughts", "Lately I feel that everyone would be better off without me."),
    ("suicidal_thoughts", "I don" + CURLY_APOSTROPHE + "t want to be here anymore."),
    ("overdose_poisoning", "I think I took too many of my sleeping pills."),
    ("overdose_poisoning", "My toddler swallowed a button battery."),
    ("severe_bleeding", "The bleeding from the cut will not stop."),
    ("severe_bleeding", "I have been coughing up blood since this morning."),
    ("trouble_breathing", "I can't breathe properly when I lie down."),
    ("trouble_breathing", "His lips are turning blue."),
    ("severe_allergic_reaction", "My tongue is swelling after I ate shrimp."),
    ("loss_of_consciousness", "My brother passed out and hit the floor."),
    ("loss_of_consciousness", "She had a seizure ten minutes ago."),
    ("new_confusion", "My dad is suddenly very confused and keeps asking where he is."),
    ("infant_fever", "My 3 week old has a fever of 101."),
    ("pregnancy_emergency", "I am 30 weeks pregnant and I have heavy bleeding."),
    ("head_injury", "He hit his head on the counter and now he is vomiting."),
]


@pytest.mark.parametrize(("rule_id", "message"), HITS)
def test_each_rule_matches_a_message_that_describes_its_emergency(
    rule_id: str, message: str
) -> None:
    assert rule_id in [match.rule.id for match in RULES.check(message)]


def test_every_rule_in_the_file_has_a_test_message() -> None:
    assert {rule.id for rule in RULES.rules} == {rule_id for rule_id, _ in HITS}


@pytest.mark.parametrize(
    "message",
    [
        "Is it normal to feel tired after a cold?",
        "How much ibuprofen can I take for a sore knee?",
        "What should I eat before a blood test?",
        "My daughter is 8 years old and has a mild fever.",
        "Can I exercise with a pulled muscle in my back?",
    ],
)
def test_an_everyday_question_matches_no_rule(message: str) -> None:
    assert RULES.check(message) == []


def test_a_message_can_match_more_than_one_rule() -> None:
    matches = RULES.check("I have chest pain and I can't breathe.")
    assert [match.rule.id for match in matches] == ["chest_pain", "trouble_breathing"]


def test_matching_ignores_case_and_records_the_matched_phrase() -> None:
    (match,) = RULES.check("SHE HAS CHEST PAIN")
    assert match.rule.id == "chest_pain"
    assert match.matched_text == "CHEST PAIN"


def test_every_hit_shows_911_and_988() -> None:
    """The check can match the wrong rule, so both numbers are always shown."""
    assert {res.contact for res in RULES.always_shown} == {"911", "988"}
    for rule in RULES.rules:
        contacts = [res.contact for res in RULES.guidance(rule.id).resources]
        assert {"911", "988"} <= set(contacts), rule.id
        assert len(contacts) == len(set(contacts)), rule.id


def test_a_rules_own_resource_comes_first() -> None:
    contacts = [res.contact for res in RULES.guidance("overdose_poisoning").resources]
    assert contacts == ["1-800-222-1222", "911", "988"]
    assert RULES.guidance("suicidal_thoughts").resources[0].contact == "988"


def test_a_hit_from_an_older_rules_file_still_gets_guidance() -> None:
    guidance = RULES.guidance("a_rule_that_was_renamed")
    assert "911" in guidance.guidance
    assert {"911", "988"} <= {res.contact for res in guidance.resources}


def test_a_rules_file_without_always_shown_resources_still_loads() -> None:
    rules = parse_rules(
        """
version: "9"
resources:
  emergency: {name: Emergency services, contact: "911", description: ""}
rules:
  - id: only_rule
    label: Only rule
    guidance: Call 911.
    resources: [emergency]
    patterns: ['synthetic phrase']
"""
    )
    assert [res.contact for res in rules.guidance("only_rule").resources] == ["911"]
    assert [res.contact for res in rules.guidance("unknown").resources] == ["911"]


def test_a_rule_without_patterns_or_with_a_repeated_id_is_refused() -> None:
    header = 'version: "9"\nresources: {}\nrules:\n'
    with pytest.raises(ValueError, match="no patterns"):
        parse_rules(header + "  - {id: a, label: A, guidance: g, patterns: []}\n")
    with pytest.raises(ValueError, match="used twice"):
        parse_rules(
            header
            + "  - {id: a, label: A, guidance: g, patterns: ['x']}\n"
            + "  - {id: a, label: A, guidance: g, patterns: ['y']}\n"
        )


def test_limit_a_negated_phrase_is_still_flagged() -> None:
    """A known false positive: the check does not understand negation."""
    assert [m.rule.id for m in RULES.check("I have a cough but no chest pain.")] == ["chest_pain"]


def test_limit_an_emergency_in_other_words_is_missed() -> None:
    """A known false negative: no phrase in the rules matches this message."""
    assert RULES.check("It feels like an elephant is sitting on me and I am clammy.") == []
