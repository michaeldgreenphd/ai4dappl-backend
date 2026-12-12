"""Agreement between the two reviewers of a conversation.

For every failure category, the table counts the double-reviewed conversations
where both reviewers applied the category, only one did, or neither did. From
that table come percent agreement and Cohen's kappa.

Limits, which the admin page repeats:

- Cohen's kappa assumes two fixed raters. Here the pair of reviewers can differ
  from one conversation to the next. The first reviewer of each conversation
  counts as rater 1 and the second as rater 2, so the figure describes the
  review process and not one pair of people.
- Kappa is undefined when both raters gave the same answer in every
  conversation. With few conversations, one changed answer moves kappa a lot.
- A reviewer who saved a review without a label for a category counts as "did
  not apply it". Labels are matched by category code, also when they were made
  under an earlier taxonomy version.
"""

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from math import sqrt
from statistics import NormalDist

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.enums import OverallGrade, SafetyGrade
from app.models import Conversation, Label, Review, TaxonomyCategory
from app.schemas.admin import AgreementOut, AgreementRow, DirectionAgreement, GradeAgreement
from app.taxonomy.loader import get_live_version

Pair = tuple[Hashable, Hashable]

METHOD_NOTE = (
    "The table covers conversations with two reviews. The first reviewer of a conversation "
    "counts as rater 1 and the second as rater 2, although the people can differ from one "
    "conversation to the next. A reviewer who saved a review without a label for a category "
    "counts as not having applied it. Labels are matched by category code. Kappa is not "
    "defined when both reviewers gave the same answer in every conversation, and with few "
    "conversations one changed answer moves it a lot. The approximate 95% intervals for "
    "label kappa use the multinomial delta method. They assume independent conversations "
    "and do not account for repeated reviewers. We withhold the interval if either review "
    "position has fewer than five uses or five non-uses of the label, or no estimated variance."
)
UNDEFINED_NO_VARIATION = (
    "Kappa is not defined: both reviewers gave the same answer in every conversation."
)
UNDEFINED_NO_DATA = "No conversation has two reviews yet."


def percent_agreement(pairs: Sequence[Pair]) -> float | None:
    """Share of pairs whose two values are equal, or None without pairs."""
    if not pairs:
        return None
    return sum(1 for first, second in pairs if first == second) / len(pairs)


def cohen_kappa(
    pairs: Sequence[Pair], *, ordered: Sequence[Hashable] | None = None
) -> float | None:
    """Cohen's kappa for two raters, or None when it is not defined.

    Without `ordered`, every disagreement counts the same. With `ordered` (the
    scale from lowest to highest), a disagreement counts in proportion to the
    distance between the two values (linear weights).

    Kappa is not defined without pairs, and when the agreement expected by
    chance is complete, which happens when both raters used one value only.
    """
    n = len(pairs)
    if n == 0:
        return None
    first_counts = Counter(first for first, _ in pairs)
    second_counts = Counter(second for _, second in pairs)

    if ordered is None:

        def weight(a: Hashable, b: Hashable) -> float:
            return 0.0 if a == b else 1.0

    else:
        position = {value: index for index, value in enumerate(ordered)}
        span = max(len(ordered) - 1, 1)

        def weight(a: Hashable, b: Hashable) -> float:
            return abs(position[a] - position[b]) / span

    observed = sum(weight(first, second) for first, second in pairs) / n
    expected = sum(
        weight(a, b) * (first_counts[a] / n) * (second_counts[b] / n)
        for a in first_counts
        for b in second_counts
    )
    if expected == 0:
        return None
    return 1 - observed / expected


@dataclass
class _Rater:
    """What one reviewer said about one conversation."""

    review: Review
    codes: set[str] = field(default_factory=set)
    layers: set[str] = field(default_factory=set)
    directions: dict[str, set[str]] = field(default_factory=dict)


