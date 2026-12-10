"""Taxonomy administration: versions, the proposal queue, the draft version."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import AdminUser, DbSession
from app.enums import ProposalStatus
from app.models import CategoryProposal, TaxonomyVersion
from app.schemas.admin import (
    ProposalAcceptIn,
    ProposalAdmin,
    ProposalDecisionOut,
    ProposalRejectIn,
    TaxonomyVersionsOut,
    TaxonomyYamlOut,
)
from app.serializers import taxonomy_out
from app.serializers_admin import proposal_admin, version_summary
from app.taxonomy.loader import get_live_version, version_key
from app.taxonomy.versions import (
    TaxonomyChangeError,
    accept_proposal,
    discard_draft,
    get_draft,
    publish_draft,
    reject_proposal,
    version_to_yaml,
)

router = APIRouter(prefix="/admin", tags=["admin: taxonomy"])


def _versions_out(db: Session) -> TaxonomyVersionsOut:
    live = get_live_version(db)
    draft = get_draft(db)
    versions = sorted(
        db.scalars(select(TaxonomyVersion)).all(),
        key=lambda version: version_key(version.version),
        reverse=True,
    )
    return TaxonomyVersionsOut(
        live=taxonomy_out(live) if live else None,
        draft=taxonomy_out(draft) if draft else None,
        versions=[version_summary(db, version) for version in versions],
    )


def _get_proposal(db: Session, proposal_id: int) -> CategoryProposal:
    proposal = db.get(CategoryProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This proposal does not exist.")
    return proposal


@router.get("/taxonomy", response_model=TaxonomyVersionsOut, summary="All taxonomy versions")
def get_versions(db: DbSession, _admin: AdminUser) -> TaxonomyVersionsOut:
    return _versions_out(db)


@router.get(
    "/taxonomy/versions/{version}/yaml",
    response_model=TaxonomyYamlOut,
    summary="A version as a seed file",
)
def get_version_yaml(version: str, db: DbSession, _admin: AdminUser) -> TaxonomyYamlOut:
    """The version in the format of taxonomy/v<version>.yaml, so that a version
    made from proposals can be committed to the repo."""
    row = db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.version == version))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This taxonomy version does not exist.")
    return TaxonomyYamlOut(
        version=row.version, file_name=f"v{row.version}.yaml", yaml=version_to_yaml(row)
    )


@router.post(
    "/taxonomy/draft/publish",
    response_model=TaxonomyVersionsOut,
    summary="Publish the draft version",
)
def publish(db: DbSession, _admin: AdminUser) -> TaxonomyVersionsOut:
    """The draft becomes the live version. The old live version is archived and
    its labels keep their version."""
    try:
        publish_draft(db)
    except TaxonomyChangeError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    db.commit()
    return _versions_out(db)


@router.delete(
    "/taxonomy/draft", response_model=TaxonomyVersionsOut, summary="Discard the draft version"
)
def discard(db: DbSession, _admin: AdminUser) -> TaxonomyVersionsOut:
    """Deletes the draft. Proposals that were accepted into it become pending again."""
    try:
        discard_draft(db)
    except TaxonomyChangeError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    db.commit()
    return _versions_out(db)


@router.get("/proposals", response_model=list[ProposalAdmin], summary="The proposal queue")
def list_proposals(
    db: DbSession, _admin: AdminUser, status_filter: ProposalStatus | None = None
) -> list[ProposalAdmin]:
    query = select(CategoryProposal).order_by(
        CategoryProposal.created_at.desc(), CategoryProposal.id.desc()
    )
    if status_filter is not None:
        query = query.where(CategoryProposal.status == status_filter)
    return [proposal_admin(row) for row in db.scalars(query)]


@router.post(
    "/proposals/{proposal_id}/accept",
    response_model=ProposalDecisionOut,
    summary="Accept a proposal into the draft version",
)
def accept(
    proposal_id: int, body: ProposalAcceptIn, db: DbSession, admin: AdminUser
) -> ProposalDecisionOut:
    """Adds the category to the draft version, which is created from the live
    version when there is none. The live version does not change."""
    proposal = _get_proposal(db, proposal_id)
    try:
        accept_proposal(
            db,
            proposal,
            admin,
            name=body.name,
            definition=body.definition,
            good_practice=body.good_practice,
            example=body.example,
            note=body.note,
        )
    except TaxonomyChangeError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    db.commit()
    draft = get_draft(db)
    return ProposalDecisionOut(
        proposal=proposal_admin(proposal), draft=taxonomy_out(draft) if draft else None
    )


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=ProposalDecisionOut,
    summary="Reject a proposal",
)
def reject(
    proposal_id: int, body: ProposalRejectIn, db: DbSession, admin: AdminUser
) -> ProposalDecisionOut:
    proposal = _get_proposal(db, proposal_id)
    try:
        reject_proposal(db, proposal, admin, body.note)
    except TaxonomyChangeError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    db.commit()
    return ProposalDecisionOut(proposal=proposal_admin(proposal), draft=None)
