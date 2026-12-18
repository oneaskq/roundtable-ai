from django.test import SimpleTestCase, override_settings
from django.urls import reverse


@override_settings(ALLOWED_HOSTS=['yuanzhuo-ai.com', 'testserver'])
class MobileDownloadTests(SimpleTestCase):
    host = 'yuanzhuo-ai.com'

    def test_visitors_and_signed_in_users_can_find_installation(self):
        self.assertEqual(reverse('download'), '/download/')
        for path, count in [('/', 1), ('/app/', 2)]:
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertContains(page, 'href="/download/"', count=count)
                self.assertContains(page, '下载手机版', count=count)

    def test_official_install_page_is_public_and_web_only(self):
        page = self.client.get('/download/?next=outside.invalid', secure=True, HTTP_HOST=self.host)
        for text in ('添加到主屏幕', 'Safari', 'Chrome', '/static/mobile/download.svg',
                     'yuanzhuo-ai.com/download/', 'class="brand" href="/"',
                     'class="open" href="/app/">进入网页版', '网页 App'):
            self.assertContains(page, text)
        for text in ('outside.invalid', '.apk', '/api/', 'app.js', 'itunes.apple.com'):
            self.assertNotContains(page, text)
        self.assertEqual(self.client.post('/download/').status_code, 405)

    def test_self_hosting_does_not_advertise_or_delegate_to_the_official_app(self):
        for secure, host in [(False, self.host), (True, 'testserver')]:
            self.assertNotContains(self.client.get('/download/', secure=secure, HTTP_HOST=host),
                                   'mobile/download.svg')
            self.assertEqual(self.client.get('/.well-known/assetlinks.json', secure=secure,
                                             HTTP_HOST=host).status_code, 404)
        response = self.client.get('/.well-known/assetlinks.json', secure=True, HTTP_HOST=self.host)
        target = response.json()[0]['target']
        self.assertEqual(target['package_name'], 'com.yuanzhuo_ai.roundtable')
        self.assertRegex(target['sha256_cert_fingerprints'][0], r'^(?:[0-9A-F]{2}:){31}[0-9A-F]{2}$')
