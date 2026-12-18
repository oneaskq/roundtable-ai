import re

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse


class AboutPageTests(SimpleTestCase):
    def test_root_introduces_roundtable_before_offering_web_and_mobile(self):
        self.assertEqual(reverse('about'), '/')
        page = self.client.get('/')
        self.assertTemplateUsed(page, 'about.html')
        self.assertTemplateNotUsed(page, 'app.html')
        self.assertContains(page, '同一张圆桌。')
        self.assertContains(page, 'class="header-app" href="/app/">进入网页版')
        self.assertContains(page, 'class="action primary" href="/app/">进入网页版')
        self.assertContains(page, 'class="action secondary" href="/download/"')
        self.assertContains(page, 'href="#example">查看讨论示例')
        self.assertRegex(page.content.decode(), r'href="mailto:oneaskq@gmail\.com(?:\?[^"]*)?"')
        self.assertNotContains(page, '/api/')
        self.assertNotContains(page, '/static/app.js')

    def test_web_app_has_its_own_url_and_can_return_to_the_site(self):
        self.assertEqual(reverse('home'), '/app/')
        self.assertEqual(settings.LOGIN_URL, reverse('home'))
        page = self.client.get('/app/')
        self.assertTemplateUsed(page, 'app.html')
        self.assertTemplateNotUsed(page, 'about.html')
        self.assertContains(page, 'id="guest-question"')
        self.assertContains(page, 'class="guest-about" href="/"')
        self.assertIn(settings.CSRF_COOKIE_NAME, page.cookies)

    def test_old_about_links_keep_the_query_and_let_the_browser_inherit_the_fragment(self):
        self.assertRedirects(self.client.get('/about/'), '/', status_code=302)
        self.assertRedirects(self.client.get('/about/?from=share&next=outside.invalid'),
                             '/?from=share&next=outside.invalid', status_code=302)

    def test_public_copy_does_not_promise_a_fixed_model_roster(self):
        page = self.client.get('/')
        self.assertContains(page, '当前可用的 AI')
        self.assertNotContains(page, '/static/icons/')
        self.assertNotRegex(page.content.decode(), r'(?i)deepseek|kimi|qwen|千问|两到三个 AI')

    def test_public_walkthrough_checks_a_draft_and_keeps_the_decision_example_in_app(self):
        page = self.client.get('/')
        self.assertContains(page, '通用 AI 助手')
        self.assertContains(page, '多个 AI 一起查错补漏')
        self.assertContains(page, '检查汇报稿')
        self.assertContains(page, '建议改为')
        self.assertContains(page, '选两位时有一位核验成稿')
        self.assertContains(page, '另两位分别对照原要求检查成稿')
        self.assertContains(page, '仍未通过则保留草稿')
        self.assertContains(page, '不同模型也可能漏掉同一个错误')
        self.assertContains(page, '已有回答也能点「导出文件」')
        self.assertContains(page, '编辑文字并重新排版')
        self.assertContains(page, '新文件不保留原版式、图片和表格结构')
        app = self.client.get('/app/')
        self.assertContains(app, '通用 AI 助手')
        self.assertContains(app, '暂缓全面上线')
        self.assertContains(app, '今天想完成什么？', count=2)
        for task in ('做课堂作业', '写汇报提纲', '检查初稿', '比较选择'):
            self.assertContains(app, f'>{task}</button>')

    def test_product_and_public_page_share_the_walkthrough_and_circle(self):
        for url in ('/', '/app/'):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertTemplateUsed(page, 'conversion_example.html')
                self.assertContains(page, 'class="roundtable-logo"', count=3 if url == '/' else None)
                self.assertContains(page, 'favicon.svg?v=4')
                self.assertContains(page, 'discussion-example.css')
                self.assertContains(page, 'discussion-example.js')
                self.assertContains(page, 'id="demo-share"', count=1)
                self.assertContains(page, 'name="example-case"', count=3)
                self.assertNotContains(page, '两份实习，')
                self.assertNotContains(page, '实习选择示例')
                self.assertNotContains(page, 'href="#mark"')

    def test_about_assets_are_available_and_included_in_docker(self):
        html = self.client.get('/').content.decode()
        assets = set(re.findall(r'(?:href|src)="/static/([^"?#]+)', html))
        self.assertIn('about/roundtable.webp', assets)
        self.assertTrue(any(asset.endswith('.css') for asset in assets))
        self.assertTrue(any(asset.endswith('.js') for asset in assets))

        rules = (settings.BASE_DIR / '.dockerignore').read_text('utf-8').splitlines()
        includes = [line[1:] for line in rules if line.startswith('!static/')]
        bundled = {p.relative_to(settings.BASE_DIR).as_posix()
                   for rule in includes for p in settings.BASE_DIR.glob(rule, case_sensitive=True) if p.is_file()}
        for asset in sorted(assets):
            with self.subTest(asset=asset):
                self.assertIsNotNone(finders.find(asset))
                self.assertIn('static/' + asset, bundled)
