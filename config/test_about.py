import re
from pathlib import PurePosixPath

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse


class AboutPageTests(SimpleTestCase):
    def test_guest_can_visit_about_contact_and_return_to_the_app(self):
        self.assertEqual(reverse('about'), '/about/')
        self.assertContains(self.client.get('/'), 'href="/about/"')

        page = self.client.get('/about/')
        self.assertContains(page, '圆桌')
        self.assertContains(page, 'href="/"')
        self.assertRegex(page.content.decode(), r'href="mailto:oneaskq@gmail\.com(?:\?[^"]*)?"')
        self.assertNotContains(page, '/api/')
        self.assertNotContains(page, '/static/app.js')

    def test_public_copy_does_not_promise_a_fixed_model_roster(self):
        page = self.client.get('/about/')
        self.assertContains(page, '当前可用的 AI')
        self.assertNotContains(page, '/static/icons/')
        self.assertNotRegex(page.content.decode(), r'(?i)deepseek|kimi|qwen|千问|两到三个 AI')

    def test_product_and_public_page_share_the_walkthrough_and_circle(self):
        for url in ('/', '/about/'):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertTemplateUsed(page, 'conversion_example.html')
                self.assertContains(page, 'class="roundtable-logo"', count=3 if url == '/about/' else None)
                self.assertContains(page, 'favicon.svg?v=4')
                self.assertContains(page, 'discussion-example.css')
                self.assertContains(page, 'discussion-example.js')
                self.assertContains(page, 'id="demo-share"', count=1)
                self.assertContains(page, 'name="example-case"', count=3)
                self.assertNotContains(page, '两份实习，')
                self.assertNotContains(page, '实习选择示例')
                self.assertNotContains(page, 'href="#mark"')

    def test_about_assets_are_available_and_included_in_docker(self):
        html = self.client.get('/about/').content.decode()
        assets = set(re.findall(r'(?:href|src)="/static/([^"?#]+)', html))
        self.assertIn('about/roundtable.webp', assets)
        self.assertTrue(any(asset.endswith('.css') for asset in assets))
        self.assertTrue(any(asset.endswith('.js') for asset in assets))

        rules = (settings.BASE_DIR / '.dockerignore').read_text('utf-8').splitlines()
        includes = [line[1:] for line in rules if line.startswith('!static/')]
        for asset in sorted(assets):
            with self.subTest(asset=asset):
                self.assertIsNotNone(finders.find(asset))
                path = PurePosixPath('static', asset)
                self.assertTrue(any(path.full_match(pattern) for pattern in includes))
