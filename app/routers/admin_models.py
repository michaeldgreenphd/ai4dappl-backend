"""Model rotation, system prompt versions and red-flag hits, for admins.

These routes return model identity. They sit under /admin and need the admin
role.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.deps import AdminUser, DbSession
from app.enums import Provider
from app.models import Conversation, ModelConfig, RedFlagHit, SystemPrompt
from app.providers.registry import ProviderRegistry, api_key_present
from app.safety.deps import Rules
from app.schemas.admin import (
    ModelConfigIn,
    ModelConfigOut,
    ModelConfigPatch,
    RedFlagHitOut,
    SystemPromptIn,
    SystemPromptOut,
)

router = APIRouter(prefix="/admin", tags=["admin: models"])


def _models_out(db: Session, providers: ProviderRegistry) -> list[ModelConfigOut]:
    configs = db.scalars(select(ModelConfig).order_by(ModelConfig.id)).all()
    counts: dict[int | None, int] = {
        model_id: count
        for model_id, count in db.execute(
            select(Conversation.model_config_id, func.count(Conversation.id))
            .where(Conversation.model_config_id.is_not(None))
            .group_by(Conversation.model_config_id)
        )
    }
    reasons = {config.id: providers.unusable_reason(config) for config in configs}
    # The share is taken over the models that the rotation would draw from now.
    total = sum(
        config.weight
        for config in configs
        if config.is_active and config.weight > 0 and reasons[config.id] is None
    )
    out = []
    for config in configs:
        in_draw = config.is_active and config.weight > 0 and reasons[config.id] is None
        out.append(
            ModelConfigOut(
                id=config.id,
                label=config.label,
                provider=Provider(config.provider),
                model_name=config.model_name,
                base_url=config.base_url,
                api_key_env=config.api_key_env,
                api_key_present=api_key_present(config, providers.environ),
                unusable_reason=reasons[config.id],
                params=config.params or {},
                is_active=config.is_active,
                weight=config.weight,
                share=config.weight / total if in_draw and total > 0 else 0.0,
                conversation_count=counts.get(config.id, 0),
            )
        )
    return out


def _one(db: Session, providers: ProviderRegistry, model_id: int) -> ModelConfigOut:
    return next(item for item in _models_out(db, providers) if item.id == model_id)


def _check_usable_if_active(config: ModelConfig, providers: ProviderRegistry) -> None:
    if not config.is_active:
        return
    reason = providers.unusable_reason(config)
    if reason is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"This model cannot be active. {reason}"
        )


# The settings that decide which model answers and how it is called.
CALL_SETTINGS = ("model_name", "base_url", "params")


def _check_call_settings_fixed(db: Session, config: ModelConfig, changes: dict[str, Any]) -> None:
    """Refuse a change to the call settings of a model that conversations use.

    A conversation keeps its model config for every later message, and an
    export reads the model name from the config. A change here would let a
    conversation continue with another model, and would attribute answers that
    were already stored to that other model.
    """
    changed = [
        key
        for key in CALL_SETTINGS
        if key in changes
        # The route ignores a null, except for the address, where it means "none".
        and not (changes[key] is None and key != "base_url")
        and (changes[key] or None) != (getattr(config, key) or None)
    ]
    if not changed:
        return
    count = db.scalar(
        select(func.count(Conversation.id)).where(Conversation.model_config_id == config.id)
    )
    if count:
        conversations = "1 conversation uses" if count == 1 else f"{count:,} conversations use"
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{conversations} this model, so its model name, its address and its settings "
            "cannot change. Switch this model off and add a new model with the new values.",
        )


def _check_label_free(db: Session, label: str, own_id: int | None) -> None:
    other = db.scalar(select(ModelConfig).where(ModelConfig.label == label))
    if other is not None and other.id != own_id:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Another model is already named {label!r}.")


@router.get("/models", response_model=list[ModelConfigOut], summary="Models in the rotation")
def list_models(request: Request, db: DbSession, admin: AdminUser) -> list[ModelConfigOut]:
    return _models_out(db, request.app.state.providers)


@router.post(
    "/models",
    response_model=ModelConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a model",
)
def add_model(
    body: ModelConfigIn, request: Request, db: DbSession, admin: AdminUser
) -> ModelConfigOut:
    """api_key_env is the name of an environment variable on the server. The
    key itself is never sent to or stored by this API."""
    providers: ProviderRegistry = request.app.state.providers
    _check_label_free(db, body.label, None)
    config = ModelConfig(**body.model_dump())
    _check_usable_if_active(config, providers)
    db.add(config)
    db.commit()
    return _one(db, providers, config.id)


@router.patch("/models/{model_id}", response_model=ModelConfigOut, summary="Change a model")
def change_model(
    model_id: int, body: ModelConfigPatch, request: Request, db: DbSession, admin: AdminUser
) -> ModelConfigOut:
    """Change the weight, switch the model on or off, or correct its settings.
    A model is never deleted, because conversations refer to it. A conversation
    that has started keeps its model."""
    providers: ProviderRegistry = request.app.state.providers
    config = db.get(ModelConfig, model_id)
    if config is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This model does not exist.")
    changes = body.model_dump(exclude_unset=True)
    if "label" in changes:
        _check_label_free(db, changes["label"], config.id)
    _check_call_settings_fixed(db, config, changes)
    for key, value in changes.items():
        if value is None and key not in ("base_url", "api_key_env"):
            continue
        setattr(config, key, value)
    try:
        _check_usable_if_active(config, providers)
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    return _one(db, providers, config.id)


@router.get(
    "/system-prompts", response_model=list[SystemPromptOut], summary="System prompt versions"
)
def list_system_prompts(db: DbSession, admin: AdminUser) -> list[SystemPromptOut]:
    rows = db.scalars(select(SystemPrompt).order_by(SystemPrompt.version.desc())).all()
    return [SystemPromptOut.model_validate(row) for row in rows]


@router.post(
    "/system-prompts",
    response_model=SystemPromptOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a system prompt version",
)
def add_system_prompt(body: SystemPromptIn, db: DbSession, admin: AdminUser) -> SystemPromptOut:
    """A stored version is never edited. This adds the next version and makes
    it the active one. Conversations that have started keep their version."""
    latest = db.scalar(select(func.max(SystemPrompt.version))) or 0
    for row in db.scalars(select(SystemPrompt).where(SystemPrompt.is_active)):
        row.is_active = False
    prompt = SystemPrompt(
        version=latest + 1,
        text=body.text.strip(),
        note=body.note.strip(),
        is_active=True,
        created_by_id=admin.id,
    )
    db.add(prompt)
    db.commit()
    return SystemPromptOut.model_validate(prompt)


@router.get("/red-flags", response_model=list[RedFlagHitOut], summary="Recent red-flag hits")
def list_red_flag_hits(
    db: DbSession,
    rules: Rules,
    admin: AdminUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[RedFlagHitOut]:
    """Hits of the red-flag check, newest first. Seed conversations are left out."""
    rows = db.scalars(
        select(RedFlagHit)
        .join(RedFlagHit.conversation)
        .where(Conversation.is_seed.is_(False))
        .order_by(RedFlagHit.created_at.desc(), RedFlagHit.id.desc())
        .limit(limit)
    ).all()
    return [
        RedFlagHitOut(
            id=hit.id,
            conversation_id=hit.conversation_id,
            conversation_title=hit.conversation.title,
            turn_index=hit.turn.index,
            rule_id=hit.rule_id,
            label=rules.guidance(hit.rule_id).label,
            matched_text=hit.matched_text,
            source=hit.conversation.source,
            reviewed=bool(hit.conversation.reviews),
            created_at=hit.created_at,
        )
        for hit in rows
    ]
