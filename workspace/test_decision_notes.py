"""Private notes never become messages, personal memories or public feedback text."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import AnswerFeedback, Conversation, DecisionNote, Memory, Message, Project, RecordDeletionReceipt
from .views import export_data


class DecisionNotesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='notes@example.test')
        self.project = Project.objects.create(owner=self.user, title='选择')
        self.chat = Conversation.objects.create(owner=self.user, project=self.project)
        self.message = self.chat.messages.create(role='assistant', content='原建议')
        self.url = f'/api/messages/{self.message.pk}/'
        self.client.force_login(self.user)
        self.fields = dict(title='选择场地', choice='甲', change='实际到场人数少', outcome='笔记私密内容', revision=None)

    def put(self, category, data):
        return self.client.put(self.url + category, data, content_type='application/json')

    def delete(self, category, revision):
        return self.client.delete(self.url + category, {'revision': revision}, content_type='application/json')

    def test_record_and_feedback_are_opt_in_isolated_from_message_context_and_project_scoped(self):
        self.assertEqual(self.client.get('/api/decision-notes').json()['notes'], [])
        note = self.put('note', self.fields)
        self.assertEqual(note.status_code, 201, note.content)
        feedback = self.put('feedback', {'kind':'blind_spot', 'revision':None})
        self.assertEqual(feedback.status_code, 201, feedback.content)
        self.assertEqual(self.chat.messages.count(), 1)
        self.assertFalse(Memory.objects.exists())
        visible = self.client.get(f'/api/conversations/{self.chat.id}').json()
        self.assertNotIn(self.fields['outcome'], str(visible))
        self.assertTrue(visible['messages'][0]['has_note'])
        self.assertEqual(visible['messages'][0]['feedback'], 'blind_spot')
        self.assertFalse(self.client.get('/api/conversations', {'q':self.fields['outcome']}).json()['conversations'])
        self.assertEqual(self.client.get('/api/decision-notes').json()['notes'], [note.json()['record']])
        for scope in [None, self.project]:
            data = export_data(self.user, scope)
            self.assertEqual(data['decision_notes'], [note.json()['record']])
            self.assertEqual(data['answer_feedback'], [feedback.json()['record']])
            self.assertNotIn(self.fields['outcome'], str(data['messages']))
        other = export_data(self.user, Project.objects.create(owner=self.user, title='其他'))
        self.assertFalse(other['decision_notes'] or other['answer_feedback'])

    def test_revision_replay_edit_and_revocation(self):
        for path, first, update in [('note', self.fields, {'choice': '乙'}),
                                    ('feedback', {'kind':'missed_update', 'revision':None}, {'kind':'revised'})]:
            saved = self.put(path, first).json()['record']
            self.assertEqual(self.put(path, first).json()['record'], saved)
            edited = {**first, **update, 'revision': saved['updated_at']}
            changed = self.put(path, edited).json()['record']
            self.assertNotEqual(saved['updated_at'], changed['updated_at'])
            self.assertEqual(self.put(path, edited).json()['record'], changed)
            self.assertEqual(self.put(path, first).status_code, 409)
            self.assertEqual(self.delete(path, saved['updated_at']).status_code, 409)
            self.assertEqual(self.client.get(self.url + path).json()['record'], changed)
            self.assertEqual(self.delete(path, changed['updated_at']).status_code, 200)
            self.assertIsNone(self.client.get(self.url + path).json()['record'])
        self.assertCountEqual(RecordDeletionReceipt.objects.values_list('kind', flat=True), ['decision_note','answer_feedback'])
        self.assertEqual(self.chat.messages.get().content, '原建议')

    def test_owner_only_even_when_someone_guesses_answer_id(self):
        self.put('note', self.fields)
        self.put('feedback', {'kind':'revised', 'revision':None})
        self.client.force_login(get_user_model().objects.create_user(email='different@example.test'))
        self.assertEqual(self.client.get('/api/decision-notes').json()['notes'], [])
        for path in ['note', 'feedback']:
            self.assertEqual(self.client.get(self.url + path).status_code, 404)
            self.assertEqual(self.put(path, {}).status_code, 404)
            self.assertEqual(self.delete(path, None).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get('/api/decision-notes').status_code, 401)
        self.assertEqual(self.put('note', self.fields).status_code, 401)

    def test_no_owner_or_feedback_content_and_no_new_notes_on_edited_branch(self):
        for fields in [{'title':' '}, {'outcome':'x'*301}, {'owner':1}, {'change':'\0'}, {'choice':None}]:
            self.assertEqual(self.put('note', {**self.fields, **fields}).status_code, 400)
        for malformed in [{'kind':'freeform'}, {'kind':[]}, {'kind':'evidence','content':'private'}]:
            self.assertEqual(self.put('feedback', {'revision':None, **malformed}).status_code, 400)
        self.assertFalse(DecisionNote.objects.exists() or AnswerFeedback.objects.exists())
        self.put('note', self.fields)
        newer = self.chat.messages.create(role='user', content='更正')
        Message.objects.filter(pk=self.message.pk).update(superseded_by=newer)
        self.assertTrue(self.client.get('/api/decision-notes').json()['notes'][0]['archived'])
        self.assertEqual(self.put('feedback', {'kind':'revised', 'revision':None}).status_code, 409)
        self.url = f'/api/messages/{newer.pk}/'
        self.assertEqual(self.put('note', self.fields).status_code, 404)

    def test_pagination_has_no_side_effects_and_conversation_deletion_removes_private_rows(self):
        for i in range(26):
            message = self.chat.messages.create(role='assistant', content='回答')
            DecisionNote.objects.create(owner=self.user, message=message, title=str(i))
        self.put('feedback', {'kind':'revised', 'revision':None})
        pages = [self.client.get('/api/decision-notes', {'page':n}).json() for n in (1, 2)]
        self.assertEqual([p['has_more'] for p in pages], [True, False])
        self.assertEqual(len({note['id'] for page in pages for note in page['notes']}), 26)
        self.assertEqual(self.client.get('/api/decision-notes?page=-1').status_code, 400)
        self.chat.delete()
        self.assertFalse(DecisionNote.objects.exists() or AnswerFeedback.objects.exists())
