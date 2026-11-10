"""One explicitly authorized R1 on the existing cap200 Native authority.

The frozen Authority remains responsible for leases, claims, cash, reservations,
send markers, settlement and closure. This adapter changes only the immutable
group context. It neither repairs historical accounting nor creates a ledger.
"""
from hashlib import sha256
from pathlib import Path
import re


SCHEMA = 'buildbench-single-case-group-authorization-v1'
SCOPE = 'single_case_R1_same_authority'
CASE_ID = 'lp-noble-uhub-6d84782cad'
BASE_SHA256 = '98fc647b9d4310b0febd338dc0dcb00f705622f2ea833f153063e4983e40146b'

# Every predecessor field outside this list must retain its exact value. In
# particular the Native writer, period, cap amendment, source lineage, original
# ZIP, locks and three old unknown proofs are inherited without modification.
_CHANGED_FIELDS = frozenset({
    'schema', 'scope', 'fixed_denominator', 'max_workers',
    'allow_new_group_repeat_R1', 'group_id', 'experiment_id', 'config', 'freeze',
    'collection', 'pricing', 'cash_opening', 'authority_module', 'gateway_module', 'runner_module',
    'code_review', 'authorization_evidence', 'issued_at', 'code_commit',
})
_ADDED_FIELDS = frozenset({
    'case_id', 'predecessor_group', 'authority_base_module', 'gateway_base_module',
    'cash_opening',
})


def make_authority_class(base_module):
    """Return an Authority subclass over the exact supplied frozen module.

    The new group must reference this file as ``authority_module`` and the
    predecessor's original module as ``authority_base_module``. Importing this
    module and creating the class do not access the budget or the provider.
    """
    if sha256(Path(base_module.__file__).read_bytes()).hexdigest() != BASE_SHA256:
        raise ValueError('single_case_frozen_authority_source_changed')
    BaseAuthority = base_module.Authority
    need = base_module.need

    class SingleCaseAuthority(BaseAuthority):
        def _context(self, state):
            g = self._json(self.group_ref)
            n = self.n
            need(isinstance(g, dict) and g.get('schema') == SCHEMA
                 and g.get('scope') == SCOPE, 'single_case_group_scope_invalid')
            need(n.checked_reference(g['authority_base_module']) == Path(base_module.__file__).resolve(),
                 'single_case_base_authority_source_changed')

            # Use a separate base instance: its inherited _self_source uses the
            # frozen module's lexical __file__, and its cash-opening verifier is
            # bound to the predecessor group, never to a substituted new group.
            previous = BaseAuthority(self.budget, g['predecessor_group'],
                process_resolver=self.process, clock=self.clock)
            predecessor, prior_config = previous._context(state)
            need(g['authority_base_module'] == predecessor['authority_module']
                 and g['gateway_base_module'] == predecessor['gateway_module'],
                 'single_case_base_sources_not_predecessor')
            n.checked_reference(g['gateway_base_module'])
            need(set(g) <= set(predecessor) | _ADDED_FIELDS
                 and set(predecessor) <= set(g), 'single_case_unrecognized_group_field')
            need(all(g[k] == v for k, v in predecessor.items() if k not in _CHANGED_FIELDS),
                 'single_case_inherited_authority_changed')
            need(g.get('explicit_human_authorization') is True
                 and g.get('allow_new_group_repeat_R1') is False
                 and type(g.get('fixed_denominator')) is int and g['fixed_denominator'] == 1
                 and type(g.get('max_workers')) is int and g['max_workers'] == 1
                 and type(g.get('agent_total_seconds')) is int and g['agent_total_seconds'] == 1200
                 and g.get('case_id') == CASE_ID
                 and g.get('effective_combined_cap_cny') == '200',
                 'single_case_group_identity_invalid')
            need(isinstance(g.get('group_id'), str) and g['group_id'] not in ('', '.', '..')
                 and '/' not in g['group_id'] and '\\' not in g['group_id']
                 and g['group_id'] != predecessor['group_id']
                 and isinstance(g.get('experiment_id'), str) and g['experiment_id']
                 and g['experiment_id'] != predecessor['experiment_id'],
                 'single_case_namespace_invalid')
            need(n.aware(predecessor['issued_at']) <= n.aware(g['issued_at']) <= n.aware(self.clock()),
                 'single_case_authorization_time_invalid')
            need(n.checked_reference(g['authority_module']) == Path(__file__).resolve(),
                 'single_case_adapter_source_changed')
            for key in ('gateway_module', 'runner_module', 'code_review', 'authorization_evidence'):
                n.checked_reference(g[key])

            evidence = self._json(g['authorization_evidence'])
            need(evidence.get('schema') == 'buildbench-single-case-authorization-evidence-v1'
                 and evidence.get('scope') == SCOPE
                 and evidence.get('explicit_human_authorization') is True
                 and evidence.get('case_id') == CASE_ID
                 and evidence.get('predecessor_group') == g['predecessor_group']
                 and evidence.get('preserve_old_unknowns') is True
                 and evidence.get('preserve_legacy_holds') is True
                 and evidence.get('preserve_parallel_claims') is True,
                 'single_case_authorization_evidence_invalid')

            config = self._json(g['config'])
            freeze = self._json(g['freeze'])
            collection = self._json(g['collection'])
            for key in ('config', 'freeze', 'collection'):
                need(g[key] != predecessor[key]
                     and g[key]['path'] != predecessor[key]['path'],
                     'single_case_materials_not_independent')
            cases = config.get('cases', [])
            agent = config.get('agent')
            archive = agent.get('zip') if isinstance(agent, dict) else None
            need(freeze.get('simulation') is False and freeze.get('config') == config
                 and isinstance(cases, list) and len(cases) == 1
                 and cases[0].get('case_id') == CASE_ID
                 and isinstance(cases[0].get('original_sha256'), str)
                 and re.fullmatch(r'[0-9a-f]{64}', cases[0]['original_sha256']) is not None
                 and config.get('experiment_id') == g['experiment_id']
                 and config.get('model') == g['model']
                 and agent == prior_config.get('agent')
                 and isinstance(archive, dict)
                 and {key: archive.get(key) for key in ('path', 'bytes', 'sha256')} == g['agent_zip']
                 and config.get('budget', {}).get('period_authorization')
                     == prior_config['budget']['period_authorization']
                 and config.get('budget', {}).get('experiment_id') == g['experiment_id'],
                 'single_case_frozen_inputs_changed')
            need(type(collection.get('fixed_denominator')) is int
                 and collection['fixed_denominator'] == 1
                 and collection.get('fixed_case_ids') == [CASE_ID]
                 and collection.get('single_dispatcher_lock') == g['global_lock'],
                 'single_case_collection_changed')
            price = self._json(g['pricing'])
            need(price.get('model') == g['model'] and price.get('rates_cny_per_m') == base_module.RATES,
                 'single_case_tariff_changed')
            n.aware(price['valid_until'])
            need('cash_opening' in g and g['cash_opening'] != predecessor.get('cash_opening'),
                 'single_case_new_cash_opening_required')
            self._cash_opening_static(g)
            return g, config

    return SingleCaseAuthority
