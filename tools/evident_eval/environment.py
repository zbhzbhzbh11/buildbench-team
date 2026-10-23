"""Explicit host build profiles. No host-architecture or distro inference."""
import importlib.util
import json
import re
from dataclasses import dataclass
from pathlib import Path

# Load the exact vocabulary shipped with the Agent without binding the generic
# `src` package name, which may already refer to another staged Agent version.
_path = Path(__file__).resolve().parents[2] / 'agents/evident-buildbench/src/architecture.py'
_spec = importlib.util.spec_from_file_location('_evident_architecture', _path)
_architecture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_architecture)
normalize_arch = _architecture.normalize_arch
architecture_profile = _architecture.architecture_profile
case_architectures = _architecture.case_architectures
RELEASES = {'focal': '20.04', 'jammy': '22.04', 'kinetic': '22.10',
            'mantic': '23.10', 'noble': '24.04', 'oracular': '24.10',
            'plucky': '25.04', 'questing': '25.10', 'resolute': '26.04'}


@dataclass(frozen=True)
class BuildEnvironment:
    image: str
    architecture: str
    distribution: str
    release: str
    series: str
    network: str = 'none'
    timeout_seconds: int = 3600

    @property
    def platform(self):
        return architecture_profile(self.architecture)['docker']

    @property
    def debian_arch(self):
        return architecture_profile(self.architecture)['debian']

    @classmethod
    def from_dict(cls, value, case):
        if not isinstance(value, dict):
            raise ValueError('invalid_build_profile')
        image = value.get('image', '')
        if not isinstance(image, str) or not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', image):
            raise ValueError('build_profile_requires_pinned_image')
        architecture = normalize_arch(value.get('architecture'))
        platform = case.get('platform', {})
        if architecture != normalize_arch(platform.get('target_arch')):
            raise ValueError('profile_target_mismatch')
        distribution, release, series = (value.get(k) for k in ('distribution', 'release', 'series'))
        if distribution != 'ubuntu' or series not in RELEASES or RELEASES[series] != release:
            raise ValueError('unsupported_distribution_release')
        if platform.get('distribution', distribution) != distribution or platform.get('series', series) != series:
            raise ValueError('profile_case_environment_mismatch')
        if value.get('platform', architecture_profile(architecture)['docker']) != architecture_profile(architecture)['docker']:
            raise ValueError('profile_platform_mismatch')
        timeout = value.get('timeout_seconds', 3600)
        if type(timeout) is not int or not 1 <= timeout <= 86400 or value.get('network', 'none') != 'none':
            raise ValueError('invalid_build_resource_policy')
        return cls(image, architecture, distribution, release, series, 'none', timeout)


def load_cases(path):
    value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    rows = value.get('cases') if isinstance(value, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('empty_case_manifest')
    cases = {}
    for row in rows:
        case = row.get('case', row) if isinstance(row, dict) else None
        if not isinstance(case, dict) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', case.get('case_id', '')):
            raise ValueError('invalid_case_manifest_entry')
        cid = case['case_id']
        if cid in cases:
            raise ValueError('duplicate_case_id')
        case_architectures(case.get('platform'))
        cases[cid] = case
    return cases

