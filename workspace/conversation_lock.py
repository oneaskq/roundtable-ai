"""Serialize changes to a conversation across HTTP and background workers."""
from django.db.models import F
from django.http import Http404

from .models import Conversation


def lock_conversation(owner, conversation_id):
    """Lock before reading mutable consent, including on SQLite.

    Call inside transaction.atomic(). A no-op write acquires SQLite's write
    lock; select_for_update also serializes this row on server databases.
    """
    if not Conversation.objects.filter(id=conversation_id, owner=owner).update(title=F('title')):
        raise Http404
    return Conversation.objects.select_for_update().get(id=conversation_id, owner=owner)
