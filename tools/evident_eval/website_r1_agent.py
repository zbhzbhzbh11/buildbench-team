"""Explicit supported experiment identities; never changes an Agent's code.

These are package bindings, not Smoke qualifications or permission to publish.
The legacy identity remains available to its existing Runner configurations.
"""
from pathlib import Path
from .source import sha

MAX_ORIGINAL_LOG_BYTES=128*1024*1024
ORIGINAL_LOG_VERSIONS=('0.1.14','0.1.15','0.1.16')

IDENTITIES={
    '2a3a2ac70c8ab5f9ee0613ef46cf253f0652cbbde533c0604142bb990b6f076f':dict(
        version='0.1.15',source_commit='7874977922a3c9d9530d58455438e3bf313360a2',zip_bytes=2207863,
        publication_status='local_only_license_review_pending'),
    '3017a6cf38ccd37de41de205d1ec167b12bdb9743c29c55521fd9c3ade5896a1':dict(
        version='0.1.16',source_commit='4584057342d0ca7840ac5708fd30ce7021db98ae',zip_bytes=2209056,
        publication_status='local_only_license_review_pending',max_original_log_bytes=3*1024**3),
    'bb92943048e15e7272d0eb4b28b8ad43b5622d0851cf100bf9ff3540b815dcd6':dict(
        version='0.1.14',source_commit='f322049fd49f675daa54794f7e66ec2d339aa0e6',zip_bytes=2203232,
        publication_status='local_only_license_review_pending'),
    'bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769':dict(
        version='0.1.12',source_commit='42b3326893e0652e641293b78d571880548af097',zip_bytes=None,
        publication_status='legacy_identity_only_not_a_new_qualification')}


def validate(config,*,check_package=False):
    expected=IDENTITIES.get(config.get('package_sha256'))
    if (expected is None or config.get('agent_source_commit')!=expected['source_commit']
            or config.get('agent_version',expected['version'])!=expected['version']):
        raise ValueError('website_R1_Agent_identity_not_supported_or_mismatched')
    if check_package:
        path=Path(config.get('agent_package',''))
        if (path.is_symlink() or not path.is_file() or sha(path)!=config['package_sha256']
                or expected['zip_bytes'] is not None and path.stat().st_size!=expected['zip_bytes']):
            raise ValueError('website_R1_Agent_package_changed')
    return dict(expected)


def freeze_fields(template):
    expected=validate(template,check_package=True)
    return dict(agent_source_commit=expected['source_commit'],agent_version=expected['version'],
        package_sha256=template['package_sha256'],agent_package=str(Path(template['agent_package']).absolute()),
        hosted_smoke_receipt=template.get('hosted_smoke_receipt'),
        hosted_smoke_receipt_sha256=template.get('hosted_smoke_receipt_sha256'))


def original_log_limit(config=None):
    # Only the exact streaming implementation receives the larger allowance.
    # Legacy and unversioned callers retain their original memory guard.
    if config is not None and config.get('agent_version')=='0.1.16':
        return validate(config)['max_original_log_bytes']
    return MAX_ORIGINAL_LOG_BYTES


def validate_input_log(binding,config=None):
    """The selected unchanged Agent's exact read_log reads its initial log file.

    An archive URI in an excerpt header is an archive for humans, not a log-tool
    capability. Do not quietly replace that contract or change the Agent.
    """
    if binding.get('ready') is False and binding.get('blocking_reason'):return False
    size=binding.get('initial_log_bytes')
    if type(size) is not int or not 0<size<=original_log_limit(config):
        raise ValueError('website_R1_selected_Agent_original_log_size_missing_or_exceeds_limit')
    if (binding.get('initial_log_delivery')!='original_bytes'
            or binding.get('agent_log_sha256')!=binding.get('initial_log_sha256')
            or not isinstance(binding.get('initial_log_sha256'),str)
            or len(binding['initial_log_sha256'])!=64):
        raise ValueError('website_R1_selected_Agent_original_log_tool_access_missing')
    return True
