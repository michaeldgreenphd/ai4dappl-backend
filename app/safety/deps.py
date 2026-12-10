"""FastAPI dependency for the red-flag rules."""

from typing import Annotated

from fastapi import Depends

from app.auth.deps import AppSettings
from app.safety.red_flags import RedFlagRules, load_rules


def get_rules(settings: AppSettings) -> RedFlagRules:
    return load_rules(settings.safety_dir)


Rules = Annotated[RedFlagRules, Depends(get_rules)]
