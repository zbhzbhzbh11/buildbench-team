"""Linux Hosted round execution against an explicitly bound model authority."""
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
from types import ModuleType
from urllib.parse import urlsplit
import zipfile

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.validation_rounds import RESOURCE_CORRECTION_PROFILE
from tools.evident_eval.validation_rounds_vm import FrozenBackend, Runtime, validate_agent_request
from tools.evident_eval.vm_authority import host_lock, _money


def production_agent_environment(inherited, switches):
    """Retain the exact Hosted resource settings, with no fixed cumulative trial ceiling."""
    c.need(switches == {'BB_AGENT_DECISION_EVIDENCE_SELECTION':'0',
                        'BB_AGENT_JOINT_DELIVERY_PROJECTION':'1'},
           'hosted_production_resource_identity_changed')
    retained = {
        'BB_AGENT_CONTEXT_BYTES': '120000',
        'BB_AGENT_MAX_OUTPUT': '16000',
        'BB_AGENT_MAX_SECONDS': '1200',
        'BB_AGENT_MODEL_TIMEOUT': '600',
        **switches,
    }
    cumulative = {'BB_AGENT_MAX_ATTEMPTS', 'BB_AGENT_TOKEN_LIMIT'}
    c.need(set(inherited) == set(retained) | cumulative
           and all(inherited[key] == value for key, value in retained.items()),
           'hosted_production_resource_identity_changed')
    return {**retained, **dict.fromkeys(cumulative, str(2**63-1))}


def _load(ref, roots, name):
    path = c.check_ref(ref, roots)
    c.need(path.suffix == '.py' and ref['bytes'] <= 1024 * 1024, 'hosted_factory_python_required')
    data = path.read_bytes()
    c.need(len(data) == ref['bytes'] and hashlib.sha256(data).hexdigest() == ref['sha256'],
        'hosted_factory_source_changed')
    module = ModuleType(name + ref['sha256'])
    module.__file__ = str(path)
    exec(compile(data, str(path), 'exec', dont_inherit=True), module.__dict__)
    return module


