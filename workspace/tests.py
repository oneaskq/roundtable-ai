import json
import uuid
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.utils import timezone

from .models import Artifact, Conversation, DataPolicy, DeletionRequest, Memory, Message, Project, RecordDeletionReceipt, Task, TaskEvent
from .views import APIError, revise_task


class WorkspaceIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = "A-local-test-password-72!"
        User = get_user_model()
        cls.alice = User.objects.create_user(email="alice@example.test", password=cls.password, display_name="Alice")
        cls.bob = User.objects.create_user(email="bob@example.test", password=cls.password)
        cls.project = Project.objects.create(owner=cls.alice, title="Alice 的项目", description="个人资料")
        cls.other_project = Project.objects.create(owner=cls.bob, title="BOB_SECRET_PROJECT")
        cls.conversation = Conversation.objects.create(owner=cls.alice, project=cls.project, title="Alice 的任务")
        cls.other_conversation = Conversation.objects.create(owner=cls.bob, project=cls.other_project, title="BOB_SECRET_CHAT")
        cls.task = Task.objects.create(owner=cls.alice, conversation=cls.conversation, goal="整理文件", status="completed")
        cls.other_task = Task.objects.create(owner=cls.bob, conversation=cls.other_conversation, goal="BOB_SECRET_TASK", status="completed")
        cls.memory = Memory.objects.create(owner=cls.alice, content="请使用简体中文")
        cls.other_memory = Memory.objects.create(owner=cls.bob, content="BOB_SECRET_MEMORY")
        Message.objects.create(conversation=cls.conversation, role="user", content="我的需求")
        Message.objects.create(conversation=cls.other_conversation, role="user", content="BOB_SECRET_MESSAGE")
        TaskEvent.objects.create(task=cls.task, kind="review", content="已检查我的文件")
        TaskEvent.objects.create(task=cls.other_task, kind="review", content="BOB_SECRET_EVENT")
        Artifact.objects.create(owner=cls.alice, task=cls.task, name="note.txt", content="我的成果内容")
        Artifact.objects.create(owner=cls.bob, task=cls.other_task, name="other.txt", content="BOB_SECRET_ARTIFACT")

    def setUp(self):
        self.client.force_login(self.alice)

    def test_append_receipt_validates_the_visible_answer_and_replay_is_not_a_new_append(self):
        url = f'/api/conversations/{self.conversation.id}'
        reply = Message.objects.create(conversation=self.conversation, role='assistant', content='上一条公开答复')
        view = self.client.get(url).json()
        chat, task = view['conversation'], view['tasks'][0]
        after = {'message':str(reply.pk), 'updated_at':chat['updated_at'], 'task':task['id'],
                 'task_updated_at':task['updated_at'], 'sources':chat['sources_revision'],
                 'acceptance':chat['acceptance_revision']}
        payload = {'client_message_id': str(uuid.uuid4()), 'content': '再举一个例子。', 'after_answer':after}
        for field in after:
            with self.subTest(field=field):
                response = self.post(url, {**payload, 'after_answer':{**after, field:'old'}})
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()['code'], 'previous_answer_changed')
                self.assertNotIn('上一条公开答复', str(response.json()))
        self.assertEqual(self.post(url, {**payload, 'after_answer':None}).status_code, 400)
        self.assertEqual(self.post(f'/api/conversations/{self.other_conversation.pk}',payload).status_code, 404)
        self.assertEqual(self.conversation.messages.count(), 2)
        self.assertEqual(self.conversation.tasks.count(), 1)
        saved = self.post('/api/drafts', {'conversation_id':str(self.conversation.id), 'project_id':None,
                          'writer_id':str(uuid.uuid4()), 'sequence':1, 'content':payload['content']})
        self.assertEqual(saved.status_code, 200)
        result = self.post(url,payload)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(result.json()['appended_after'], str(reply.pk))
        self.assertEqual(result.json()['task']['status'], 'waiting')
        self.assertNotIn('messages', result.json())
        replay = self.post(url,payload)
        self.assertEqual(replay.status_code, 200)
        self.assertNotIn('appended_after', replay.json())
        self.assertEqual(replay.json()['message'], result.json()['message'])
        self.assertEqual(self.post(url, {**payload, 'client_message_id':str(uuid.uuid4())}).status_code, 409)
        self.assertEqual(self.conversation.messages.count(), 3)
        self.assertEqual(self.conversation.tasks.count(), 2)

    def test_an_intervening_message_ends_the_append_without_learning_or_overwriting_anything(self):
        url = f'/api/conversations/{self.conversation.id}'
        reply = Message.objects.create(conversation=self.conversation, role='assistant', content='这条回复已经过时。')
        before = self.client.get(url).json()
        chat, task = before['conversation'], before['tasks'][0]
        after = {'message':str(reply.pk), 'updated_at':chat['updated_at'], 'task':task['id'],
                 'task_updated_at':task['updated_at'], 'sources':chat['sources_revision'],
                 'acceptance':chat['acceptance_revision']}
        newer = Message.objects.create(conversation=self.conversation, role='assistant', content='另一条新回复')
        response = self.post(url, {'after_answer': after, 'client_message_id':str(uuid.uuid4()),
                                   'content':'我叫陈一。请介绍给我一个例子。'})
        self.assertEqual(response.status_code,409)
        self.assertEqual(self.conversation.messages.last(),newer)
        self.assertFalse(Memory.objects.filter(owner=self.alice,content__contains='陈一').exists())
        self.assertFalse(Task.objects.filter(conversation=self.conversation,status='waiting').exists())

    def post(self, url, data, method="post"):
        return getattr(self.client, method)(url, json.dumps(data), content_type="application/json")

    def test_anonymous_cannot_list_or_mutate(self):
        self.client.logout()
        for endpoint in ["projects", "conversations", "memories", "data/overview", "data/export", "data/policy"]:
            self.assertEqual(self.client.get(f"/api/{endpoint}").status_code, 401)
        self.assertEqual(self.post("/api/projects", {"title": "未授权"}).status_code, 401)

    def test_search_matches_owned_titles_and_visible_messages_only(self):
        visible = Message.objects.create(conversation=self.conversation, role='user', content='核对供应商交期')
        Message.objects.create(conversation=self.conversation, role='user', content='废弃交期草案', superseded_by=visible)
        Message.objects.create(conversation=self.other_conversation, role='user', content='核对供应商交期')
        for term in ('供应商', 'Alice 的任务'):
            matches = self.client.get('/api/conversations', {'q':term}).json()['conversations']
            self.assertEqual([item['id'] for item in matches], [str(self.conversation.id)])
        self.assertEqual(self.client.get('/api/conversations', {'q':'废弃交期'}).json()['conversations'], [])

    def test_search_excerpts_point_to_latest_visible_message_without_exporting_hidden_content(self):
        path = "/api/conversations/search"
        old = Message.objects.create(conversation=self.conversation, role="user", content="旧记录：Team-42")
        reply = Message.objects.create(conversation=self.conversation, role="assistant",
            content="开头不应出现" + "甲" * 120 + "核对 Team-42 的原始数据" + "乙" * 120 + "末尾不应出现",
            provider_context="hidden-provider")
        Message.objects.create(conversation=self.conversation, role="user", content="隐藏的 Team-42", superseded_by=old)
        Message.objects.create(conversation=self.conversation, role="system", content="内部 Team-42")
        Message.objects.create(conversation=self.other_conversation, role="assistant", content="不属于我 Team-42")
        response = self.post(path, {"q":" team-42 "})
        self.assertEqual(response.status_code, 200)
        rows = response.json()["conversations"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], str(self.conversation.pk))
        self.assertEqual(rows[0]["match"]["id"], str(reply.pk))
        self.assertEqual(rows[0]["match"]["role"], "assistant")
        self.assertIn("核对 Team-42 的原始数据", rows[0]["match"]["excerpt"])
        self.assertLessEqual(len(rows[0]["match"]["excerpt"]), 55)
        self.assertNotIn("hidden-provider", response.content.decode())
        for term in ["内部", "不属于我", "隐藏的", "hidden-provider"]:
            self.assertFalse(self.post(path, {"q":term}).json()["conversations"])
        title = self.post(path, {"q":"Alice 的任务"}).json()["conversations"][0]
        self.assertNotIn("match", title)
        self.assertEqual(self.client.get(path).status_code, 405)
        for term in [" ", "\x00", "字"*201, 42]:
            self.assertEqual(self.post(path, {"q":term}).status_code, 400)

    def test_literal_search_has_one_bounded_batch_for_many_chats(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        path = "/api/conversations/search"
        query = "[甲]+(100%)_"
        for count in (1, 53):
            for _ in range(count):
                chat = Conversation.objects.create(owner=self.alice)
                Message.objects.create(conversation=chat, role="user", content="找到 " + query)
            with CaptureQueriesContext(connection) as capture:
                rows = self.post(path, {"q":query}).json()["conversations"]
            if count == 1:
                small = len(capture)
                self.assertEqual(len(rows), 1)
            else:
                self.assertEqual(len(rows), 50)
                self.assertLessEqual(len(capture), small)
            self.assertTrue(all(row["match"]["excerpt"]=="找到 " + query for row in rows))

    def test_lists_and_overview_are_owner_scoped(self):
        for endpoint in ["projects", "conversations", "memories", "data/overview"]:
            response = self.client.get(f"/api/{endpoint}")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("BOB_SECRET", response.content.decode())
        counts = self.client.get("/api/data/overview").json()["counts"]
        self.assertEqual(counts, {"projects": 1, "conversations": 1, "messages": 1, "tasks": 1, "artifacts": 1, "memories": 1, "quality_rounds": 0, "decision_notes": 0, "answer_feedback": 0})

    def test_foreign_project_access_and_mutation_are_hidden(self):
        url = f"/api/projects/{self.other_project.id}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.post(url, {"title": "修改"}, "patch").status_code, 404)
        self.assertEqual(self.post(url, {"confirm_title": self.other_project.title, "password": self.password}, "delete").status_code, 404)
        self.assertEqual(self.client.get(url + "/export").status_code, 404)
        self.other_project.refresh_from_db()
        self.assertEqual(self.other_project.title, "BOB_SECRET_PROJECT")

    def test_foreign_conversation_and_parent_are_hidden(self):
        url = f"/api/conversations/{self.other_conversation.id}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.post(url, {"content": "侵入"}).status_code, 404)
        self.assertEqual(self.post("/api/conversations", {"title": "嵌入", "project_id": str(self.other_project.id)}).status_code, 404)
        self.assertEqual(self.client.get("/api/conversations", {"project_id": str(self.other_project.id)}).status_code, 404)

    def test_owner_in_payload_never_changes_ownership(self):
        response = self.post("/api/projects", {"title": "新的", "owner": self.bob.pk, "owner_id": self.bob.pk})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Project.objects.get(id=response.json()["project"]["id"]).owner_id, self.alice.pk)
        response = self.post("/api/memories", {"content": "新的记忆", "owner_id": self.bob.pk})
        self.assertEqual(Memory.objects.get(id=response.json()["memory"]["id"]).owner_id, self.alice.pk)

    def test_project_validation_and_patch(self):
        for bad in ["", " ", "a" * 121, 42, None]:
            self.assertEqual(self.post("/api/projects", {"title": bad}).status_code, 400)
        response = self.post(f"/api/projects/{self.project.id}", {"description": "更新"}, "patch")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["project"]["description"], "更新")

    def test_project_delete_requires_confirmation_and_retains_work(self):
        url = f"/api/projects/{self.project.id}"
        self.assertEqual(self.post(url, {}, "delete").status_code, 400)
        response = self.post(url, {"confirm_title": self.project.title, "password": self.password}, "delete")
        self.assertEqual(response.status_code, 204)
        self.conversation.refresh_from_db()
        self.assertIsNone(self.conversation.project_id)
        self.assertTrue(Task.objects.filter(id=self.task.id).exists())

    def test_new_conversation_uses_current_user_and_project(self):
        response = self.post("/api/conversations/", {"project_id": str(self.project.id)})
        self.assertEqual(response.status_code, 201)
        item = Conversation.objects.get(id=response.json()["conversation"]["id"])
        self.assertEqual(item.owner, self.alice)
        self.assertEqual(item.project, self.project)
        self.assertEqual(item.title, "新的任务")

    def test_save_message_creates_waiting_task_without_fake_reply(self):
        response = self.post(f"/api/conversations/{self.conversation.id}", {"content": "帮我制作一个文件"})
        self.assertEqual(response.status_code, 201)
        value = response.json()
        self.assertEqual(value["message"]["role"], "user")
        self.assertEqual(value["task"]["status"], "waiting")
        self.assertEqual(self.conversation.messages.filter(role="assistant").count(), 0)
        self.assertTrue(value["task"]["events"])
        self.assertEqual(Task.objects.get(id=value["task"]["id"]).owner, self.alice)

    def test_a_local_sidebar_title_keeps_original_text_and_an_explicit_rename(self):
        question = "@DeepSeek 现在是下午两点，我现在有这些事情要做，一个半小时背单词，一个小时复习语法，半小时复习马原，半小时背口语。"
        first = {"content":question, "client_message_id":str(uuid.uuid4())}
        data = self.post("/api/conversations", first).json()
        chat = data["conversation"]
        self.assertEqual(chat["title"], "14:00 日程 · 背单词、复习语法等 4 项")
        self.assertEqual(data["message"]["content"], question)
        self.assertEqual(data["task"]["goal"], question)
        results = self.client.get("/api/conversations", {"q": "复习马原"}).json()["conversations"]
        self.assertEqual([row["id"] for row in results], [chat["id"]])
        url = "/api/conversations/" + chat["id"]
        self.assertEqual(self.post(url, {"title":"新的任务", "previous":chat["title"]}, "patch").status_code, 200)
        self.assertEqual(self.post(url, {"content":"改成下午三点开始"}).json()["conversation"]["title"], "新的任务")

    def test_sidebar_titles_handle_addresses_and_multiline_questions_without_rewriting_content(self):
        for question, title in (("@Kimi 介绍一下\n\n山水画", "介绍一下 山水画"),
                                ("比较 Kimi 和千问的特点", "比较 Kimi 和千问的特点"),
                                ("@千问", "@千问"),
                                ("@千问 翻译“看书 30 分钟，休息 10 分钟”", "翻译“看书 30 分钟，休息 10 分钟”")):
            result = self.post("/api/conversations", {"content":question,"client_message_id":str(uuid.uuid4())}).json()
            self.assertEqual(result["conversation"]["title"], title)
            self.assertEqual(result["message"]["content"], question)

    def test_retry_after_a_lost_first_send_or_followup_ack_reuses_exact_message(self):
        first = {'content':'比较两种方案', 'client_message_id':str(uuid.uuid4())}
        result = self.post('/api/conversations', first)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(self.post('/api/conversations', first).status_code, 200)
        conv = Conversation.objects.get(pk=result.json()['conversation']['id'])
        self.assertEqual((conv.tasks.count(), conv.messages.count()), (1, 1))
        followup = {'content':'补充预算', 'client_message_id':str(uuid.uuid4())}
        url = f'/api/conversations/{conv.id}'
        self.assertEqual(self.post(url, followup).status_code, 201)
        self.assertEqual(self.post(url, followup).status_code, 200)
        self.assertEqual(self.post(url, {**followup,'content':'其他问题'}).status_code, 409)
        self.assertEqual(self.post('/api/conversations', first).status_code, 409)
        self.assertEqual((conv.tasks.count(), conv.messages.count(), conv.tasks.first().events.count()), (1, 2, 2))

    def test_chat_edits_only_apply_to_the_selected_field_and_owner(self):
        url = f"/api/conversations/{self.conversation.id}"
        move = {"project_id": None, "previous": str(self.project.id)}
        rename = {"title": "  复习计划  ", "previous": self.conversation.title}
        other = f"/api/conversations/{self.other_conversation.id}"
        self.assertEqual(self.post(other, rename, "patch").status_code, 404)
        self.assertEqual(self.post(url, {**move, "project_id": str(self.other_project.id)}, "patch").status_code, 404)
        moved = self.post(url, move, "patch").json()
        self.assertIsNone(moved["conversation"]["project_id"])
        self.assertEqual(moved["previous_updated_at"], self.conversation.updated_at.isoformat())
        # A rename from the original tab must keep the newer project assignment.
        renamed = self.post(url, rename, "patch").json()
        self.assertEqual(renamed["previous_updated_at"], moved["conversation"]["updated_at"])
        chat = renamed["conversation"]
        self.assertEqual(chat["title"], "复习计划")
        self.assertIsNone(chat["project_id"])
        self.assertEqual(self.post(url, {**rename, "title": "旧名称"}, "patch").status_code, 409)
        self.assertEqual(self.post(url, rename, "patch").status_code, 200)
        self.assertEqual(self.post(url, {"project_id": str(self.project.id), "previous": None}, "patch").status_code, 200)
        self.assertEqual(self.post(url, {"project_id": None, "previous": None}, "patch").status_code, 409)
        detail = self.client.get(url).json()
        self.assertEqual(detail["conversation"]["project_id"], str(self.project.id))
        self.assertEqual(detail["conversation"]["title"], "复习计划")
        self.assertEqual([row["content"] for row in detail["messages"]], ["我的需求"])
        self.assertEqual([row["id"] for row in detail["tasks"]], [str(self.task.id)])
        self.other_conversation.refresh_from_db()
        self.assertEqual(self.other_conversation.title, "BOB_SECRET_CHAT")

    def test_create_and_file_an_unassigned_chat_once(self):
        chat = Conversation.objects.create(owner=self.alice, title="短文复述")
        url = f"/api/conversations/{chat.pk}"
        move = {"new_project": "暑期计划", "previous": None}
        for invalid in ({**move, "previous": "other"}, {**move, "new_project": "  "}, {**move, "new_project": "a\nb"}):
            self.assertEqual(self.post(url, invalid, "patch").status_code, 400)
        result = self.post(url, move, "patch").json()
        project = result["project"]["id"]
        self.assertEqual(result["conversation"]["project_id"], project)
        self.assertEqual(self.post(url, move, "patch").json()["project"]["id"], project)
        self.assertEqual(self.post(url, {**move, "new_project": "秋季计划"}, "patch").status_code, 409)
        self.assertEqual(Project.objects.filter(owner=self.alice).count(), 2)
        self.assertEqual(Project.objects.get(pk=project, owner=self.alice).title, "暑期计划")

    def test_pin_order_is_stable_across_replays_and_retitles(self):
        newer = Conversation.objects.create(owner=self.alice, title="新对话")
        def order():
            return [c["title"] for c in self.client.get("/api/conversations?summary=1").json()["conversations"]]

        url = f"/api/conversations/{self.conversation.id}"
        pin = {"pinned": True, "previous": False}
        self.assertEqual(order(), ["新对话", self.conversation.title])
        self.assertTrue(self.post(url, pin, "patch").json()["conversation"]["pinned"])
        self.conversation.refresh_from_db()
        pinned_at = self.conversation.pinned_at
        self.assertEqual(order(), [self.conversation.title, "新对话"])
        self.assertEqual(self.post(f"/api/conversations/{newer.id}", pin, "patch").status_code, 200)
        self.assertEqual(self.post(url, pin, "patch").status_code, 200)
        self.assertEqual(self.post(url, {"title": "改名", "previous": self.conversation.title}, "patch").status_code, 200)
        self.assertEqual(order(), ["新对话", "改名"])
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.pinned_at, pinned_at)
        self.assertEqual(self.post(url, {"pinned": False, "previous": False}, "patch").status_code, 409)
        self.assertFalse(self.post(url, {"pinned": False, "previous": True}, "patch").json()["conversation"]["pinned"])
        self.assertEqual(order(), ["新对话", "改名"])
        self.conversation.refresh_from_db()
        self.assertIsNone(self.conversation.pinned_at)

    def test_chat_edits_require_a_single_valid_setting(self):
        url = f"/api/conversations/{self.conversation.id}"
        for setting in ({"pinned": 1}, {"pinned": "false"}, {"title": "    "}, {"title": "a\nb"},
                        {"title": "长" * 121}, {"project_id": "invalid"}, {"title": "a", "pinned": True},
                        {"pinned": True, "owner": str(self.bob.pk)}, {}):
            with self.subTest(setting=setting):
                self.assertEqual(self.post(url, {"previous": self.conversation.title, **setting}, "patch").status_code, 400)
        self.assertEqual(self.post(url, {"title": "题目"}, "patch").status_code, 400)
        self.assertEqual(self.post(url, {"pinned": True, "previous": 0}, "patch").status_code, 409)
        self.conversation.refresh_from_db()
        self.assertIsNone(self.conversation.pinned_at)
        self.assertEqual(self.conversation.title, "Alice 的任务")

    def test_sidebar_summary_batches_owned_links_without_materials_or_cases(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        url = "/api/conversations?summary=1"
        with CaptureQueriesContext(connection) as small:
            links = self.client.get(url).json()["conversations"]
        self.assertEqual(links, [{"id": str(self.conversation.pk), "project_id": str(self.project.pk), "pinned": False,
                                  "title": self.conversation.title}])
        Conversation.objects.bulk_create([
            Conversation(owner=self.alice, title=f"对话 {i}") for i in range(30)
        ])
        with CaptureQueriesContext(connection) as large:
            more = self.client.get(url).json()["conversations"]
        self.assertEqual(len(more), 31)
        self.assertLessEqual(len(large), len(small))
        self.assertFalse(any("sourcematerial" in entry["sql"].lower() for entry in large))
        self.assertEqual(self.client.get(url + "&project_id=" + str(self.project.pk)).json()["conversations"], links)
        self.assertEqual(self.client.get(url + "&project_id=" + str(self.other_project.pk)).status_code, 404)
        self.assertIn("sources_revision", self.client.get("/api/conversations").json()["conversations"][0])

    def test_supplement_reuses_active_task_and_keeps_history(self):
        url = f"/api/conversations/{self.conversation.id}"
        first = self.post(url, {"content": "第一条需求"}).json()
        second = self.post(url, {"content": "补充第二条需求"}).json()
        self.assertEqual(first["task"]["id"], second["task"]["id"])
        task = Task.objects.get(id=second["task"]["id"])
        self.assertEqual(task.goal, "补充第二条需求")
        self.assertEqual(task.events.count(), 2)
        self.assertEqual(self.conversation.messages.filter(role="user").count(), 3)

    def test_running_task_rejects_supplement_atomically(self):
        Task.objects.create(owner=self.alice, conversation=self.conversation, goal="正在执行", status="running")
        before = self.conversation.messages.count()
        response = self.post(f"/api/conversations/{self.conversation.id}", {"content": "补充"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.conversation.messages.count(), before)

    def test_supplement_to_paused_task_does_not_resume_execution(self):
        task = Task.objects.create(owner=self.alice, conversation=self.conversation, goal="暂停前", status="paused")
        response = self.post(f"/api/conversations/{self.conversation.id}", {"content": "暂停时补充"})
        self.assertEqual(response.status_code, 201)
        task.refresh_from_db()
        self.assertEqual(task.status, "paused")
        self.assertEqual(task.goal, "暂停时补充")

    def test_stale_task_cannot_overwrite_new_running_execution(self):
        import uuid
        task = Task.objects.create(owner=self.alice, conversation=self.conversation, goal="旧需求", status="waiting")
        execution_id = uuid.uuid4()
        Task.objects.filter(id=task.id).update(status="running", execution_id=execution_id)
        with self.assertRaises(APIError) as error:
            revise_task(task, "新需求")
        self.assertEqual(error.exception.status, 409)
        task.refresh_from_db()
        self.assertEqual(task.status, "running")
        self.assertEqual(task.execution_id, execution_id)
        self.assertEqual(task.goal, "旧需求")

    def test_concurrent_task_change_rolls_back_the_saved_message(self):
        Task.objects.create(owner=self.alice, conversation=self.conversation, goal="旧需求", status="waiting")
        before = self.conversation.messages.count()
        with patch("workspace.views.revise_task", side_effect=APIError("状态已变化", 409)):
            response = self.post(f"/api/conversations/{self.conversation.id}", {"content": "冲突中的补充"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.conversation.messages.count(), before)

    def test_conversation_detail_includes_task_events_and_artifact_metadata(self):
        response = self.client.get(f"/api/conversations/{self.conversation.id}")
        value = response.json()
        self.assertEqual(value["tasks"][0]["events"][0]["content"], "已检查我的文件")
        self.assertEqual(value["tasks"][0]["artifacts"][0]["name"], "note.txt")
        self.assertNotIn("content", value["tasks"][0]["artifacts"][0])

    def test_conversation_batches_old_rounds_and_filters_misowned_artifacts(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from delivery.models import TeamRun

        url = f"/api/conversations/{self.conversation.id}"

        def add_round(task):
            TeamRun.objects.create(task=task, execution_id=uuid.uuid4(), status="completed", team_revision="test")

        add_round(self.task)
        with CaptureQueriesContext(connection) as first:
            self.assertEqual(self.client.get(url).status_code, 200)
        for index in range(3):
            task = Task.objects.create(owner=self.alice, conversation=self.conversation,
                                       status="completed", goal=f"历史问题 {index}")
            add_round(task)
        Artifact.objects.create(owner=self.bob, task=task, name="private.txt", content="other owner")
        with CaptureQueriesContext(connection) as history:
            tasks = self.client.get(url).json()["tasks"]
        self.assertEqual(len(tasks), 4)
        self.assertEqual(sum(len(t["runs"]) for t in tasks), 4)
        self.assertEqual([a["name"] for t in tasks for a in t["artifacts"]], ["note.txt"])
        self.assertEqual(len(history), len(first))

    def test_foreign_memories_cannot_be_edited_or_deleted(self):
        url = f"/api/memories/{self.other_memory.id}"
        self.assertEqual(self.post(url, {"content": "更改"}, "patch").status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(Memory.objects.filter(id=self.other_memory.id).exists())

    def test_own_memory_update_and_delete_are_real(self):
        url = f"/api/memories/{self.memory.id}"
        self.assertEqual(self.post(url, {"content": "新记忆"}, "patch").status_code, 200)
        self.memory.refresh_from_db()
        self.assertEqual(self.memory.content, "新记忆")
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(Memory.objects.filter(id=self.memory.id).exists())

    def test_old_memory_form_cannot_change_or_remove_a_newer_correction(self):
        url = f"/api/memories/{self.memory.id}"
        revision = self.memory.updated_at.isoformat()
        result = self.post(url, {"content": "修正后的记录", "previous_updated_at": revision}, "patch")
        self.assertEqual(result.status_code, 200)
        for operation in ("patch", "delete"):
            stale = {"previous_updated_at": revision}
            if operation == "patch":
                stale["content"] = "过期的草稿"
            self.assertEqual(self.post(url, stale, operation).status_code, 409)
            self.memory.refresh_from_db()
            self.assertEqual(self.memory.content, "修正后的记录")
        current = result.json()["memory"]["updated_at"]
        self.assertEqual(self.post(url, {"previous_updated_at": current}, "delete").status_code, 204)

    def test_personal_export_is_complete_and_excludes_other_user_and_secrets(self):
        response = self.client.get("/api/data/export")
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        content = response.content.decode()
        self.assertNotIn("BOB_SECRET", content)
        self.assertNotIn(self.alice.password, content)
        self.assertNotIn("password", content)
        self.assertNotIn("session_key", content)
        data = response.json()
        self.assertEqual(data["artifacts"][0]["content"], "我的成果内容")
        self.assertEqual(len(data["task_events"]), 1)
        self.assertEqual(len(data["memories"]), 1)

    def test_project_export_excludes_unrelated_personal_work_and_memory(self):
        extra = Conversation.objects.create(owner=self.alice, title="无项目的聊天")
        Message.objects.create(conversation=extra, role="user", content="不属于此项目")
        response = self.client.get(f"/api/projects/{self.project.id}/export")
        data = response.json()
        self.assertEqual(data["scope"], "project")
        self.assertEqual(len(data["conversations"]), 1)
        self.assertNotIn("memories", data)
        self.assertNotIn("不属于此项目", response.content.decode())

    def test_retention_policy_rejects_bool_string_and_unsupported_values(self):
        for bad in [True, False, "30", 1, -1, 31, None, []]:
            response = self.post("/api/data/policy", {"retention_days": bad})
            self.assertEqual(response.status_code, 400)
        self.assertFalse(DataPolicy.objects.filter(user=self.alice).exists())
        response = self.post("/api/data/policy", {"retention_days": 30, "user": self.bob.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DataPolicy.objects.get(user=self.alice).retention_days, 30)
        self.assertFalse(DataPolicy.objects.filter(user=self.bob).exists())
        self.assertEqual(response.json()["policy"]["execution"], "manual")

    def test_automatic_retention_requires_explicit_opt_in(self):
        url = '/api/data/policy'
        self.assertEqual(self.post(url, {'retention_days': 30, 'auto_cleanup': True}).status_code, 400)
        self.assertEqual(self.post(url, {'retention_days': 0, 'auto_cleanup': True, 'confirm_auto_cleanup': True}).status_code, 400)
        response = self.post(url, {'retention_days': 30, 'auto_cleanup': True, 'confirm_auto_cleanup': True})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['policy']['auto_cleanup'])
        self.assertEqual(response.json()['policy']['execution'], 'automatic')
        self.assertEqual(self.post(url, {'retention_days': 30}).json()['policy']['execution'], 'manual')

    def test_deletion_request_needs_password_and_is_trackable_and_idempotent(self):
        url = "/api/data/deletion-requests"
        for data in [{}, {"confirm": True, "password": "wrong"}, {"password": self.password}]:
            self.assertEqual(self.post(url, data).status_code, 400)
        one = self.post(url, {"confirm": True, "password": self.password})
        two = self.post(url, {"confirm": True, "password": self.password})
        self.assertEqual(one.status_code, 201)
        self.assertEqual(two.status_code, 200)
        self.assertEqual(one.json()["deletion_request"]["id"], two.json()["deletion_request"]["id"])
        self.assertEqual(self.client.get(url).json()["deletion_requests"][0]["status"], "pending")
        self.assertTrue(get_user_model().objects.get(pk=self.alice.pk).is_active)
        self.assertTrue(Conversation.objects.filter(id=self.conversation.id).exists())

    def test_deletion_request_cancel_is_owner_scoped_and_transitions_once(self):
        own = DeletionRequest.objects.create(user=self.alice)
        other = DeletionRequest.objects.create(user=self.bob)
        self.assertEqual(self.post(f"/api/data/deletion-requests/{other.id}/cancel", {}).status_code, 404)
        url = f"/api/data/deletion-requests/{own.id}/cancel"
        self.assertEqual(self.post(url, {}).status_code, 200)
        self.assertEqual(self.post(url, {}).status_code, 409)
        own.refresh_from_db()
        self.assertEqual(own.status, "cancelled")
        self.assertIsNotNone(own.processed_at)
        self.assertEqual(DeletionRequest.objects.get(pk=other.pk).status, "pending")

    def test_bad_json_and_uuid_return_client_errors(self):
        self.assertEqual(self.client.post("/api/projects", "{", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/projects", "[]", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/projects", {"title": "form"}).status_code, 415)
        self.assertEqual(self.post("/api/conversations", {"project_id": "bad-id"}).status_code, 400)

    def test_csrf_is_required_for_browser_mutations(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.alice)
        response = browser.post("/api/projects", json.dumps({"title": "missing csrf"}), content_type="application/json")
        self.assertEqual(response.status_code, 403)

    def test_retention_dry_run_does_not_delete_and_apply_is_scoped(self):
        DataPolicy.objects.create(user=self.alice, retention_days=30)
        DataPolicy.objects.create(user=self.bob, retention_days=30)
        old = timezone.now() - timedelta(days=60)
        Conversation.objects.filter(id__in=[self.conversation.id, self.other_conversation.id]).update(updated_at=old)
        output = StringIO()
        call_command("purge_expired", user_email=self.alice.email, stdout=output)
        self.assertIn("1", output.getvalue())
        self.assertTrue(Conversation.objects.filter(id=self.conversation.id).exists())
        call_command("purge_expired", apply=True, user_email=self.alice.email, stdout=StringIO())
        self.assertFalse(Conversation.objects.filter(id=self.conversation.id).exists())
        self.assertFalse(Task.objects.filter(id=self.task.id).exists())
        self.assertTrue(Conversation.objects.filter(id=self.other_conversation.id).exists())
        self.assertTrue(Project.objects.filter(id=self.project.id).exists())
        self.assertTrue(Memory.objects.filter(id=self.memory.id).exists())

    def test_retention_preserves_active_tasks_and_manual_policy(self):
        DataPolicy.objects.create(user=self.alice, retention_days=30)
        old = timezone.now() - timedelta(days=60)
        Conversation.objects.filter(id__in=[self.conversation.id, self.other_conversation.id]).update(updated_at=old)
        Task.objects.create(owner=self.alice, conversation=self.conversation, goal="未完成", status="paused")
        call_command("purge_expired", apply=True, stdout=StringIO())
        self.assertTrue(Conversation.objects.filter(id=self.conversation.id).exists())
        self.assertTrue(Conversation.objects.filter(id=self.other_conversation.id).exists())

    def test_automatic_cleanup_only_removes_opted_in_expired_conversations(self):
        from .deletion import record_fingerprint
        DataPolicy.objects.create(user=self.alice, retention_days=30, auto_cleanup=True)
        DataPolicy.objects.create(user=self.bob, retention_days=30)
        old = timezone.now() - timedelta(days=60)
        Conversation.objects.filter(id__in=[self.conversation.id, self.other_conversation.id]).update(updated_at=old)
        call_command('purge_expired', apply=True, automatic_only=True, stdout=StringIO())
        self.assertFalse(Conversation.objects.filter(id=self.conversation.id).exists())
        self.assertTrue(Conversation.objects.filter(id=self.other_conversation.id).exists())
        self.assertTrue(RecordDeletionReceipt.objects.filter(kind='conversation',
            object_digest=record_fingerprint('conversation', self.conversation.id)).exists())

    def test_project_delete_throttles_failed_passwords_and_bounds_password_length(self):
        url = f"/api/projects/{self.project.id}"
        overlong = self.client.delete(
            url,
            json.dumps({"confirm_title": self.project.title, "password": "x" * 1025}),
            content_type="application/json",
        )
        self.assertEqual(overlong.status_code, 400)
        for _ in range(5):
            wrong = self.client.delete(
                url,
                json.dumps({"confirm_title": self.project.title, "password": "wrong-password"}),
                content_type="application/json",
            )
            self.assertEqual(wrong.status_code, 400)
        throttled = self.client.delete(
            url,
            json.dumps({"confirm_title": self.project.title, "password": "wrong-password"}),
            content_type="application/json",
        )
        self.assertEqual(throttled.status_code, 429)
        self.assertTrue(Project.objects.filter(id=self.project.id).exists())
