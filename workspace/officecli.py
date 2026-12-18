"""Narrow OfficeCLI bridge for a trusted, loopback development installation.

Only our version-pinned executable is eligible. No user-supplied file name,
selector, environment, verb or command-line flag reaches the subprocess.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from django.conf import settings
from django.http.request import split_domain_port

from .source_parsers import SourceParseError
from .sources import MAX_SOURCE_BYTES


VERSION = '1.0.165'
WINDOWS_X64 = 'cd983991c456c820fc85121dabcf4694d58a86a627821cbdde3b4c5452688ed5'
_slots = threading.BoundedSemaphore(2)


def local_executable(request):
    if (os.name != 'nt' or not settings.DEBUG or settings.ENVIRONMENT != 'development'
            or os.environ.get('ROUNDTABLE_LOCAL_OFFICECLI', '1') != '1'
            or request.META.get('REMOTE_ADDR') not in ('127.0.0.1', '::1')
            or split_domain_port(request.get_host())[0] not in ('localhost', '127.0.0.1', '[::1]')
            or request.headers.get('X-Forwarded-For') or request.headers.get('Forwarded')):
        return None
    path = settings.BASE_DIR / '.runtime' / 'officecli' / VERSION / 'officecli.exe'
    if path.is_file():
        return path
    return None


def edit_slide(executable, raw, page, shape_id, old, new):
    if type(page) is not int or type(shape_id) is not int or not 1 <= page <= 60 or shape_id <= 0:
        raise SourceParseError('无法定位幻灯片对象。')
    if not _slots.acquire(timeout=1):
        raise SourceParseError('其他文件正在修改，请稍后重试。')
    try:
        with executable.open('rb') as stream:
            digest = sha256()
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != WINDOWS_X64:
            raise SourceParseError('OfficeCLI 文件校验未通过，已停止修改。')
        with tempfile.TemporaryDirectory(prefix='roundtable-office-') as directory:
            tmp = Path(directory)
            target = tmp / 'copy.pptx'
            target.write_bytes(raw)
            env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'SystemDrive') if k in os.environ}
            env.update({k: directory for k in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP')})
            env.update(OFFICECLI_NO_AUTO_INSTALL='1', OFFICECLI_SKIP_UPDATE='1', OFFICECLI_NO_AUTO_RESIDENT='1',
                       DOTNET_BUNDLE_EXTRACT_BASE_DIR=str(tmp / 'dotnet'), DOTNET_CLI_TELEMETRY_OPTOUT='1',
                       DO_NOT_TRACK='1', OFFICECLI_NO_TELEMETRY='1', OFFICECLI_NO_LOG='1')
            cmd = [{'command': 'set', 'path': f'/slide[{page}]/shape[@id={shape_id}]',
                    'props': {'find': old, 'replace': new}}]
            process = subprocess.run(
                [str(executable), 'batch', 'copy.pptx', '--json'], cwd=directory, env=env, timeout=18,
                input=json.dumps(cmd, ensure_ascii=False).encode('utf-8'), capture_output=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=False)
            # Output may echo the original passage. Never log or return it.
            if (process.returncode or not json.loads(process.stdout).get('success')
                    or target.stat().st_size > MAX_SOURCE_BYTES):
                raise SourceParseError('OfficeCLI 未能完成这一处修改，原件未改变。')
            return target.read_bytes()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise SourceParseError('OfficeCLI 暂时无法完成修改，原件未改变。') from None
    finally:
        _slots.release()
