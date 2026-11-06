"""Real Linux source and child process rehearsal with a loopback fake model."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.hosted_round_driver import LinuxHostedDriver, LinuxHostedExecutor
from tools.evident_eval.hosted_round_native import load_archived_native
from tools.evident_eval.official_validation import OfficialAdapter
from tools.evident_eval.source import save
from tools.evident_eval.validation_rounds import RoundBatch
from tools.evident_eval.validation_rounds_service import ServiceRuntime


ENTRY = """import json, os
from pathlib import Path
from urllib.request import Request, urlopen
root = Path(os.environ['BB_WORKSPACE'])
token = Path(os.environ['BB_MODEL_TOKEN_FILE']).read_text().strip()
with urlopen(Request(os.environ['BB_MODEL_BASE_URL'] + '/chat/completions',
        data=json.dumps({'log': (root/'input/initial-build.log').read_text()}).encode(),
        headers={'Authorization': 'Bearer ' + token}), timeout=5) as response:
    edit = json.load(response)['edit']
source = root/'work/repo/input/README'
assert (source.parent/'alias').is_symlink()
source.write_text(source.read_text() + edit)
(root/'output/agent-result.json').write_text(json.dumps({'status':'completed','modified_paths':['input/README']}))
"""


class FakeAuthority:
    simulation = True

    def __init__(self, root):
        self.root = root
        self.dispatches = []
        self.reservations = set()
        self.pause_round = 2

    def admit(self, case_id):
        return {'allowed': True}

    @contextmanager
    def session(self, request):
        round_number = request['round']
        expected = 'initial original error\n' if round_number == 1 else f'fixture.c:{round_number-1}: error: fake failure\n'
        token = self.root/'fixture-token'
        token.write_text('synthetic-only')
        token.chmod(0o600)
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if (self.path != '/chat/completions' or body != {'log': expected}
                        or self.headers['Authorization'] != 'Bearer synthetic-only'):
                    self.send_error(400)
                    return
                owner.dispatches.append(request['task_id'])
                if round_number == owner.pause_round:
                    owner.reservations.add(request['task_id'])
                answer = json.dumps({'edit': f'round {round_number}\n'}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *args):
                pass
        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield dict(base_url='http://127.0.0.1:' + str(server.server_port),
                    token_file=str(token), task_id=request['task_id'], request_sha256=c.digest(request))
            finally:
                server.shutdown()
                thread.join()

    def request_states(self, request):
        task_id = request['task_id']
        state = 'unknown' if task_id in self.reservations else 'simulated_settled'
        rows = [dict(intent_id=task_id, status=state)] if task_id in self.dispatches else []
        return dict(request_sha256=c.digest(request), closed=bool(rows), requests=rows)


class FakeWebsite:
    simulation_only = True

    def __init__(self):
        self.intents = {}

    def submit(self, intent):
        assert intent['intent_id'] not in self.intents
        self.intents[intent['intent_id']] = intent
        return self.observe(intent)

    def observe(self, intent):
        self.assert_intent(intent)
        candidate = intent['candidates'][0]
        round_number = candidate['round']
        task = f'website-fixture-{round_number}'
        row = dict(case_id=candidate['case_id'], round=round_number, attempt=candidate['attempt'],
            candidate_sha256=candidate['candidate_sha256'])
        if round_number == 3:
            row.update(status='succeeded', artifact_evidence=dict(verified=True, task_id=task,
                candidate_sha256=candidate['candidate_sha256']))
        else:
            location = f'fixture.c:{round_number}'
            row.update(status='build_failed', category='source_failure', phase='compile', has_log=True,
                evidence_context=dict(excerpt=location + ': error: fake failure', reason='synthetic compiler diagnostic'),
                structured_evidence=dict(kind='compiler_diagnostic', source='official', phase='compile', location=location))
        return dict(status='completed', task_id=task, upload_id='upload-'+task, cases=[row])

    def assert_intent(self, intent):
        assert self.intents[intent['intent_id']] == intent

    def fetch_log(self, row, path):
        path.write_text(row['evidence_context']['excerpt']+'\n', encoding='utf-8')
        return dict(completeness='public_excerpt')


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('dpkg-source')
    and os.environ.get('BB_RUN_LINUX_LOOPBACK_FIXTURE') == '1', 'isolated Linux loopback fixture is opt-in')
class LinuxHostedIntegration(unittest.TestCase):
    def source_fixture(self, root):
        source = root/'fixture-1.0'
        debian = source/'debian'
        (debian/'source').mkdir(parents=True)
        (debian/'source/format').write_text('3.0 (native)\n')
        (debian/'changelog').write_text('fixture (1.0) unstable; urgency=medium\n\n'
            '  * Local fixture.\n\n -- Test <test@example.invalid>  Fri, 06 Nov 2026 00:00:00 +0000\n')
        (debian/'control').write_text('Source: fixture\nSection: misc\nPriority: optional\n'
            'Maintainer: Test <test@example.invalid>\nStandards-Version: 4.6.0\n\n'
            'Package: fixture\nArchitecture: all\nDescription: test fixture\n')
        (debian/'rules').write_text('#!/usr/bin/make -f\n%:\n\t@true\n')
        (debian/'rules').chmod(0o755)
        (source/'README').write_text('baseline\n')
        (source/'alias').symlink_to('README')
        subprocess.run(['dpkg-source','-b',str(source)],cwd=root,check=True,capture_output=True,timeout=30)
        original = root/'source.tar'
        with tarfile.open(original,'x') as package:
            for member in sorted(root.glob('fixture_1.0.*')):
                package.add(member,arcname='input/'+member.name)
        log = root/'original.log'
        log.write_text('initial original error\n')
        case = root/'case.json'
        save(case, dict(case_id='fixture-case', package=dict(name='fixture', version='1.0'),
            platform=dict(source_arch='aarch64',target_arch='x86_64'),
            integrity=dict(source_input_aggregate_sha256=hashlib.sha256(b'fixture').hexdigest())))
        return dict(source_archive=b.ref(original), initial_log=b.ref(log), case_metadata=b.ref(case))

    def test_three_native_rounds_and_unsettled_request_recovery(self):
        with tempfile.TemporaryDirectory(prefix='hosted-three-round-fixture-') as name:
            root=Path(name)
            agent=root/'agent'
            (agent/'src').mkdir(parents=True)
            (agent/'src/main.py').write_text('raise RuntimeError("wrong frozen entrypoint")\n', encoding='utf-8')
            (agent/'src/release_fixture.py').write_text(ENTRY, encoding='utf-8')
            (agent/'agent.yaml').write_text('entrypoint:\n  - "python"\n  - "-m"\n  - "src.release_fixture"\n')
            package=root/'agent-fixture.zip'
            with zipfile.ZipFile(package,'x') as bundle:
                for name in ('agent.yaml', 'src/main.py', 'src/release_fixture.py'):
                    bundle.write(agent/name, name)
            inputs=self.source_fixture(root)
            native_file=Path(os.environ['BB_SEALED_NATIVE_FIXTURE']).resolve()
            python=Path(sys.executable).resolve()
            cid='fixture-case'
            config=dict(schema='buildbench-validation-rounds-config-v1', experiment_id='native-fixture',
                execution_enabled=False, website_write_enabled=False, mode='official', stop_goal='official_confirmed',
                max_rounds=3, agent_total_seconds=1200, max_validation_attempts=2, official_submission='operator_batch',
                allowed_roots=[str(root),str(native_file.parent),str(python.parent)], registry_root=str(root/'registry'),
                hosted_rounds=dict(agent_root=str(agent),python=b.ref(python),agent_env={'BB_AGENT_MAX_SECONDS':'1200'}),
                agent=dict(zip=b.ref(package),switches={},entrypoint=['python','-m','src.release_fixture']),
                model=dict(model='synthetic-model'),
                cases=[dict(case_id=cid,original_sha256=inputs['source_archive']['sha256'],input_materials=inputs,
                    local=dict(qualified=False,evidence=[]),official=dict(qualified=True,suite_id='fixture',
                        evidence=['synthetic only']))])
            native=load_archived_native(b.ref(native_file),config['allowed_roots'])
            authority=FakeAuthority(root)
            website=FakeWebsite()
            contract=dict(experiment_id=config['experiment_id'],suite='fixture',supported_suites=['fixture'],
                supported_cases=[cid],max_batch_size=1,max_bundle_bytes=1024*1024,max_active_tasks=1,active_tasks=0)
            def runtime():
                driver=LinuxHostedDriver(config,native,LinuxHostedExecutor(config,authority,simulation=True))
                return ServiceRuntime(config,backend=driver,
                    official_adapter=OfficialAdapter(root/'site',contract,website,simulation=True),simulation=True)
            batch=RoundBatch.create(root/'batch',config,simulation=True)
            for round_number in (1,2,3):
                service=runtime()
                batch.run(service)
                row=batch.case(cid)
                if round_number==2:
                    self.assertEqual(len(authority.dispatches),2)
                    self.assertIsNone(row['rounds'][-1]['candidate'])
                    batch=RoundBatch(root/'batch')
                    batch.run(runtime())
                    self.assertEqual(len(authority.dispatches),2)
                    authority.reservations.clear()
                    service=runtime()
                    batch.run(service)
                    row=batch.case(cid)
                self.assertEqual(len(row['rounds']),round_number)
                self.assertEqual(len(authority.dispatches),round_number)
                current=row['rounds'][-1]
                request=current['agent_request']
                if round_number>1:
                    self.assertEqual(request['history'][-1]['validation_attempt'],1)
                    self.assertEqual(request['previous_candidate']['tree_sha256'],request['feedback']['candidate_sha256'])
                candidate=current['candidate']
                self.assertIsNotNone(candidate, row)
                with tarfile.open(candidate['archive']['path']) as archive:
                    self.assertTrue(archive.getmember('input/alias').issym())
                    expected='baseline\n'+''.join(f'round {number}\n' for number in range(1,round_number+1))
                    self.assertEqual(archive.extractfile('input/README').read().decode(),expected)
                bundle=root/f'round-{round_number}.zip'
                batch.make_official_bundle([cid],bundle,suite_id='fixture')
                batch.submit_official_group(service,bundle)
                batch.run(service,new_agent_limit=0)
            batch=RoundBatch(root/'batch')
            batch.run(runtime())
            self.assertEqual(batch.case(cid)['state'],'passed_official')
            self.assertEqual(len(set(authority.dispatches)),3)
            self.assertEqual(len(website.intents),3)
