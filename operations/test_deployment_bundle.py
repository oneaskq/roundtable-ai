"""Static and configuration verification for the production Docker deployment bundle."""
import re
from hashlib import sha256
from importlib.metadata import PackageNotFoundError
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import SimpleTestCase

from delivery.catalog import ALL_CAPABILITIES, IMPLEMENTED
from operations.locked_dependencies import up_to_date
from operations.production import production_values
from operations.readiness import build_release_report


BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_env_file(path):
    entries = {}
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        entries[key.strip()] = value.strip()
    return entries


class DeploymentBundleTests(SimpleTestCase):
    def test_local_startup_detects_missing_and_outdated_pinned_packages(self):
        with patch.object(Path, 'read_text', return_value='# list\nDjango==5.2\nreportlab==4.5 # PDF'):
            for installed, ok in ((['5.2', '4.5'], True), (['5.2', '4.4'], False),
                                  (['5.2', PackageNotFoundError('reportlab')], False)):
                with patch('operations.locked_dependencies.version', side_effect=installed):
                    self.assertIs(up_to_date(), ok)

    def test_public_login_label_and_local_preview_are_distinct(self):
        with self.settings(ENVIRONMENT='production'):
            page = self.client.get('/app/')
            self.assertContains(page, '圆桌 · 内测版')
            self.assertNotContains(page, '本地内测')
            self.assertNotContains(page, 'site-filing')  # Supplied by the site's proxy.
        with self.settings(ENVIRONMENT='development'):
            self.assertContains(self.client.get('/app/'), '圆桌 · 本地内测')
        with self.settings(ENVIRONMENT='production', REGISTRATION_MODE='open', UNLIMITED_HOURLY=True):
            page = self.client.get('/app/')
            self.assertContains(page, '圆桌 · 公开试用')
            self.assertContains(page, 'data-open-trial="true"')
            self.assertContains(page, '不限次数，无需个人密钥')
            self.assertNotContains(page, '配置模型.cmd')

    def test_required_deployment_files_exist(self):
        expected = [
            BASE_DIR / '.dockerignore',
            BASE_DIR / 'Dockerfile',
            BASE_DIR / 'docker-compose.yml',
            BASE_DIR / 'docker-compose.override.yml',
            BASE_DIR / 'deployment' / 'Caddyfile',
            BASE_DIR / 'deployment' / 'entrypoint.sh',
            BASE_DIR / 'deployment' / 'bootstrap.sh',
            BASE_DIR / 'deployment' / 'production.env.example',
            BASE_DIR / 'docs' / 'deployment.md',
        ]
        for path in expected:
            self.assertTrue(path.is_file(), f'Missing deployment file: {path.name}')

    def test_shell_scripts_use_lf_line_endings(self):
        for script in (BASE_DIR / 'deployment' / 'entrypoint.sh',
                       BASE_DIR / 'deployment' / 'bootstrap.sh'):
            raw = script.read_bytes()
            self.assertNotIn(b'\r\n', raw, f'{script.name} must use LF line endings for Linux containers')
            self.assertTrue(raw.startswith(b'#!/bin/sh\n'))

    def test_dockerfile_follows_non_root_and_production_invariants(self):
        dockerfile = (BASE_DIR / 'Dockerfile').read_text(encoding='utf-8')
        self.assertIn('DJANGO_SETTINGS_MODULE=config.production_settings', dockerfile)
        self.assertIn('ROUNDTABLE_ENV=production', dockerfile)
        self.assertIn('requirements-production.txt', dockerfile)
        self.assertIn('tesseract-ocr', dockerfile)
        self.assertIn('USER roundtable', dockerfile)
        self.assertIn('ENTRYPOINT ["/app/deployment/entrypoint.sh"]', dockerfile)

    def test_dockerignore_and_gitignore_exclude_secrets_and_local_state(self):
        rules = [line.strip() for line in (BASE_DIR / '.dockerignore').read_text(encoding='utf-8').splitlines()
                 if line.strip() and not line.startswith('#')]
        self.assertEqual(rules[0], '**')
        roots = {rule[1:].split('/')[0] for rule in rules if rule.startswith('!')}
        self.assertEqual(roots, {'requirements.lock', 'requirements-production.txt', 'manage.py',
                                 'accounts', 'config', 'delivery', 'operations', 'workspace',
                                 'templates', 'static', 'deployment'})
        self.assertEqual([rule for rule in rules if rule.startswith('!deployment')],
                         ['!deployment/entrypoint.sh'])
        dockerfile = (BASE_DIR / 'Dockerfile').read_text(encoding='utf-8')
        self.assertNotIn('COPY . .', dockerfile)
        gitignore = (BASE_DIR / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('.env.*', gitignore)
        self.assertIn('/deployment/certs/', gitignore)

    def test_server_document_assets_and_their_licenses_ship_together(self):
        rules = (BASE_DIR / '.dockerignore').read_text('utf-8').splitlines()
        for asset in ('delivery/office/fonts/NotoSansSC-Regular.ttf', 'delivery/office/fonts/OFL.txt',
                      'workspace/vendor/slideaudit/LICENSE'):
            self.assertIn('!' + asset, rules)
            self.assertGreater((BASE_DIR / asset).stat().st_size, 0)
        # PDF output depends on this exact CJK font. A missing font can go
        # unnoticed until the first user requests a document in production.
        font = BASE_DIR / 'delivery/office/fonts/NotoSansSC-Regular.ttf'
        self.assertEqual(sha256(font.read_bytes()).hexdigest(),
                         '450625c8d46ab3df97b7904ded955ec2746d17ec76740cb1e91d1ba63a0f89af')
        self.assertNotIn('!.runtime/', '\n'.join(rules))

    def test_app_assets_are_in_the_static_build_allowlist(self):
        # Check the project's simple include globs. The image smoke test also
        # checks the resulting files after Docker applies its own ignore rules.
        patterns = [line[1:] for line in (BASE_DIR / '.dockerignore').read_text('utf-8').splitlines()
                    if line.startswith('!static/')]
        bundled = {p.relative_to(BASE_DIR).as_posix()
                   for pattern in patterns for p in BASE_DIR.glob(pattern, case_sensitive=True) if p.is_file()}
        page = self.client.get('/app/').content.decode()
        assets = set(re.findall(r'"(/static/[^"?]+)', page))
        self.assertIn('/static/mode-picker.js', assets)
        for logo in ('deepseek.png', 'kimi.svg', 'qwen.png'):
            self.assertIn('/static/icons/' + logo, assets)
        for asset in sorted(assets):
            with self.subTest(asset=asset):
                relative = PurePosixPath(asset.lstrip('/'))
                self.assertTrue((BASE_DIR / relative).is_file())
                self.assertIn(relative.as_posix(), bundled)

    def test_entrypoint_and_caddyfile_cover_web_worker_static_and_headers(self):
        entrypoint = (BASE_DIR / 'deployment' / 'entrypoint.sh').read_text(encoding='utf-8')
        self.assertIn('collectstatic --noinput', entrypoint)
        self.assertIn('gunicorn config.wsgi:application', entrypoint)
        self.assertIn('run_team_worker', entrypoint)
        self.assertIn('check_release', entrypoint)

        caddyfile = (BASE_DIR / 'deployment' / 'Caddyfile').read_text(encoding='utf-8')
        self.assertIn('{$ROUNDTABLE_DOMAIN}', caddyfile)
        self.assertIn('handle_path /static/*', caddyfile)
        self.assertIn('reverse_proxy web:8000', caddyfile)
        self.assertIn('header_up X-Forwarded-Proto {scheme}', caddyfile)
        self.assertIn('header_up X-Forwarded-For {remote_host}', caddyfile)

    def test_compose_defines_full_stack_with_tls_db_and_proxy_subnet(self):
        common = (BASE_DIR / 'docker-compose.yml').read_text(encoding='utf-8')
        bundled = (BASE_DIR / 'docker-compose.override.yml').read_text(encoding='utf-8')
        compose = common + bundled
        self.assertNotIn('  db:', common)
        self.assertNotIn('env_file:', common.split('  caddy:', 1)[1])
        self.assertNotIn('env_file:', bundled)
        self.assertNotIn('ca.key', bundled)
        self.assertNotIn('./deployment/certs:', bundled)
        self.assertEqual(common.count('source: ${ROUNDTABLE_DB_CA_FILE:-./deployment/certs/ca.crt}'), 2)
        self.assertEqual(common.count('target: /certs/ca.crt'), 2)
        for token in (
            'db:', 'web:', 'worker:', 'caddy:',
            'postgres:16-alpine', 'caddy:2-alpine',
            'ssl=on', 'no-new-privileges:true',
            'roundtable_data:/app/data',
            'staticfiles:/app/staticfiles',
            'staticfiles:/srv/staticfiles:ro',
            '172.30.0.0/24',
            '/health/',
        ):
            self.assertIn(token, compose)

    def test_production_env_example_passes_production_validation_and_release_checks(self):
        env = _parse_env_file(BASE_DIR / 'deployment' / 'production.env.example')
        env.update({
            'DJANGO_SECRET_KEY': 'aB3dE6gH9jK2mN5pQ8rS1tU4vW7xY0zA3bC6dE9fG2hI5jK8lM1n',
            'MFA_ENCRYPTION_KEY': Fernet.generate_key().decode('ascii'),
            'ROUNDTABLE_DOMAIN': 'roundtable.example.org',
            'DJANGO_ALLOWED_HOSTS': 'roundtable.example.org',
            'PUBLIC_BASE_URL': 'https://roundtable.example.org',
            'POSTGRES_DB': 'roundtable',
            'POSTGRES_USER': 'roundtable',
            'POSTGRES_PASSWORD': 'SyntheticStrongPassword123',
            'POSTGRES_HOST': 'db',
            'PGSSLROOTCERT': '/certs/ca.crt',
            'EMAIL_HOST': 'smtp.example.org',
            'EMAIL_HOST_USER': 'noreply@example.org',
            'EMAIL_HOST_PASSWORD': 'synthetic-smtp-password',
            'DEFAULT_FROM_EMAIL': 'noreply@example.org',
            'ROUNDTABLE_TRUST_PROXY_TLS': '1',
            'ROUNDTABLE_TRUSTED_PROXY_NETS': '172.30.0.0/24',
            'ROUNDTABLE_REGISTRATION_MODE': 'invite',
            'ROUNDTABLE_INVITE_CODE': 'SyntheticInviteCode1234',
        })
        validated = production_values(env)
        self.assertEqual(validated['ENVIRONMENT'], 'production')
        self.assertEqual(validated['REGISTRATION_MODE'], 'invite')
        self.assertTrue(validated['REQUIRE_BACKGROUND_TEAM_RUNS'])
        self.assertEqual(validated['DATABASES']['default']['OPTIONS']['sslmode'], 'verify-full')

        report = build_release_report(
            SimpleNamespace(**validated),
            env,
            implemented_capabilities=IMPLEMENTED,
            required_capabilities=ALL_CAPABILITIES,
        )
        config_checks = [
            item for item in report['checks']
            if item['scope'] == 'configuration' and item['id'] != 'capability_implementation'
        ]
        failed = [item for item in config_checks if item['status'] != 'passed']
        self.assertEqual(failed, [], f'Deployment configuration checks failed: {failed}')
        self.assertGreaterEqual(len(config_checks), 10)

    def test_deployment_guide_documents_key_operational_commands(self):
        guide = (BASE_DIR / 'docs' / 'deployment.md').read_text(encoding='utf-8')
        for expected in (
            'bootstrap.sh',
            'docker compose --env-file .env.production up -d --build',
            'COMPOSE_FILE=docker-compose.yml',
            'ROUNDTABLE_DB_CA_FILE=',
            'createsuperuser',
            'configure_model',
            'verify_model',
            'configure_team',
            'check_release',
            'MFA_ENCRYPTION_KEY',
            'pg_dump',
        ):
            self.assertIn(expected, guide)
