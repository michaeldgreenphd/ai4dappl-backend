"""Conversations with model identity, for admins only."""

from fastapi import APIRouter, HTTPException, status

from app.auth.deps import AdminUser, DbSession
from app.models import Conversation
from app.safety.deps import Rules
from app.schemas.admin import ConversationAdmin
from app.serializers_admin import conversation_admin

router = APIRouter(prefix="/admin/conversations", tags=["admin: conversations"])


@router.get(
    "/{conversation_id}",
    response_model=ConversationAdmin,
    summary="A conversation with model identity, every label and every review",
)
def get_conversation_admin(
    conversation_id: int, db: DbSession, rules: Rules, _admin: AdminUser
) -> ConversationAdmin:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This conversation does not exist.")
    return conversation_admin(conversation, rules)
