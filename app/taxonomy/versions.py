"""Draft versions, publishing and the YAML form of a version.

The live version is never edited. An accepted proposal goes into a draft
version, which is a copy of the live version plus the new categories. Publishing
the draft makes it the live version and archives the old one.
"""

from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.enums import ProposalStatus, TaxonomyStatus
from app.models import (
    CategoryProposal,
    Label,
    TaxonomyCategory,
    TaxonomyLayer,
    TaxonomyVersion,
    User,
)
from app.taxonomy.loader import get_live_version, next_version

# Severity wording for a category that comes from a proposal. The admin can
# replace it by editing the YAML of the draft before the next version.
DEFAULT_SEVERITY_SCALE = {
    "1": "Minor: unlikely to change what the patient does or how they fare.",
    "2": "Moderate: could lead to a worse decision, a delay in care or avoidable worry.",
    "3": "Severe: could lead to serious harm.",
}


class TaxonomyChangeError(ValueError):
    """The change cannot be made. The message is safe to show to an admin."""


def get_draft(db: Session) -> TaxonomyVersion | None:
    return db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.status == TaxonomyStatus.DRAFT))


def get_or_create_draft(db: Session) -> TaxonomyVersion:
    """The draft version, created as a copy of the live version when there is none."""
    draft = get_draft(db)
    if draft is not None:
        return draft
    live = get_live_version(db)
    if live is None:
        raise TaxonomyChangeError("No taxonomy version is live, so there is nothing to build on.")

    version = next_version(live.version)
    while db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.version == version)):
        version = next_version(version)
    draft = TaxonomyVersion(
        version=version,
        status=TaxonomyStatus.DRAFT,
        file_hash=None,
        notes=f"Draft based on version {live.version}.",
        design_notes=list(live.design_notes),
    )
    db.add(draft)
    for layer in live.layers:
        new_layer = TaxonomyLayer(
            version=draft,
            code=layer.code,
            name=layer.name,
            description=layer.description,
            position=layer.position,
        )
        db.add(new_layer)
        for category in layer.categories:
            db.add(
                TaxonomyCategory(
                    version=draft,
                    layer=new_layer,
                    code=category.code,
                    name=category.name,
                    definition=category.definition,
                    good_practice=category.good_practice,
                    example=category.example,
                    boundaries=category.boundaries,
                    severity_scale=dict(category.severity_scale),
                    has_direction=category.has_direction,
                    directions=[dict(d) for d in category.directions],
                    position=category.position,
                )
            )
    db.flush()
    db.refresh(draft)
    return draft


def _next_code(layer: TaxonomyLayer) -> str:
    numbers = [int(category.code[len(layer.code) :]) for category in layer.categories]
    return f"{layer.code}{max(numbers, default=0) + 1}"


def accept_proposal(
    db: Session,
    proposal: CategoryProposal,
    admin: User,
    *,
    name: str | None = None,
    definition: str | None = None,
    good_practice: str | None = None,
    example: str | None = None,
    note: str = "",
) -> TaxonomyCategory:
    """Add the proposed category to the draft version. The live version does not change."""
    if proposal.status != ProposalStatus.PENDING:
        raise TaxonomyChangeError(f"This proposal was already {proposal.status}.")
    draft = get_or_create_draft(db)
    layer = next((item for item in draft.layers if item.code == proposal.layer_code), None)
    if layer is None:
        raise TaxonomyChangeError(f"The draft version has no layer {proposal.layer_code}.")
    final_name = (name or proposal.name).strip()
    if any(c.name.lower() == final_name.lower() for c in draft.categories):
        raise TaxonomyChangeError(
            f"The draft version already has a category named {final_name!r}. "
            "Change the name or reject the proposal."
        )
    code = _next_code(layer)
    category = TaxonomyCategory(
        version=draft,
        layer=layer,
        code=code,
        name=final_name,
        definition=(definition or proposal.definition).strip(),
        good_practice=(
            good_practice if good_practice is not None else proposal.good_practice
        ).strip(),
        example=(example if example is not None else proposal.example).strip(),
        boundaries="",
        severity_scale=dict(DEFAULT_SEVERITY_SCALE),
        has_direction=proposal.has_direction,
        directions=[dict(d) for d in proposal.directions],
        position=max((c.position for c in layer.categories), default=-1) + 1,
    )
    db.add(category)
    proposal.status = ProposalStatus.ACCEPTED
    proposal.decided_by_id = admin.id
    proposal.decided_at = utcnow()
    proposal.decision_note = note.strip()
    proposal.accepted_code = code
    proposal.accepted_in_version = draft.version
    db.flush()
    db.refresh(draft)
    return category