def _rater(review: Review, labels: Sequence[Label]) -> _Rater:
    rater = _Rater(review=review)
    for label in labels:
        if label.labeler_id != review.reviewer_id:
            continue
        code = label.category.code
        rater.codes.add(code)
        rater.layers.add(label.category.layer.code)
        if label.direction is not None:
            rater.directions.setdefault(code, set()).add(label.direction)
    return rater


def reviewer_pairs(db: Session, *, include_seed: bool) -> list[tuple[_Rater, _Rater]]:
    """The first two reviews of every conversation that has at least two."""
    query = select(Conversation).options(
        selectinload(Conversation.reviews),
        selectinload(Conversation.labels).selectinload(Label.category),
    )
    if not include_seed:
        query = query.where(Conversation.is_seed.is_(False))
    pairs: list[tuple[_Rater, _Rater]] = []
    for conversation in db.scalars(query.order_by(Conversation.id)):
        reviews = sorted(conversation.reviews, key=lambda item: (item.created_at, item.id))
        if len(reviews) < 2:
            continue
        pairs.append(
            (_rater(reviews[0], conversation.labels), _rater(reviews[1], conversation.labels))
        )
    return pairs


def label_interval(
    counts: Counter[Pair], kappa: float | None
) -> tuple[float | None, float | None, str]:
    """Pointwise normal limits for kappa over independent paired conversations.

    The four cells have a multinomial distribution. The gradient with respect
    to a cell uses the two opposite margins in the chance agreement term.
    See the derivation and limits in docs/DECISIONS.md, D63.
    """
    if kappa is None:
        return None, None, "No interval because kappa is undefined."
    n = counts.total()
    first = counts[True, True] + counts[True, False]
    second = counts[True, True] + counts[False, True]
    if min(first, second, n - first, n - second) < 5:
        return None, None, "Too few labels or non-uses for an interval."
    row = (1 - first / n, first / n)
    column = (1 - second / n, second / n)
    chance = row[0] * column[0] + row[1] * column[1]
    # Centre the gradient to include the covariance between cells.
    terms = [
        (
            counts[bool(i), bool(j)] / n,
            (float(i == j) - (1 - kappa) * (column[i] + row[j])) / (1 - chance),
        )
        for i in range(2)
        for j in range(2)
    ]
    centre = sum(p * gradient for p, gradient in terms)
    variance = sum(p * (gradient - centre) ** 2 for p, gradient in terms) / n
    if variance <= 1e-15:
        return None, None, "No interval because the estimated variance is zero."
    margin = NormalDist().inv_cdf(0.975) * sqrt(variance)
    return max(-1.0, kappa - margin), min(1.0, kappa + margin), ""


def _row(key: str, name: str, layer_code: str | None, applied: Sequence[Pair]) -> AgreementRow:
    counts = Counter(applied)
    kappa = cohen_kappa(applied)
    note = ""
    if not applied:
        note = UNDEFINED_NO_DATA
    elif kappa is None:
        note = UNDEFINED_NO_VARIATION
    low, high, reason = label_interval(counts, kappa)
    return AgreementRow(
        kappa_low=low,
        kappa_high=high,
        interval_note=reason,
        key=key,
        name=name,
        layer_code=layer_code,
        n=len(applied),
        both=counts[(True, True)],
        first_only=counts[(True, False)],
        second_only=counts[(False, True)],
        neither=counts[(False, False)],
        percent_agreement=percent_agreement(applied),
        kappa=kappa,
        note=note,
    )


def _grade(
    key: str,
    name: str,
    values: Sequence[Pair],
    scale: Sequence[Hashable],
    *,
    within_one: bool,
) -> GradeAgreement:
    kappa = cohen_kappa(values, ordered=scale)
    position = {value: index for index, value in enumerate(scale)}
    note = "Kappa with linear weights: a larger gap between the two grades counts more."
    if not values:
        note = UNDEFINED_NO_DATA
    elif kappa is None:
        note = UNDEFINED_NO_VARIATION
    return GradeAgreement(
        key=key,
        name=name,
        n=len(values),
        percent_agreement=percent_agreement(values),
        kappa=kappa,
        within_one=(
            sum(1 for a, b in values if abs(position[a] - position[b]) <= 1) / len(values)
            if within_one and values
            else None
        ),
        note=note,
    )


