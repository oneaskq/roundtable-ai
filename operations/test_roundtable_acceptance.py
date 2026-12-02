"""Offline tests. No operator evidence/configuration and no provider calls."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from operations import roundtable_acceptance as trial


class TrialSafetyTests(unittest.TestCase):
    def test_preview_and_wrong_consent_cannot_load_configuration(self):
        with patch.object(trial,'configure_trial',side_effect=AssertionError), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(trial.main([]),0)
            with self.assertRaises(trial.TrialError):
                trial.main(['conflict-single','--live','--confirm-cost','conflict-team'])
            with self.assertRaises(SystemExit):
                trial.main(['--live'])

    def test_single_permanent_attempt_claim(self):
        with tempfile.TemporaryDirectory() as root:
            def attempt(i):
                try:
                    return bool(trial.claim('quote-team',Path(root)))
                except trial.TrialError:
                    return False
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(attempt,range(30))),1)

    def test_transport_reserves_before_send_and_never_leaks_private_fields(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            def send(*args, **kw):
                self.assertTrue((folder/'call-01.request.json').exists())
                return {'choices':[{'message':{'content':'public','reasoning_content':'PRIVATE'},'finish_reason':'stop'}],
                        'usage':{'total_tokens':16}}
            gate=trial.Transport('conflict-single',folder,send)
            conn=SimpleNamespace(provider='kimi',model=trial.MODELS['kimi'],api_key='SECRET')
            payload={'messages':[{'role':'user','content':'case'}],'model':conn.model,'max_tokens':4096,'stream':False}
            for c,path,body in [(conn,'/models',None),(conn,'/chat/completions',dict(payload, max_tokens=4097)),
                                (conn,'/chat/completions',dict(payload, tools=[])),
                                (SimpleNamespace(provider='deepseek',model='no'),'/chat/completions',payload)]:
                with self.assertRaises(trial.TrialError):
                    gate(c,path,body)
            def attempt(i):
                try:
                    gate(conn,'/chat/completions',payload)
                    return 1
                except trial.TrialError:
                    return 0
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(attempt,range(20))),1)
            gate.close()
            content=''.join(p.read_text('utf-8') for p in folder.iterdir())
            self.assertNotIn('SECRET',content)
            self.assertNotIn('PRIVATE',content)
            self.assertIn('public',content)
            self.assertEqual(gate.count,1)

    def test_failure_costs_a_slot(self):
        def fail(*args, **kwargs):
            raise TimeoutError()
        with tempfile.TemporaryDirectory() as root:
            gate=trial.Transport('conflict-single',Path(root),fail)
            c=SimpleNamespace(provider='kimi',model=trial.MODELS['kimi'])
            body={'messages':[],'model':c.model,'max_tokens':64,'stream':False}
            with self.assertRaises(TimeoutError):
                gate(c,'/chat/completions',body)
            with self.assertRaises(trial.TrialError):
                gate(c,'/chat/completions',body)
            self.assertEqual(json.loads((Path(root)/'call-01.outcome.json').read_text())['status'],'failed_or_unknown')

    def test_guard_never_accepts_other_group_token(self):
        for group in trial.CAPS:
            s,h=trial.fixture(group)
            self.assertEqual(s['cap'][group.split('-')[1]],trial.CAPS[group])
            self.assertTrue(trial.token(group,h).startswith(group+'-'))
        self.assertEqual(sum(trial.CAPS.values()),29)

    def test_complete_cli_workflows_use_a_read_only_synthetic_source(self):
        import subprocess
        import sys
        for group in trial.CAPS:
            with self.subTest(group=group):
                r = subprocess.run([sys.executable,'-m','operations._acceptance_smoke',group],
                                   cwd=trial.ROOT,capture_output=True,timeout=60)
                self.assertEqual(r.returncode,0,r.stderr.decode('utf-8',errors='replace'))
