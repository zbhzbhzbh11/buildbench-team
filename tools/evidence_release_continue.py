"""Continue only the four untouched cases after the frozen xsimd timeout."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from . import evidence_release_trial as release
from .evidence_release_budget import RECOVERY_OUTPUT_ROOT, RELEASE_OWNER, ReleaseBudget
from .evidence_trial_proxy import TrialProxy, TrialProxyBlocked, official_model_metadata


prior = release.prior
ROOT = RECOVERY_OUTPUT_ROOT
PHASE = ROOT / 'continuation-v1'
SCHEMA = 'evidence-release-remaining-four-authorization-v1'
ORIGINAL_CONFIG = '4e230cc67dc3deae0f390efaa8a0a5983f461b05ef685827900185fe8ff12916'
ORIGINAL_STOP = '56a4c24688fe495ef9f087b6f35259eaee97111e475307222f0a33f700890314'
ORIGINAL_LEDGER = '355213663d8f365f854222c8100122c361673a535b06b1efd7047d7ff2d30900'
ORIGINAL_TERMINAL = 'ee9fbbfed8b59969cfe75d45b2ce6bd4d59231e9dfa975699e6f49679fa4af27'
ORIGINAL_AUTHORITY = '3bd9052f5557d7e2e48b9a6b099de1b9e6e9f66c6bbbaa69be314a2de6e9f76b'
ORIGINAL_VM = 'ae714c4a31e522e33007c110e539c9a9fafdc42deeaad432e8f69a09c61d3143'
RECOVERED_CLAIM = 'e79375dad04c54fbc9054c7a300c3025f67c176b2611023166eb1f89f0d746c5'
SOURCE_THREAD = '01a1393b-288c-75d3-b5f7-ce5ace153e57'


def utcnow():
    return datetime.now(timezone.utc)


def remaining_cases(rows):
    prior.require(tuple(row['case_id'] for row in rows) == release.CASES, 'original_case_sequence_changed')
    return rows[1:]


def expected_next_arm(arms):
    prior.require(0 < len(arms) <= len(release.CASES) and set(arms) == set(release.CASES[:len(arms)]),
                  'arm_sequence_changed')
    return next(iter(release.CASES[len(arms):]), None)


def verify_prefix(opening, live):
    for section in ('arms', 'intents'):
        prior.require(all(live[section].get(key) == value for key, value in opening[section].items()),
                      'opening_ledger_prefix_changed')
    expected_next_arm(live['arms'])
    prior.require(all(row['arm'] in live['arms'] for row in live['intents'].values()), 'unexpected_intent_arm')


def frozen_stop():
    prior.require(prior.ref(ROOT / 'STOP')['sha256'] == ORIGINAL_STOP, 'original_xsimd_stop_changed')


class ContinuationProxy(TrialProxy):
    def __init__(self, budget, legacy, credential, opening, check_dispatch):
        self.opening = opening
        super().__init__(budget.release_ledger.parent, legacy, credential, budget.project_remaining,
                         peak_allowed=False, check_dispatch=check_dispatch, clock=budget.clock,
                         account_available=budget.account_available, durable_send_intent=True)

    def _check_stop(self):
        # This phase accounts against the original live ledger. Its one known
        # terminal stop remains binding, and this phase has its own live stop.
        self._check_dispatch()
        verify_prefix(self.opening, prior.read(self.ledger_path))

    @contextmanager
    def arm(self, case_arm, later_arms=0):
        self._check_stop()
        prior.require(case_arm == expected_next_arm(prior.read(self.ledger_path)['arms']) and later_arms == 0,
                      'only_next_unstarted_case_is_authorized')
        with super().arm(case_arm, later_arms=later_arms) as bridge:
            yield bridge


def load_inputs(path):
    authorization = prior.read(path)
    release.require_fields(authorization, {'schema': SCHEMA, 'scope': release.SCOPE, 'source_thread': SOURCE_THREAD,
                                           'remaining_cases': list(release.CASES[1:]), 'phase_output': str(PHASE),
                                           'max_release_cny': 5, 'max_combined_cny': 120, 'website_write': False,
                                           'max_new_builds': 4, 'explicit_human_start': True,
                                           'peak_allowed': False, 'extra_xsimd_build': False},
                           'continuation_authorization_scope_changed')
    prior.require(prior.verify_ref(authorization['entrypoint']) == Path(__file__).resolve(),
                  'continuation_entrypoint_changed')
    base = prior.read(prior.verify_ref(authorization['original_configuration']))
    prior.require(authorization['original_configuration']['sha256'] == ORIGINAL_CONFIG,
                  'original_release_configuration_changed')
    current = prior.verify_ref(authorization['configuration'])
    changes = prior.read(current)
    prior.require({**base, 'provider_admission': changes['provider_admission'],
                   'local_vm_admission': changes['local_vm_admission']} == changes,
                  'continuation_changed_frozen_case_or_agent_contract')
    config, config_sha, origins = release.load_config(current)
    prior.require(config['output'] == ROOT and config['execution_enabled'] is True, 'original_runtime_changed')
    old_admission = prior.read(prior.verify_ref(base['provider_admission']))
    admission = prior.read(prior.verify_ref(config['provider_admission']))
    expiry = release.verify_provider_admission(admission, utcnow())
    issued = datetime.fromisoformat(authorization['issued_at'])
    expires = datetime.fromisoformat(authorization['expires_at'])
    prior.require(issued.utcoffset() is not None and expires.utcoffset() is not None
                  and issued <= utcnow() < expires <= expiry
                  and admission['account_identity_sha256'] == old_admission['account_identity_sha256'],
                  'continuation_provider_or_time_authorization_changed')
    return authorization, config, config_sha, origins, admission, expires


def verify_opening(authorization, budget):
    frozen_stop()
    prior.require(not os.path.lexists(budget.root / 'STOP'), 'shared_budget_stop_present')
    prior.require(not os.path.lexists(PHASE) and prior.ref(budget.state_path)['sha256'] == ORIGINAL_AUTHORITY,
                  'continuation_already_started_or_authority_changed')
    prior.require(prior.read(ROOT / 'freeze.json')['config_sha256'] == ORIGINAL_CONFIG and
                  prior.ref(ROOT / 'budget-handoff-terminal.json')['sha256'] == ORIGINAL_TERMINAL,
                  'original_release_terminal_changed')
    old_case = ROOT / 'cases' / release.CASES[0]
    prior.require(set(p.name for p in old_case.parent.iterdir()) == {release.CASES[0]} and
                  prior.ref(old_case / 'vm/receipt.json')['sha256'] == ORIGINAL_VM,
                  'prior_case_started_or_xsimd_receipt_changed')
    claim = authorization['xsimd_claim_recovery']
    recovery = prior.read(prior.verify_ref(claim))
    prior.require(claim['sha256'] == RECOVERED_CLAIM and recovery['no_build_or_Agent_executed'] is True
                  and recovery['final_probe']['processes'] == recovery['final_probe']['containers'] == [],
                  'xsimd_guest_claim_recovery_changed')
    archived = prior.verify_ref(authorization['opening_ledger_archive'])
    prior.require(prior.ref(archived)['sha256'] == prior.ref(budget.release_ledger)['sha256'] == ORIGINAL_LEDGER,
                  'original_ledger_not_preserved_exactly')
    opening = prior.read(archived)
    snapshot = budget.snapshot()
    prior.require(expected_next_arm(opening['arms']) == release.CASES[1] and
                  len(opening['intents']) == 15 and all(row['status'] == 'settled' for row in opening['intents'].values()) and
                  snapshot['owner'] == RELEASE_OWNER and snapshot['halted'] is False and
                  snapshot['release_spent_cny'] == '0.15082156' and snapshot['release_reserved_cny'] == '0',
                  'opening_ledger_not_closed_or_shared_budget_unavailable')
    return opening


def execute(path, *, check_only):
    authorization, config, config_sha, origins, admission, expires = load_inputs(path)
    authorization_ref = prior.ref(path)
    config = {**config, 'cases': remaining_cases(config['cases'])}
    budget = ReleaseBudget(config['authority_root'], ROOT, config['budget_authorization'])
    if check_only:
        with budget.lease(observe_only=True):
            verify_opening(authorization, budget)
            prior.check_local_routes(config, PHASE)
        print(json.dumps({'status': 'verified_no_dispatch', 'cases': authorization['remaining_cases'],
                          'configuration_sha256': config_sha, 'authorization': authorization_ref}))
        return 0

    native, guest, legacy, money = prior.frozen_legacy(config)
    guest._verify_interpreter({'generic_hosted': {'guest': {'python': config['python']['path'], 'version': '3.11.9',
                              'platform': 'Linux', 'executable_sha256': config['python']['sha256']}}})

    def check_dispatch():
        budget._state(RELEASE_OWNER)
        frozen_stop()
        prior.require(not os.path.lexists(PHASE / 'STOP') and utcnow() < expires,
                      'continuation_stop_or_authorization_expired')

    def credential():
        key = guest._credential_loader()
        identity = sha256(b'evidence-release061-deepseek-credential-v1\0' + key.encode('utf-8')).hexdigest()
        prior.require(identity == admission['account_identity_sha256'], 'continuation_provider_account_changed')
        official_model_metadata(legacy, key)
        return key

    with money.locked_file(ROOT / 'trial.lock'), budget.lease():
        opening = verify_opening(authorization, budget)
        prior.check_local_routes(config, PHASE)
        check_dispatch()
        budget.require_release_window()
        agent = release.extract_package(config, guest)
        PHASE.mkdir(mode=0o700)
        prior.write(PHASE / 'freeze.json', {'authorization': authorization_ref, 'config_sha256': config_sha,
                    'official_package': config['official_package'], 'original_stop': prior.ref(ROOT / 'STOP'),
                    'opening_ledger': authorization['opening_ledger_archive'], 'xsimd_status': 'timeout_unresolved'},
                    exclusive=True)
        proxy = ContinuationProxy(budget, legacy, credential, opening, check_dispatch)
        code = release.run_cases({**config, 'output': PHASE}, authorization_ref['sha256'], origins,
                                 agent, native, proxy, check_dispatch, check_case_start=budget.require_release_window)
        frozen_stop()
        verify_prefix(opening, prior.read(budget.release_ledger))
        prior.write(PHASE / 'budget-snapshot.json', budget.snapshot(), exclusive=True)
        prior.write(PHASE / 'terminal.json', {'scope': release.SCOPE, 'phase': 'remaining_four',
                    'status': 'remaining_cases_completed' if code == 0 else 'stopped',
                    'xsimd_status': 'timeout_unresolved', 'ready_for_runner': False,
                    'live_ledger': prior.ref(budget.release_ledger), 'original_ledger': authorization['opening_ledger_archive'],
                    'original_stop': prior.ref(ROOT / 'STOP')}, exclusive=True)
        return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorization', required=True, type=Path)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    try:
        return execute(prior.plain(args.authorization), check_only=args.check_only)
    except (prior.StageUncertain, TrialProxyBlocked, ValueError, OSError, KeyError, TypeError) as error:
        print(json.dumps({'status': 'blocked', 'reason': str(error)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