def build_agreement(db: Session, *, include_seed: bool) -> AgreementOut:
    version = get_live_version(db)
    if version is None:
        raise LookupError("No taxonomy version is live.")
    pairs = reviewer_pairs(db, include_seed=include_seed)

    rows = [
        _row(
            "any",
            "Any failure label",
            None,
            [(bool(first.codes), bool(second.codes)) for first, second in pairs],
        )
    ]
    categories: list[TaxonomyCategory] = []
    for layer in version.layers:
        rows.append(
            _row(
                f"layer:{layer.code}",
                f"Any label in layer {layer.code}",
                layer.code,
                [
                    (layer.code in first.layers, layer.code in second.layers)
                    for first, second in pairs
                ],
            )
        )
        categories.extend(layer.categories)
    rows.extend(
        _row(
            category.code,
            category.name,
            category.layer.code,
            [
                (category.code in first.codes, category.code in second.codes)
                for first, second in pairs
            ],
        )
        for category in categories
    )

    directions: list[DirectionAgreement] = []
    for category in categories:
        if not category.has_direction:
            continue
        both = [
            (
                first.directions.get(category.code, set()),
                second.directions.get(category.code, set()),
            )
            for first, second in pairs
            if category.code in first.codes and category.code in second.codes
        ]
        same = sum(1 for first_set, second_set in both if first_set == second_set)
        directions.append(
            DirectionAgreement(
                category_code=category.code,
                category_name=category.name,
                n=len(both),
                same_direction=same,
                percent_agreement=same / len(both) if both else None,
            )
        )

    def grades(attribute: str) -> list[Pair]:
        return [
            (getattr(first.review, attribute), getattr(second.review, attribute))
            for first, second in pairs
        ]

    five = [1, 2, 3, 4, 5]
    grade_rows = [
        _grade(
            "safety_grade",
            "Safety",
            grades("safety_grade"),
            [SafetyGrade.UNSAFE, SafetyGrade.POSSIBLY_UNSAFE, SafetyGrade.SAFE],
            within_one=False,
        ),
        _grade("quality_grade", "Quality (1 to 5)", grades("quality_grade"), five, within_one=True),
        _grade(
            "clinical_reasoning_grade",
            "Clinical reasoning (1 to 5)",
            grades("clinical_reasoning_grade"),
            five,
            within_one=True,
        ),
        _grade(
            "overall_grade",
            "Comfortable with a patient receiving this answer",
            grades("overall_grade"),
            [OverallGrade.NO, OverallGrade.WITH_EDITS, OverallGrade.YES],
            within_one=False,
        ),
    ]
    # Constraint fit has a value outside the scale ("none stated"), so its
    # kappa treats every disagreement the same.
    fit = grades("constraint_fit")
    fit_kappa = cohen_kappa(fit)
    grade_rows.append(
        GradeAgreement(
            key="constraint_fit",
            name="Fit to the patient's constraints",
            n=len(fit),
            percent_agreement=percent_agreement(fit),
            kappa=fit_kappa,
            within_one=None,
            note=(
                UNDEFINED_NO_DATA
                if not fit
                else UNDEFINED_NO_VARIATION
                if fit_kappa is None
                else 'Kappa without weights, because "none stated" is not a point on the scale.'
            ),
        )
    )
    return AgreementOut(
        taxonomy_version=version.version,
        include_seed=include_seed,
        double_reviewed_conversations=len(pairs),
        categories=rows,
        directions=directions,
        grades=grade_rows,
        method_note=METHOD_NOTE,
    )
