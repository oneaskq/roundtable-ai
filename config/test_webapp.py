from pathlib import PurePosixPath

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse
from PIL import Image


class HomeScreenAppTests(SimpleTestCase):
    def test_installation_and_launch_pages_share_an_identity(self):
        for path in ('/app/', '/download/'):
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertTemplateUsed(page, 'mobile_head.html')
                self.assertContains(page, 'rel="manifest" href="/manifest.webmanifest"', count=1)
                self.assertContains(page, 'rel="apple-touch-icon" sizes="180x180" '
                                          'href="/static/icons/roundtable-180.png"')
                self.assertContains(page, 'name="apple-mobile-web-app-capable" content="yes"')
                self.assertContains(page, 'data-worker="/sw.js"')

    def test_manifest_preserves_original_id_and_scope_but_launches_the_workspace(self):
        response = self.client.get(reverse('mobile_manifest'), {'next': '/api/'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/manifest+json')
        manifest = response.json()
        self.assertEqual(manifest['short_name'], '圆桌')
        self.assertEqual(manifest['display'], 'standalone')
        self.assertEqual(manifest['id'], '/')
        self.assertEqual(manifest['scope'], '/')
        self.assertEqual(manifest['start_url'], '/app/')
        self.assertTemplateUsed(self.client.get(manifest['start_url']), 'app.html')

        icons = manifest['icons']
        self.assertTrue({('192x192', 'any'), ('512x512', 'any'), ('512x512', 'maskable')}
                        <= {(i['sizes'], i['purpose']) for i in icons})
        rules = (settings.BASE_DIR / '.dockerignore').read_text('utf-8').splitlines()
        includes = [line[1:] for line in rules if line.startswith('!static/')]
        bundled = {p.relative_to(settings.BASE_DIR).as_posix()
                   for rule in includes for p in settings.BASE_DIR.glob(rule, case_sensitive=True) if p.is_file()}
        for icon in icons + [{'src': '/static/icons/roundtable-180.png', 'sizes': '180x180'}]:
            with self.subTest(icon=icon):
                path = PurePosixPath(icon['src'].lstrip('/'))
                self.assertIn(path.as_posix(), bundled)
                with Image.open(finders.find(str(path.relative_to('static')))) as image:
                    self.assertEqual(image.format, 'PNG')
                    self.assertEqual('%dx%d' % image.size, icon['sizes'])
                    self.assertEqual(image.convert('RGBA').getextrema()[3], (255, 255))

    def test_root_worker_is_javascript_and_revalidates(self):
        path = reverse('mobile_worker')
        self.assertEqual(path, '/sw.js')
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/javascript; charset=utf-8')
        self.assertEqual(response['Cache-Control'], 'no-cache')
        self.assertIn(b'addEventListener("fetch"', b''.join(response.streaming_content))
        self.assertEqual(self.client.post(path).status_code, 405)
        self.assertEqual(self.client.post(reverse('mobile_manifest')).status_code, 405)
