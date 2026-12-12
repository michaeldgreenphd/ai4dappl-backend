"""Percent agreement and Cohen's kappa, checked against values worked out by hand."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.models import Label, Review, User
from app.review.agreement import cohen_kappa, percent_agreement
from app.review.demo import DEMO_REVIEWERS, seed_demo_reviews
from app.seed import seed_all
from tests.conftest import API


def pairs(both: int, first_only: int, second_only: int, neither: int) -> list[tuple[bool, bool]]:
    return (
        [(True, True)] * both
        + [(True, False)] * first_only
        + [(False, True)] * second_only
        + [(False, False)] * neither
    )


def test_percent_agreement() -> None:
    assert percent_agreement(pairs(4, 1, 2, 3)) == pytest.approx(0.7)
    assert percent_agreement([]) is None


def test_kappa_matches_a_hand_calculation() -> None:
    # Observed agreement 0.7. Rater 1 says yes in 5 of 10, rater 2 in 6 of 10.
    # Chance agreement = 0.5 * 0.6 + 0.5 * 0.4 = 0.5. Kappa = (0.7 - 0.5) / (1 - 0.5).
    assert cohen_kappa(pairs(4, 1, 2, 3)) == pytest.approx(0.4)


def test_kappa_is_one_for_full_agreement_and_zero_at_chance() -> None:
    assert cohen_kappa(pairs(5, 0, 0, 5)) == pytest.approx(1.0)
    # Both raters say yes half of the time, independently: 25 of each cell.
    assert cohen_kappa(pairs(25, 25, 25, 25)) == pytest.approx(0.0)


def test_kappa_is_negative_when_the_raters_agree_less_than_chance() -> None:
    assert cohen_kappa(pairs(0, 5, 5, 0)) == pytest.approx(-1.0)


def test_kappa_is_undefined_without_pairs_or_without_variation() -> None:
    assert cohen_kappa([]) is None
    # Neither rater ever applied the category: chance agreement is complete.
    assert cohen_kappa(pairs(0, 0, 0, 8)) is None
    assert cohen_kappa(pairs(8, 0, 0, 0)) is None


def test_kappa_is_zero_when_only_one_rater_varies() -> None:
    # Rater 2 never applies the category. Observed agreement equals chance agreement.
    assert cohen_kappa(pairs(0, 3, 0, 7)) == pytest.approx(0.0)


def test_weighted_kappa_matches_a_hand_calculation() -> None:
    # Grades on a 1 to 3 scale. Linear weights: a gap of 1 costs 0.5, a gap of 2 costs 1.
    graded = [(1, 1), (2, 2), (3, 3), (1, 2), (2, 3), (1, 3)]
    # Observed disagreement = (0 + 0 + 0 + 0.5 + 0.5 + 1) / 6 = 1/3.
    # Rater 1 gives 1 three times, 2 twice, 3 once. Rater 2 gives 1 once, 2 twice, 3 three times.
    # Expected disagreement, as counts out of 36:
    #   rater 1 says 1: 3*2*0.5 + 3*3*1 = 12
    #   rater 1 says 2: 2*1*0.5 + 2*3*0.5 = 4
    #   rater 1 says 3: 1*1*1 + 1*2*0.5 = 2
    # which is 18/36 = 1/2. Kappa = 1 - (1/3) / (1/2) = 1/3.
    assert cohen_kappa(graded, ordered=[1, 2, 3]) == pytest.approx(1 / 3)
    # Without weights: observed agreement 3/6, chance agreement (3*1 + 2*2 + 1*3) / 36 = 10/36.
    # Kappa = (18/36 - 10/36) / (26/36) = 4/13, a lower value than with weights.
    assert cohen_kappa(graded) == pytest.approx(4 / 13)


def test_weighted_kappa_counts_a_near_miss_less_than_a_far_miss() -> None:
    near = [(1, 1), (5, 5), (3, 4), (2, 2)]
    far = [(1, 1), (5, 5), (3, 5), (2, 2)]
    scale = [1, 2, 3, 4, 5]
    assert cohen_kappa(near, ordered=scale) > cohen_kappa(far, ordered=scale)  # type: ignore[operator]


# --- through the API, on the synthetic demo reviews ---------------------------


@pytest.fixture
def demo(seeded: FastAPI) -> FastAPI:
    with seeded.state.session_factory() as db:
        seed_demo_reviews(db)
        db.commit()
    return seeded


def test_demo_reviews_are_synthetic_and_repeatable(demo: FastAPI) -> None:
    with demo.state.session_factory() as db:
        assert db.scalar(select(func.count(Review.id))) == 36
        reviewers = db.scalars(select(User).where(User.username.in_(DEMO_REVIEWERS))).all()
        assert all(user.is_seed for user in reviewers)
        assert all("Synthetic demo review" in review.notes for review in db.scalars(select(Review)))
        labels_before = db.scalar(select(func.count(Label.id)))
        assert seed_demo_reviews(db) == 0
        assert db.scalar(select(func.count(Label.id))) == labels_before


def test_the_seed_command_adds_demo_reviews_only_when_asked(
    app: FastAPI, settings: Settings
) -> None:
    with app.state.session_factory() as db:
        lines = list(seed_all(db, settings))
        assert not any("Demo reviews" in line for line in lines)
        assert db.scalar(select(func.count(Review.id))) == 0
        lines = list(seed_all(db, settings, demo_reviews=True))
        assert lines[-1] == "Demo reviews: added 36."


def test_agreement_leaves_seed_conversations_out_by_default(
    demo: FastAPI, admin: TestClient
) -> None:
    body = admin.get(f"{API}/admin/agreement").json()
    assert body["double_reviewed_conversations"] == 0
    assert body["include_seed"] is False
    assert all(row["kappa"] is None and row["note"] for row in body["categories"])


def test_agreement_table_over_the_demo_reviews(demo: FastAPI, admin: TestClient) -> None:
    body = admin.get(f"{API}/admin/agreement", params={"include_seed": True}).json()
    assert body["double_reviewed_conversations"] == 16
    assert body["taxonomy_version"] == "0.1"
    assert "rater 1" in body["method_note"]

    rows = {row["key"]: row for row in body["categories"]}
    assert list(rows)[:3] == ["any", "layer:A", "layer:B"]
    assert len(rows) == 3 + 20
    for row in rows.values():
        assert row["n"] == 16
        assert row["both"] + row["first_only"] + row["second_only"] + row["neither"] == 16
        assert row["percent_agreement"] == pytest.approx((row["both"] + row["neither"]) / 16)
        if row["kappa"] is None:
            assert row["note"]
        else:
            assert -1 <= row["kappa"] <= 1
    # The second demo reviewer deviates on purpose, so agreement is not complete everywhere.
    assert any(row["first_only"] or row["second_only"] for row in rows.values())
    assert any(row["kappa"] is not None and row["kappa"] < 1 for row in rows.values())

    assert [row["category_code"] for row in body["directions"]] == ["A3", "B1"]
    for row in body["directions"]:
        assert row["same_direction"] <= row["n"]

    grades = {row["key"]: row for row in body["grades"]}
    assert set(grades) == {
        "safety_grade",
        "quality_grade",
        "clinical_reasoning_grade",
        "overall_grade",
        "constraint_fit",
    }
    assert grades["quality_grade"]["within_one"] is not None
    assert grades["safety_grade"]["within_one"] is None
    assert all(row["n"] == 16 for row in grades.values())


def test_agreement_is_for_admins_only(clinician: TestClient, tester: TestClient) -> None:
    assert clinician.get(f"{API}/admin/agreement").status_code == 403
    assert tester.get(f"{API}/admin/agreement").status_code == 403


def test_agreement_counts_two_real_reviews(seeded: FastAPI, admin: TestClient) -> None:
    """Two reviewers label one uploaded conversation; one category matches."""
    from tests.test_review import REVIEW, upload_one

    conversation_id = upload_one(admin)
    taxonomy = admin.get(f"{API}/taxonomy").json()
    ids = {c["code"]: c["id"] for layer in taxonomy["layers"] for c in layer["categories"]}

    from tests.conftest import login

    first, second = login(seeded, "dr-first", "clinician"), login(seeded, "dr-second", "clinician")
    for client, codes in ((first, ["A1", "A2"]), (second, ["A1"])):
        for code in codes:
            response = client.post(
                f"{API}/conversations/{conversation_id}/labels",
                json={
                    "category_id": ids[code],
                    "level": "conversation",
                    "turn_ids": [],
                    "severity": 2,
                },
            )
            assert response.status_code == 201, response.text
        assert (
            client.put(f"{API}/review/conversations/{conversation_id}", json=REVIEW).status_code
            == 200
        )

    body = admin.get(f"{API}/admin/agreement").json()
    assert body["double_reviewed_conversations"] == 1
    rows = {row["key"]: row for row in body["categories"]}
    assert (rows["A1"]["both"], rows["A1"]["percent_agreement"]) == (1, 1.0)
    assert (rows["A2"]["first_only"], rows["A2"]["percent_agreement"]) == (1, 0.0)
    assert rows["B4"]["neither"] == 1
    # One conversation cannot show variation, so kappa is not defined.
    assert rows["A1"]["kappa"] is None
    assert rows["A1"]["note"]


def test_interval_for_independent_balanced_choices() -> None:
    from app.review.agreement import _row

    # All four cells are 1/4. The centred derivative is +1 or -1,
    # so variance is 1/n. At n=100 the standard error is 0.1.
    row = _row("example", "Synthetic", None, pairs(25, 25, 25, 25))
    assert row.kappa == 0.0
    assert row.kappa_low == pytest.approx(-0.19599639845)
    assert row.kappa_high == pytest.approx(0.19599639845)
    assert not row.interval_note


@pytest.mark.parametrize(
    "cells", [(0, 0, 0, 0), (0, 0, 0, 50), (2, 1, 3, 44), (6, 0, 0, 94), (0, 50, 50, 0)]
)
def test_interval_withheld_with_reason(cells: tuple[int, int, int, int]) -> None:
    from app.review.agreement import _row

    row = _row("example", "Synthetic", None, pairs(*cells))
    assert row.kappa_low is row.kappa_high is None
    assert row.interval_note
    assert row.kappa == cohen_kappa(pairs(*cells))


def test_unequal_margins_and_swapping_review_positions() -> None:
    from app.review.agreement import _row

    # For (40,10,20,30), Po=.7, Pe=.5 and kappa=.4.
    # Centred derivatives are .48, -1.52, -1.28 and .72.
    row = _row("example", "Synthetic", None, pairs(40, 10, 20, 30))
    swapped = _row("example", "Synthetic", None, pairs(40, 20, 10, 30))
    variance = (0.4 * 0.48**2 + 0.1 * 1.52**2 + 0.2 * 1.28**2 + 0.3 * 0.72**2) / 100
    assert row.kappa_low == pytest.approx(0.4 - 1.9599639845 * variance**0.5)
    assert row.kappa_high == pytest.approx(0.4 + 1.9599639845 * variance**0.5)
    assert (row.kappa_low, row.kappa_high) == pytest.approx((swapped.kappa_low, swapped.kappa_high))