class LinuxHostedExecutor:
    """Run the frozen Hosted entrypoint. The gateway owns all upstream requests."""

    def __init__(self, config, authority, *, simulation=False):
        self.config = config
        self.authority = authority
        self.simulation = simulation
        c.need(os.name == 'posix' and os.uname().sysname == 'Linux', 'hosted_Linux_required')
        c.need(getattr(authority, 'simulation', None) is simulation, 'hosted_authority_simulation_mismatch')
        section = config['hosted_rounds']
        if config.get('launch_profile') == RESOURCE_CORRECTION_PROFILE:
            env = section['agent_env']
            c.need(env == production_agent_environment(env, config['agent']['switches']),
                   'hosted_production_cumulative_limits_required')
        self.root = c.plain(section['agent_root'])
        self.python = c.check_ref(section['python'], config['allowed_roots'])
        if not simulation:
            c.need(sys.version_info[:2] == (3, 11) and Path(sys.executable).resolve() == self.python.resolve(),
                'hosted_production_requires_frozen_Linux_Python_3_11')
        entrypoint = config['agent'].get('entrypoint')
        c.need(isinstance(entrypoint, list) and len(entrypoint) == 3 and entrypoint[:2] == ['python', '-m']
            and re.fullmatch(r'src\.[a-zA-Z_][a-zA-Z0-9_]*', entrypoint[2]),
            'hosted_frozen_entrypoint_required')
        self.entrypoint = entrypoint
        self._verify_agent()

    def _verify_agent(self):
        roots = self.config['allowed_roots']
        c.need(any(self.root.is_relative_to(c.plain(root)) for root in roots), 'hosted_agent_root_outside_frozen_roots')
        package = c.check_ref(self.config['agent']['zip'], roots)
        with zipfile.ZipFile(package) as source:
            expected = {}
            for item in source.infolist():
                name = PurePosixPath(item.filename)
                mode = (item.external_attr >> 16) & 0o170000
                c.need(not name.is_absolute() and '..' not in name.parts and '\\' not in item.filename
                    and mode in (0, stat.S_IFDIR, stat.S_IFREG), 'hosted_agent_ZIP_path_or_type')
                if item.is_dir():
                    continue
                c.need(name.as_posix() not in expected and item.file_size <= 64 * 1024 * 1024,
                    'hosted_agent_ZIP_duplicate_or_member_too_large')
                with source.open(item) as stream:
                    expected[name.as_posix()] = (item.file_size, hashlib.file_digest(stream, 'sha256').hexdigest())
            c.need('agent.yaml' in expected and expected['agent.yaml'][0] <= 64 * 1024,
                'hosted_agent_manifest_required')
            manifest = source.read('agent.yaml').decode('utf-8')
            entries = re.findall(r'^entrypoint:[ \t]*\r?\n((?:[ \t]+-[ \t]+[^\r\n]+\r?\n)+)', manifest, re.MULTILINE)
            c.need(len(entries) == 1, 'hosted_agent_manifest_entrypoint_required')
            try:
                manifest_entrypoint = [json.loads(line.lstrip()[1:].strip()) for line in entries[0].splitlines()]
            except json.JSONDecodeError as error:
                raise ValueError('hosted_agent_manifest_entrypoint_format') from error
            c.need(manifest_entrypoint == self.entrypoint, 'hosted_manifest_entrypoint_changed')
        actual = {}
        for path in self.root.rglob('*'):
            path = c.plain(path)
            if not path.is_dir():
                c.need(path.is_file(), 'hosted_agent_special_file')
                actual[path.relative_to(self.root).as_posix()] = (path.stat().st_size, c.sha(path))
        module_path = self.entrypoint[2].replace('.', '/')+'.py'
        c.need(actual == expected and module_path in actual, 'hosted_agent_bytes_do_not_match_frozen_ZIP')

    def admit(self, case_id):
        return self.authority.admit(case_id)

    def _env(self, workspace, session):
        address = urlsplit(session['base_url'])
        c.need(address.scheme == 'http' and address.hostname in ('127.0.0.1', '::1')
            and address.port and not address.username and not address.password and not address.query
            and not address.fragment, 'hosted_gateway_must_be_local')
        token = c.plain(session['token_file'])
        info = token.stat()
        c.need(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 and info.st_uid == os.getuid(),
            'hosted_stage_token_must_be_private')
        configured = self.config['hosted_rounds']['agent_env']
        switches = self.config['agent']['switches']
        c.need(set(switches) <= set(configured) and all(configured[key] == value for key, value in switches.items())
            and all(key.startswith('BB_AGENT_') and isinstance(value, str) for key, value in configured.items())
            and configured.get('BB_AGENT_MAX_SECONDS') == '1200', 'hosted_frozen_agent_environment_changed')
        if self.config.get('launch_profile') == RESOURCE_CORRECTION_PROFILE:
            c.need(configured == production_agent_environment(configured, switches),
                   'hosted_production_cumulative_limits_required')
        return dict(PATH='/usr/local/bin:/usr/bin:/bin', LC_ALL='C.UTF-8', TZ='UTC',
            PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', BB_WORKSPACE=str(workspace),
            BB_MODEL_BASE_URL=session['base_url'], BB_MODEL_TOKEN_FILE=str(token),
            BB_MODEL_NAME=self.config['model']['model'], **configured)

    def execute(self, request, workspace):
        from tools.evident_eval.hosted_round_native import verify_workspace
        self._verify_agent()
        c.check_ref(self.config['hosted_rounds']['python'], self.config['allowed_roots'])
        verify_workspace(self.config, request, workspace)
        folder = workspace/'output'
        process_intent = folder/'process-intent.json'
        existing = self.observe(request, workspace)
        if existing['state'] != 'not_started':
            return existing
        with self.authority.session(copy.deepcopy(request)) as session:
            c.need(session['task_id'] == request['task_id'] and session['request_sha256'] == c.digest(request),
                'hosted_gateway_stage_identity_changed')
            environment = self._env(workspace, session)
            b.once(process_intent, dict(task_id=request['task_id'], request_sha256=c.digest(request)))
            timed_out = False
            with (folder/'console.log').open('xb') as console:
                try:
                    process = subprocess.run([str(self.python), '-B', '-s', *self.entrypoint[1:]],
                        cwd=self.root, env=environment, stdin=subprocess.DEVNULL, stdout=console,
                        stderr=subprocess.STDOUT, timeout=1200)
                    code = process.returncode
                except subprocess.TimeoutExpired:
                    code, timed_out = 124, True
            b.once(folder/'process-exit.json', dict(task_id=request['task_id'], request_sha256=c.digest(request),
                exit_code=code, timed_out=timed_out))
        return self.observe(request, workspace)

    def observe(self, request, workspace):
        folder = workspace/'output'
        intent = folder/'process-intent.json'
        identity = dict(task_id=request['task_id'], request_sha256=c.digest(request))
        if not intent.is_file():
            return dict(state='not_started', **identity)
        c.need(c.read(intent) == identity, 'hosted_process_intent_changed')
        ended = folder/'process-exit.json'
        if not ended.is_file():
            return dict(state='unknown', reason='hosted_process_outcome_unknown', **identity)
        receipt = c.read(ended)
        c.need(all(receipt.get(key) == value for key,value in identity.items()), 'hosted_process_exit_changed')
        accounted = self.authority.request_states(copy.deepcopy(request))
        c.need(accounted.get('request_sha256') == identity['request_sha256'], 'hosted_accounting_stage_changed')
        states = accounted.get('requests')
        c.need(isinstance(states, list) and all(isinstance(row, dict) and row.get('intent_id')
            for row in states) and len({row['intent_id'] for row in states}) == len(states),
            'hosted_accounting_receipt_required')
        accepted = ('settled', 'simulated_settled') if self.simulation else ('settled',)
        if accounted.get('closed') is not True or any(row.get('status') not in accepted for row in states):
            return dict(state='unknown', reason='hosted_model_reservations_unresolved', **identity)
        return dict(state='completed', **receipt, actual_Agent_executed=not self.simulation,
            model_request_states=states)


