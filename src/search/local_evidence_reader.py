"""Owned, loopback-only llama.cpp process for an explicitly invoked experiment."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import sys
import time
import urllib.error
import urllib.request

from search.evidence_reader import SYSTEM, SCHEMA, validate

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOME = ROOT / 'src/data/evidence-reader'


class LocalReader:
    def __init__(self, home=DEFAULT_HOME, timeout=120, model='qwen3-4b', backend='cpu', *, log_dir=None):
        from scripts.setup_evidence_reader import model_spec
        self.model_spec, self.assets = model_spec(model)
        self.model_key = model
        if backend not in ('cpu', 'vulkan'):
            raise ValueError('Unknown local reader backend')
        self.backend = backend
        from scripts.pipeline import config
        root = Path(config.PROJECT_ROOT).resolve() if getattr(sys, 'frozen', False) else ROOT
        self.cancelled = threading.Event()
        self.home = Path(home).resolve()
        if not self.home.is_relative_to(root):
            raise ValueError('Reader assets must remain inside this repository')
        self.log_dir = Path(log_dir).resolve() if log_dir is not None else self.home
        if not self.log_dir.is_relative_to(root):
            raise ValueError('Reader logs must remain inside this repository')
        self.timeout = timeout
        self.process = self.log = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.key = secrets.token_hex(24)

    def cancel(self):
        self.cancelled.set()
        proc = self.process
        if proc and proc.poll() is None:
            proc.terminate()

    def gpu_arguments(self):
        return ['-ngl', '0'] if self.backend == 'cpu' else ['-ngl', '99', '--device', 'Vulkan0']

    def reasoning_arguments(self):
        # Existing callers retain their exact non-thinking launch arguments.
        return ['--reasoning', 'off']

    def request(self, path, payload=None, timeout=None):
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf8')
        request = urllib.request.Request(self.url+path, data=body,
            headers={'Content-Type':'application/json','Authorization':'Bearer '+self.key})
        with self.opener.open(request, timeout=timeout or self.timeout) as response:
            return json.load(response)

    def _wait_ready(self, started):
        self.startup_diagnostics = dict(attempts=0, last_error=None)
        while True:
            remaining = 60 - (time.perf_counter() - started)
            if remaining <= 0:
                raise TimeoutError('Local reader startup exceeded 60 seconds; health=' +
                                   json.dumps(self.startup_diagnostics, ensure_ascii=False))
            if self.process.poll() is not None:
                raise RuntimeError('Local reader exited during startup')
            self.startup_diagnostics['attempts'] += 1
            try:
                response = self.request('/health', timeout=min(1, remaining))
                status = response.get('status')
                if status == 'ok':
                    return
                # Do not log response bodies, URLs, authorization headers or keys.
                error = dict(type='health_status', status=status if status in
                             ('loading model', 'error', 'loading') else 'unexpected')
            except (OSError, urllib.error.URLError) as exc:
                cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                error = dict(type=type(exc).__name__, errno=getattr(cause, 'errno', None),
                             winerror=getattr(cause, 'winerror', None))
                if isinstance(exc, urllib.error.HTTPError):
                    error['code'] = exc.code
                    exc.close()
                self.startup_diagnostics['last_error'] = error
                if error['errno'] in (1, 13) or error['winerror'] == 10013:
                    raise PermissionError('Loopback health connection denied; health=' +
                                          json.dumps(error)) from exc
            self.startup_diagnostics['last_error'] = error
            remaining = 60 - (time.perf_counter() - started)
            if remaining > 0:
                time.sleep(min(.25, remaining))

    def __enter__(self):
        from scripts.setup_evidence_reader import digest
        self.receipt = json.loads((self.home/self.model_spec['receipt']).read_text(encoding='utf8'))
        if self.receipt['assets'] != list(self.assets) or self.receipt['model'] != self.model_spec['id']:
            raise ValueError('Unrecognized dependency receipt')
        for asset in self.assets:
            if self.cancelled.is_set():
                raise RuntimeError('Reading cancelled')
            path=self.home/asset['name']
            if path.stat().st_size!=asset['bytes'] or digest(path)!=asset['sha256']:
                raise ValueError('Reader dependency failed integrity check')
        executable = self.home/'runtime/llama-server.exe'
        self.runtime_receipt = None
        if self.backend == 'vulkan':
            from scripts.setup_reader_vulkan import verified_runtime
            executable, self.runtime_receipt = verified_runtime(self.home)
        model = self.home/self.model_spec['asset']['name']
        if not executable.is_file():raise FileNotFoundError(executable)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
        self.url='http://127.0.0.1:'+str(port)
        temp=self.home/'tmp';temp.mkdir(exist_ok=True)
        env={k:v for k,v in os.environ.items() if not k.startswith('LLAMA_')}
        env.update(TMP=str(temp),TEMP=str(temp),HF_HUB_OFFLINE='1')
        if self.backend == 'vulkan':
            from scripts.setup_reader_vulkan import environment
            env = environment(self.home)
        self.log_path = self.log_dir / ('reader-runtime.log' if self.backend == 'cpu' else 'reader-vulkan-runtime.log')
        self.log=self.log_path.open('w',encoding='utf8')
        started=time.perf_counter()
        try:
            self.process=subprocess.Popen([str(executable),'-m',str(model),'--offline',
                '--host','127.0.0.1','--port',str(port),'--api-key',self.key,
                '-c','8192','-np','1','-t','4',*self.gpu_arguments(),*self.reasoning_arguments(),
                '--no-context-shift','--cache-ram','0'],cwd=self.home,env=env,
                stdin=subprocess.DEVNULL,stdout=self.log,stderr=self.log,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if self.cancelled.is_set():
                raise RuntimeError('Reading cancelled')
            self._wait_ready(started)
            self.startup_ms=round((time.perf_counter()-started)*1000,2)
            return self
        except BaseException:
            self.close();raise

    def read(self, question, context):
        prompt=dict(question=question, source_context=context)
        started=time.perf_counter()
        response=self.request('/v1/chat/completions',dict(model='local',
            messages=[dict(role='system',content=SYSTEM),dict(role='user',content=json.dumps(prompt,ensure_ascii=False))],
            temperature=0,seed=20261111,max_tokens=1100,
            chat_template_kwargs={'enable_thinking':False},
            response_format={'type':'json_schema','json_schema':{'name':'event_evidence','strict':True,'schema':SCHEMA}}))
        choice=response['choices'][0]
        if choice['finish_reason']!='stop':
            raise ValueError('Reader output incomplete: '+str(choice['finish_reason']))
        raw=choice['message']['content']
        value=json.loads(raw)
        return dict(output=value,validation=validate(value,context),
                    elapsed_ms=round((time.perf_counter()-started)*1000,2),
                    usage=response.get('usage',{}))

    def close(self):
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
                try:self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill();self.process.wait(timeout=5)
            self.process=None
        if self.log:
            self.log.close();self.log=None

    def __exit__(self,*args):
        self.close()
