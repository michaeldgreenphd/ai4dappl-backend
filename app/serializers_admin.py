"""Build admin schemas from database rows. These carry model identity, so only
routes under /api/v1/admin and the token-protected export route may use them."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CategoryProposal, Conversation, Label, TaxonomyVersion
from app.safety.red_flags import RedFlagRules
from app.schemas.admin import (
    ConsentAdmin,
    ConversationAdmin,
    LabelAdmin,
    ProposalAdmin,
    ReviewAdmin,
    TaxonomyVersionSummary,
    TurnAdmin,
)
from app.serializers import label_out, proposal_out, review_out, turn_public


def conversation_admin(conversation: Conversation, rules: RedFlagRules) -> ConversationAdmin:
    model = conversation.assigned_model
    turns = []
    for turn in conversation.turns:
        public = turn_public(turn, rules)
        turns.append(
            TurnAdmin(
                **public.model_dump(),
                raw_text=turn.text,
                model_label=model.label if model and turn.model_config_id else None,
                provider=model.provider if model and turn.model_config_id else None,
                served_model=turn.served_model,
                latency_ms=turn.latency_ms,
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                stop_reason=turn.stop_reason,
            )
        )
    consent = conversation.consent
    return ConversationAdmin(
        id=conversation.id,
        public_id=conversation.public_id,
        title=conversation.title,
        source=conversation.source,
        status=conversation.status,
        created_at=conversation.created_at,
        created_by=conversation.created_by.username,
        is_seed=conversation.is_seed,
        scenario_note=conversation.scenario_note,
        model_label=model.label if model else None,
        provider=model.provider if model else None,
        model_name=model.model_name if model else None,
        source_model_label=conversation.source_model_label,
        system_prompt_version=(
            conversation.system_prompt.version if conversation.system_prompt else None
        ),
        phi_status=conversation.phi_status,
        phi_findings_count=conversation.phi_findings_count,
        consent=ConsentAdmin.model_validate(consent) if consent else None,
        turns=turns,
        labels=[
            LabelAdmin(**label_out(label).model_dump(), labeler=label.labeler.username)
            for label in sorted(conversation.labels, key=lambda item: item.id)
        ],
        reviews=[
            ReviewAdmin(**review_out(review).model_dump(), reviewer=review.reviewer.username)
            for review in conversation.reviews
        ],
    )


def proposal_admin(proposal: CategoryProposal) -> ProposalAdmin:
    return ProposalAdmin(
        **proposal_out(proposal).model_dump(), proposed_by=proposal.proposed_by.username
    )


def version_summary(db: Session, version: TaxonomyVersion) -> TaxonomyVersionSummary:
    category_ids = [category.id for category in version.categories]
    label_count = (
        db.scalar(select(func.count(Label.id)).where(Label.category_id.in_(category_ids))) or 0
    )
    return TaxonomyVersionSummary(
        version=version.version,
        status=version.status,
        notes=version.notes,
        category_count=len(category_ids),
        label_count=label_count,
        created_at=version.created_at,
        published_at=version.published_at,
    )