class LinuxHostedDriver:
    def __init__(self, config, native_module, executor, admission=None):
        self.config = config
        self.native_module = native_module
        self.executor = executor
        self.simulation = executor.simulation
        self.validation_rounds_admission = admission

    def admit_agent(self, config, case_id):
        c.need(config == self.config, 'hosted_driver_config_changed')
        return self.executor.admit(case_id)

    def _location(self, request, directory):
        validate_agent_request(request)
        c.need(request['experiment_id'] == self.config['experiment_id'], 'hosted_driver_experiment_changed')
        directory = c.plain(directory)
        c.need(any(directory.is_relative_to(c.plain(root)) for root in self.config['allowed_roots']),
            'hosted_driver_directory_outside_roots')
        return directory

    def perform_agent(self, request, directory):
        from tools.evident_eval.hosted_round_native import prepare_workspace, verify_workspace
        directory = self._location(request, directory)
        with host_lock(directory/'hosted-driver.lock'):
            intent = directory/'hosted-intent.json'
            if intent.exists():
                return self._observe(request, directory)
            b.once(intent, request)
            try:
                prepared = prepare_workspace(self.config, request, directory, self.native_module)
                verify_workspace(self.config, request, directory/'workspace', native_module=self.native_module)
            except (ValueError, OSError) as error:
                return self._save_result(request, directory, delivery_status='input_blocked',
                    actual_Agent_executed=False, model_request_states=[], reason=str(error))
            b.once(directory/'hosted-preparation.json', prepared)
            observed = self.executor.execute(request, directory/'workspace')
            return self._finish(request, directory, observed)

    def observe_agent(self, request, directory):
        directory = self._location(request, directory)
        with host_lock(directory/'hosted-driver.lock'):
            return self._observe(request, directory)

    def _observe(self, request, directory):
        intent = directory/'hosted-intent.json'
        if not intent.is_file():
            return dict(state='unknown', reason='hosted_intent_not_found', task_id=request['task_id'])
        c.need(c.read(intent) == request, 'hosted_driver_intent_changed')
        receipt = directory/'hosted-result.json'
        if receipt.is_file():
            result = c.read(receipt)
            c.need(result.get('task_id') == request['task_id'] and result.get('binding') == c.digest(request),
                'hosted_driver_result_changed')
            return result
        if not (directory/'hosted-preparation.json').is_file():
            return dict(state='unknown', reason='hosted_preparation_interrupted', task_id=request['task_id'])
        return self._finish(request, directory, self.executor.observe(request, directory/'workspace'))

    def _save_result(self, request, directory, **fields):
        result = dict(state='completed', task_id=request['task_id'], binding=c.digest(request), **fields)
        b.once(directory/'hosted-result.json', result)
        return result

    def _finish(self, request, directory, observed):
        from tools.evident_eval.hosted_round_native import export_workspace
        c.need(observed.get('task_id') == request['task_id'] and observed.get('request_sha256') == c.digest(request),
            'hosted_executor_receipt_changed')
        if observed['state'] != 'completed':
            return dict(state='unknown', reason=observed.get('reason'), task_id=request['task_id'])
        details = {key: observed[key] for key in ('actual_Agent_executed', 'model_request_states', 'exit_code')}
        if observed['exit_code'] != 0:
            return self._save_result(request, directory, **details,
                delivery_status='timeout' if observed.get('timed_out') else 'agent_error')
        workspace = directory/'workspace'
        try:
            agent_result = c.read(workspace/'output/agent-result.json')
            c.need(agent_result.get('status') == 'completed' and isinstance(agent_result.get('modified_paths'), list),
                'hosted_agent_result_not_delivered')
            saved = directory/'hosted-export.json'
            if saved.is_file():
                exported = c.read(saved)
                c.need(exported['binding'] == c.digest(request), 'hosted_export_binding_changed')
                candidate = exported['candidate']
            else:
                candidate = export_workspace(self.config, request, workspace, directory/'export', self.native_module)
                b.once(saved, dict(binding=c.digest(request), candidate=candidate))
            c.need(sorted(candidate['changed_paths'] if candidate else []) == sorted(agent_result['modified_paths']),
                'hosted_agent_result_paths_differ_from_native_delta')
        except (ValueError, OSError, KeyError) as error:
            return self._save_result(request, directory, **details, delivery_status='delivery_failed', reason=str(error))
        return self._save_result(request, directory, **details,
            delivery_status='candidate_saved' if candidate else 'unchanged', candidate=candidate)


