"""A literal edit can only reuse one visible, already shareable draft."""
import json

from django.test import SimpleTestCase

from .decision_team_engine import _validate_reply
from .direct_edits import EDIT_NOTE, exact_edit


class DirectEditTests(SimpleTestCase):
    old = '各位书友，读书会改至周二下午三点，\n地点为青禾书屋。'
    question = '@Kimi 请只把刚才通知里的青禾书屋改成青禾书屋二楼，其余文字和标点都不动。'

    def chat(self, question=None, source=None):
        return [{'role':'user','content':'写一条能直接发给书友的群通知。'},
                {'role':'assistant','content':'千问：供参考。\n\n【拟稿】\n' + (source or self.old)},
                {'role':'user','content':question or self.question}]

    def test_unique_change_and_quoted_variants(self):
        for question in (self.question, '把上一条公告里的“青禾书屋”替换为“青禾书屋二楼”，其余不变。',
                         '仅将上一版文案中的「青禾书屋」换成「青禾书屋二楼」。'):
            self.assertEqual(exact_edit(self.chat(question)), {'old':'青禾书屋', 'new':'青禾书屋二楼'})
        chat = self.chat()
        wrong = self.old.replace('周二','周三').replace('书屋','书屋二楼')
        packet = {'conversation':chat,'member':'Kimi','exact_edit':exact_edit(chat),'text_transformation':True}
        for explanation in ('好的，已修改。', wrong):
            raw = json.dumps({'reply':explanation, 'sendable_text':wrong})
            parsed, saved = _validate_reply('quick_p1', '成员', raw, packet)
            self.assertEqual(parsed['reply'], EDIT_NOTE)
            self.assertEqual(parsed['sendable_text'], self.old.replace('书屋','书屋二楼'))
            self.assertEqual(json.loads(saved), parsed)

    def test_do_not_guess_between_drafts_or_edit_more_than_requested(self):
        for request in ('如果把刚才通知里的青禾书屋改成青禾书屋二楼，合适吗？',
                        '把上一条公告里的“青禾书屋”替换为“青禾书屋二楼”。',
                        '只把刚才通知里的青禾书屋改成青禾书屋二楼，顺便把时间也改了。',
                        '只把刚才通知里的青禾书屋改成青禾书屋二楼并群发。',
                        '只把刚才通知里的青禾书屋改成“青禾书屋。我会另行通知”。',
                        '这次不是改稿，分析一下这条群公告的语气。'):
            self.assertIsNone(exact_edit(self.chat(request)), request)
        for source in (self.old + '青禾书屋再见。', self.old + '\n\n【拟稿】\n其他内容。',
                       self.old + '【引文提示】材料不足。', '明天去书店。'):
            self.assertIsNone(exact_edit(self.chat(source=source)), source)
        chat = self.chat()
        chat[1]['content'] = chat[1]['content'].replace('【拟稿】', '【引用】')
        self.assertIsNone(exact_edit(chat))
        self.assertIsNone(exact_edit(self.chat()[2:]))

    def test_keep_correct_model_output_caveats_and_refusals(self):
        chat = self.chat()
        target = self.old.replace('书屋','书屋二楼')
        packet = {'conversation':chat,'member':'Kimi','exact_edit':exact_edit(chat),'text_transformation':True}
        for data in ({'reply':'已修改。','sendable_text':target},
                     {'reply':'已修改，但请先确认时间。','sendable_text':target.replace('周二','周三')},
                     {'reply':'无法确认你要修改哪一条。'}):
            parsed, _ = _validate_reply('quick_p1','成员',json.dumps(data),packet)
            self.assertEqual(parsed['reply'], data['reply'])