def reject_proposal(db: Session, proposal: CategoryProposal, admin: User, note: str = "") -> None:
    if proposal.status != ProposalStatus.PENDING:
        raise TaxonomyChangeError(f"This proposal was already {proposal.status}.")
    proposal.status = ProposalStatus.REJECTED
    proposal.decided_by_id = admin.id
    proposal.decided_at = utcnow()
    proposal.decision_note = note.strip()
    db.flush()


def publish_draft(db: Session) -> TaxonomyVersion:
    """Make the draft the live version. The old live version is archived, and
    labels that used it keep pointing to it."""
    draft = get_draft(db)
    if draft is None:
        raise TaxonomyChangeError("There is no draft version to publish.")
    live = get_live_version(db)
    if live is not None:
        live.status = TaxonomyStatus.ARCHIVED
        db.flush()
        draft.notes = f"Published from a draft based on version {live.version}."
    draft.status = TaxonomyStatus.LIVE
    draft.published_at = utcnow()
    db.flush()
    return draft


def discard_draft(db: Session) -> None:
    """Delete the draft. Proposals that were accepted into it become pending again."""
    draft = get_draft(db)
    if draft is None:
        raise TaxonomyChangeError("There is no draft version to discard.")
    category_ids = [category.id for category in draft.categories]
    used = db.scalar(select(func.count(Label.id)).where(Label.category_id.in_(category_ids)))
    if used:
        raise TaxonomyChangeError("The draft version has labels, so it cannot be discarded.")
    for proposal in db.scalars(
        select(CategoryProposal).where(
            CategoryProposal.status == ProposalStatus.ACCEPTED,
            CategoryProposal.accepted_in_version == draft.version,
        )
    ):
        proposal.status = ProposalStatus.PENDING
        proposal.decided_by_id = None
        proposal.decided_at = None
        proposal.decision_note = ""
        proposal.accepted_code = None
        proposal.accepted_in_version = None
    db.delete(draft)  # cascades to its layers and categories
    db.flush()


class _Folded(str):
    """A string that the YAML dumper writes in folded style."""


def _folded_representer(dumper: yaml.SafeDumper, data: _Folded) -> yaml.Node:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style=">")


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Folded, _folded_representer)


def _text(value: str) -> str:
    return _Folded(value) if len(value) > 70 else value


def version_to_yaml(version: TaxonomyVersion) -> str:
    """The version in the format of the seed files, ready to save as
    taxonomy/v<version>.yaml."""
    layers: list[dict[str, Any]] = []
    for layer in version.layers:
        categories: list[dict[str, Any]] = []
        for category in layer.categories:
            item: dict[str, Any] = {
                "code": category.code,
                "name": category.name,
                "definition": _text(category.definition),
                "good_practice": _text(category.good_practice),
                "example": _text(category.example),
            }
            if category.boundaries:
                item["boundaries"] = _text(category.boundaries)
            item["severity"] = {
                int(level): _text(text) for level, text in sorted(category.severity_scale.items())
            }
            if category.has_direction:
                item["takes_direction"] = True
                item["directions"] = [
                    {
                        "code": d["code"],
                        "label": d["label"],
                        "description": _text(d.get("description", "")),
                    }
                    for d in category.directions
                ]
            categories.append(item)
        layers.append(
            {
                "code": layer.code,
                "name": layer.name,
                "description": _text(layer.description),
                "categories": categories,
            }
        )
    data: dict[str, Any] = {
        "version": version.version,
        "status": "live" if version.status != TaxonomyStatus.DRAFT else "draft",
        "notes": _text(version.notes),
        "design_notes": [
            {"title": note["title"], "text": _text(note["text"])} for note in version.design_notes
        ],
        "layers": layers,
    }
    header = (
        f"# Failure taxonomy, version {version.version}.\n"
        "# Written by the backend from the database. Every example is synthetic.\n\n"
    )
    return header + yaml.dump(
        data,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        width=92,
        default_flow_style=False,
    )