def create_runtime(config, authorization):
    """Frozen runtime factory. A legacy per-experiment ledger cannot be supplied here."""
    from tools.evident_eval.hosted_round_native import load_archived_native
    from tools.evident_eval.official_validation import BrowserAssistedFileTransport, OfficialAdapter
    from tools.evident_eval.validation_rounds import authorize
    from tools.evident_eval.validation_rounds_service import ServiceRuntime
    authorize(config, authorization, stage='observe')
    roots = config['allowed_roots']
    section = config['hosted_rounds']
    release = c.read(c.check_ref(section['release_handoff'], roots))
    release_budget = release.get('budget', {})
    agent = config['agent']
    c.need(release.get('schema') == 'buildbench-evidence-061-handoff-v1' and release.get('ready_for_runner') is True
        and release.get('commit') == agent['source_commit'] and release.get('version') == agent['version']
        and release.get('entrypoint') == agent['entrypoint']
        and release.get('official_zip', {}).get('sha256') == agent['zip']['sha256']
        and release.get('joint_delivery_projection') is True and release.get('decision_evidence_selection') is False
        and release_budget.get('dispatch_enabled') is True
        and release_budget.get('handoff_complete') is True,
        'hosted_final_candidate_and_budget_handoff_required')
    funding = c.read(c.check_ref(config['provider_funding'], roots))
    binding = funding.get('joint_authority', {})

    def load_factory():
        return _load(section['joint_authority_factory'], roots, '_frozen_joint_budget_')

    if config['budget'].get('period_id'):
        from tools.evident_eval.hosted_budget_period import bind_incremental_gateway
        authority = bind_incremental_gateway(copy.deepcopy(config), copy.deepcopy(authorization),
            release_budget, binding, load_factory)
    else:
        opening = sum((_money(binding.get(key)) for key in ('small_regression_settled_cny',
            'small_regression_unknown_reserved_cny', 'small_regression_in_flight_reserved_cny')), start=_money(0))
        c.need(release_budget.get('owner') == 'runner'
            and binding.get('aggregate_limit_cny') == 120 and binding.get('small_regression_limit_cny') == 5
            and binding.get('small_regression_closed') is True and binding.get('offpeak_every_request') is True
            and binding.get('runner_experiment_id') == config['experiment_id']
            and binding.get('authority_id') == release_budget['authority_id']
            and _money(120) - opening >= _money(binding.get('runner_available_cny')) >= _money(config['budget']['limit_cny']) > 0
            and _money(binding.get('legacy_available_cny')) >= _money(config['budget']['limit_cny']),
            'hosted_joint_budget_handoff_required')
        authority = load_factory().open_for_runner(copy.deepcopy(config), copy.deepcopy(authorization))
        c.need(authority.binding == binding and authority.simulation is False, 'hosted_joint_budget_binding_changed')
    native = load_archived_native(section['native_module'], roots)
    executor = LinuxHostedExecutor(config, authority)
    directory = c.plain(section['batch_root'])
    admission = dict(schema='buildbench-validation-frozen-backend-v1',
        experiment_id=config['experiment_id'], freeze_sha256=c.sha(directory/'freeze.json'),
        config_sha256=c.digest(config), agent_zip_sha256=config['agent']['zip']['sha256'],
        agent_source_commit=config['agent']['source_commit'], model_sha256=c.digest(config['model']),
        budget_sha256=c.digest(config['budget']), budget_scope='validation_rounds',
        originals={row['case_id']:row['original_sha256'] for row in config['cases']},
        allowed_operations=['agent','observe_agent'])
    driver = LinuxHostedDriver(config, native, executor, admission)
    backend = Runtime(directory, config, authorization=authorization, backend=FrozenBackend(driver, None, admission))
    site = c.read(c.check_ref(config['website_access'], roots))
    transport = BrowserAssistedFileTransport(c.plain(section['website_receipts']))
    contract = {key:site[key] for key in ('suite','max_batch_size','max_bundle_bytes','max_active_tasks','active_tasks')}
    contract.update(experiment_id=config['experiment_id'], supported_suites=[site['suite']],
        supported_cases=site['supported_case_ids'], config=config)
    adapter = OfficialAdapter(c.plain(section['website_state']), contract, transport)
    return ServiceRuntime(config, backend=backend, official_adapter=adapter, authorization=authorization)
