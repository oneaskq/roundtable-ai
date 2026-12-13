"""Subprocess fixture for the acceptance CLI. Synthetic credentials, DB and model only."""
import hashlib
import json
import os
import socket
import sqlite3
import sys
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from delivery.connections import ProviderConnection
from operations import roundtable_acceptance as trial


def synthetic_source(folder, *, models=None):
    models = models or trial.MODELS
    primary, secondary, *others = models
    reviewer = others[0] if others else secondary
    data = folder / 'data'
    data.mkdir()
    (data/'provider-connections').mkdir()
    key = Fernet.generate_key()
    (data/'mfa_encryption_key.key').write_bytes(key)
    (data/'django_secret_key.key').write_text('test-only-secret')
    (data/'team-routing.json').write_text(json.dumps({'version':1,'roles':{
        'challenger':secondary,'reviewer':reviewer,'verifier':secondary}}))
    db = sqlite3.connect(data/'roundtable.sqlite3')
    try:
        db.execute('create table delivery_capabilityevidence (capability text,provider text,connection_fingerprint text,model text,'
                   'service_region text,evidence text,verified_at datetime,expires_at datetime,region_approved bool,'
                   'compliance_approved bool,enabled bool)')
        base = datetime.now(tz=__import__('datetime').timezone.utc).replace(tzinfo=None)
        for p in models:
            c = ProviderConnection(p,models[p],'test-only',service_region='cn-beijing',
                                   service_platform='bailian' if p=='qwen' else '')
            encrypted = Fernet(key).encrypt(json.dumps(dict(version=1,**asdict(c))).encode())
            path = data / ('provider-connection.json' if p==primary else f'provider-connections/{p}.json')
            path.write_bytes(encrypted)
            for capability in ('chat.qa','chat.writing','chat.context','chat.summary'):
                db.execute('insert into delivery_capabilityevidence values(?,?,?,?,?,?,?,?,?,?,?)',
                           (capability,p,c.fingerprint,c.model,c.service_region,'synthetic; never used outside test',
                            (base-timedelta(hours=1)).isoformat(' '),(base+timedelta(hours=1)).isoformat(' '),1,1,1))
        db.commit()
    finally:
        db.close()
    return {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in data.rglob('*') if p.is_file()}


def synthetic_reply(connection, path, payload, **kwargs):
    packet = json.loads(payload['messages'][-1]['content'])
    instruction = payload['messages'][0]['content']
    if '只输出 JSON 对象 {"reply"' in instruction:
        out = {'reply':'虚构的单人回复'}
    elif 'quick_reply' in instruction:
        out = {'goal':'比较报价','questions':['是否维持预算？'],'unknowns':''}
    elif 'existing_questions' in packet:
        out = {'question':''}
    elif '"claims"' in instruction:
        out = {'recommendation':'核对报价','stance':'conditional','stance_reason':'以条款为准',
               'claims':[{'text':'需核对报价','proposal':'A','metric':'费用','evidence':[]}],'unknowns':[]}
    elif 'review_targets' in packet:
        target = next(iter(packet['review_targets']))
        out = {'findings':[{'claim_id':target, 'categories':['fact'],'verdict':'unverified','reason':'请复核条款',
                           'impact':'费用','important':False,'evidence':[]}]}
    elif 'response_targets' in packet:
        out = {'responses':[{'finding_id':key, 'decision':'undetermined','reason':'还需要原始条款','changed':False,
                             'change_basis':'none','new_evidence':[],'important_new_evidence':False,'new_evidence_impact':''}
                             for key in packet['response_targets']],
               'stance':'conditional','stance_subject':'A','stance_reason':'以条款为准'}
    elif 'recheck_own_claims' in packet:
        out = {'responses':[]}
    elif '"recommendation"' in instruction:
        out = {'recommendation':'核对报价','basis':['条款'],'conditions':['核对'],'next_steps':['核对报价'],'unknowns':[]}
    else:
        raise AssertionError('Unexpected simulated request.')
    if packet.get('recheck_own_claims'):
        *earlier, last = packet['updates_after_analysis']
        out['reassessment'] = {
            'claim_id':next(iter(packet['recheck_own_claims'])), 'source':last,
            'kind':'fact', 'decision':'open', 'reason':'虚构复评，等待核对。',
            'effects':{ref:'保留原始补充，按后续说明复评。' for ref in earlier},
        }
    return {'choices':[{'message':{'role':'assistant','content':json.dumps(out,ensure_ascii=False)},'finish_reason':'stop'}]}


def run(group):
    os.environ['ROUNDTABLE_ENV'] = 'development'
    with patch.object(socket.socket,'connect',trial.refuse), tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        before = synthetic_source(root)
        mutable = root/'scratch'
        mutable.mkdir()
        with patch.object(trial,'ROOT',root), patch.object(trial,'CAMPAIGN',root/'out'):
            trial.configure_trial(mutable)
            from django.db import connections
            from delivery import provider
            try:
                with patch.object(provider,'_request',synthetic_reply):
                    ret = trial.perform(group,*trial.fixture(group))
                packet = json.loads((root/'out'/group/'result.json').read_text('utf-8'))
                assert ret == 0 and packet['final'], (packet['error'],packet['status'])
                if group.endswith('-team'):
                    assert (root/'out'/group/'clarification.json').is_file()
                    assert packet['decision_state']['responses'] and packet['visible_run']['discussion']
            finally:
                connections.close_all()
            after = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'data').rglob('*') if p.is_file()}
            assert before == after, 'The source configuration or DB changed.'


if __name__ == '__main__':
    run(sys.argv[1])
