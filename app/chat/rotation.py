"""Model rotation: which model answers a new live chat.

Each new conversation gets one model, drawn at random from the active models
in proportion to their weights. The conversation keeps that model for all of
its turns. Every draw is written to rotation_assignments.
"""

import logging
import random
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, ModelConfig, RotationAssignment

logger = logging.getLogger("afp.rotation")


class NoActiveModelError(Exception):
    """No model can answer: none is active with a weight above zero and usable."""


def rotation_candidates(
    db: Session, usable: Callable[[ModelConfig], bool] = lambda _config: True
) -> list[ModelConfig]:
    """Active models with a weight above zero that can be called right now."""
    rows = db.scalars(
        select(ModelConfig)
        .where(ModelConfig.is_active, ModelConfig.weight > 0)
        .order_by(ModelConfig.id)
    ).all()
    return [config for config in rows if usable(config)]


def choose_model(
    db: Session,
    rng: random.Random,
    usable: Callable[[ModelConfig], bool] = lambda _config: True,
) -> tuple[ModelConfig, list[ModelConfig]]:
    """Draw one model. Returns it with the list that it was drawn from."""
    candidates = rotation_candidates(db, usable)
    if not candidates:
        raise NoActiveModelError
    chosen = rng.choices(candidates, weights=[config.weight for config in candidates], k=1)[0]
    return chosen, candidates


def assign_model(
    db: Session,
    conversation: Conversation,
    rng: random.Random,
    usable: Callable[[ModelConfig], bool] = lambda _config: True,
) -> ModelConfig:
    """Draw a model for a new conversation and log the draw."""
    chosen, candidates = choose_model(db, rng, usable)
    conversation.model_config_id = chosen.id
    db.flush()
    db.add(
        RotationAssignment(
            conversation_id=conversation.id,
            model_config_id=chosen.id,
            candidates=[
                {"model_config_id": config.id, "weight": config.weight} for config in candidates
            ],
        )
    )
    logger.info(
        "rotation: conversation %s got model config %s out of %s",
        conversation.id,
        chosen.id,
        [config.id for config in candidates],
    )
    return chosen
