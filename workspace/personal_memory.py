from contextlib import contextmanager
from contextvars import ContextVar
from heapq import nlargest
import re

from django.db.models import OuterRef, Q, Subquery

from .memory_rules import ABOUT, candidates, declines_memory, relevance, terms, topics
from .models import DataPolicy, Memory, Message
from .reply_style import active_style, current_style


active_memories = ContextVar('roundtable_personal_memories', default=())


def enabled(owner_id):
    return not DataPolicy.objects.filter(user_id=owner_id, cross_chat_memory=False).exists()


def memory_paused(state):
    return bool(state.get('pause_memory') or state.get('round_sources_only'))


def learn_turn(conversation, turn, *, paused=False):
    if paused:
        return
    # A sources-only request is already private when saved, before the
    # worker builds decision_state. Do not learn a fact in that interval.
    from delivery.public_research import declines_public_search
    from delivery.report_followups import split_report_quote
    if declines_public_search(split_report_quote(turn.content)[2]):
        return
    facts = list(candidates(turn.content))
    if not facts or not enabled(conversation.owner_id):
        return
    notes = Memory.objects.filter(owner_id=conversation.owner_id)
    for key, fact in facts:
        # A hand-corrected note keeps its key and takes precedence over later copies.
        if notes.filter(Q(auto_key=key) | Q(content=fact), source_turn__isnull=True).exists():
            continue
        notes.update_or_create(owner_id=conversation.owner_id, auto_key=key,
                               defaults={'content': fact, 'source_conversation': conversation, 'source_turn': turn.pk})


def _recallable_notes(owner_id):
    """Exclude legacy preferences learned from a turn that explicitly opted out."""
    from delivery.models import TeamInterjection
    source = Message.objects.filter(pk=OuterRef('source_turn'), conversation_id=OuterRef('source_conversation_id'),
                                    conversation__owner_id=owner_id, role='user')
    note = TeamInterjection.objects.filter(pk=OuterRef('source_turn'), run__task__owner_id=owner_id,
                                            run__task__conversation_id=OuterRef('source_conversation_id'))
    notes = Memory.objects.filter(owner_id=owner_id).order_by('-updated_at', '-id').annotate(
        original_message=Subquery(source.values('content')[:1]), original_note=Subquery(note.values('content')[:1]))
    for content, message, interjection in notes.values_list('content', 'original_message', 'original_note').iterator():
        if not declines_memory(message or interjection or ''):
            yield content


def recall(owner_id, query):
    if not query.strip() or declines_memory(query) or not enabled(owner_id):
        return ()
    query_terms, query_topics, about = terms(query), topics(query), bool(ABOUT.search(query))

    def ranked():
        for index, note in enumerate(_recallable_notes(owner_id)):
            # For long hand-written notes, select a complete relevant sentence.
            parts = [note] if len(note) <= 320 else re.split(r'(?<=[。！？.!?])\s*|\n+', note)
            excerpts = [(relevance(text, query_terms, query_topics, about), text)
                        for part in parts if 0 < len(text := part.strip()) <= 320]
            if excerpts:
                score, excerpt = max(excerpts, key=lambda row: row[0])
                if score:
                    yield score, -index, excerpt

    return tuple(item[2] for item in nlargest(4, ranked()))


@contextmanager
def memory_context(owner_id, query, conversation_id=None, *, paused=False):
    style = current_style(owner_id, conversation_id) if conversation_id else {}
    token = active_memories.set(() if paused else recall(owner_id, query))
    style_token = active_style.set(style)
    try:
        yield
    finally:
        active_style.reset(style_token)
        active_memories.reset(token)
