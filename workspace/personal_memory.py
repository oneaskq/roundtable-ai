from contextlib import contextmanager
from contextvars import ContextVar
from heapq import nlargest
import re

from django.db.models import OuterRef, Q, Subquery

from .memory_rules import (candidates, declines_memory, own_words, profile_key,
                           recall_scope, relevance, terms, topics, valid_learned_note)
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
        if key.startswith('profile-') and any(
                profile_key(note) == key for note in notes.filter(source_turn__isnull=True)
                .values_list('content', flat=True).iterator()):
            continue
        notes.update_or_create(owner_id=conversation.owner_id, auto_key=key,
                               defaults={'content': fact, 'source_conversation': conversation, 'source_turn': turn.pk})


def _recallable_notes(owner_id):
    """Respect manual corrections, then the newest declaration in each field."""
    from delivery.models import TeamInterjection
    source = Message.objects.filter(pk=OuterRef('source_turn'), conversation_id=OuterRef('source_conversation_id'),
                                    conversation__owner_id=owner_id, role='user')
    note = TeamInterjection.objects.filter(pk=OuterRef('source_turn'), run__task__owner_id=owner_id,
                                            run__task__conversation_id=OuterRef('source_conversation_id'))
    notes = Memory.objects.filter(owner_id=owner_id).annotate(
        automatic=Q(source_turn__isnull=False),
        original_message=Subquery(source.values('content')[:1]), original_note=Subquery(note.values('content')[:1]),
    ).order_by('automatic', '-updated_at', '-id')
    seen = set()
    rows = notes.values_list('content', 'automatic', 'original_message', 'original_note')
    for content, automatic, message, interjection in rows.iterator():
        # Recheck old notes in place, including quotations and opt-outs the
        # original learner missed. Never rewrite or delete a user's records.
        original = message or interjection
        if automatic and not valid_learned_note(content, original):
            continue
        field = profile_key(content)
        if field:
            if field in seen:
                continue
            seen.add(field)
        yield field, content


def recall(owner_id, query):
    if not query.strip() or declines_memory(query):
        return ()
    query = own_words(query)
    if not query or not enabled(owner_id):
        return ()
    asked, fields_only, about, preferences = recall_scope(query)
    stated = {key for key, _ in candidates(query) if key.startswith('profile-')}
    query_terms, query_topics = terms(query), topics(query)

    def ranked():
        for index, (field, note) in enumerate(_recallable_notes(owner_id)):
            if field in stated:
                continue
            if field in asked:
                yield 24, -index, note
                continue
            if fields_only or (field == 'profile-name' and not about) or (field and preferences):
                continue
            # For long hand-written notes, select a complete relevant sentence.
            parts = [note] if len(note) <= 320 else re.split(r'(?<=[。！？.!?])\s*|\n+', note)
            excerpts = [(relevance(text, query_terms, query_topics, about or preferences), text)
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
