"""Target architecture vocabulary shared by the Agent and host tooling."""
ALIASES = {'amd64': 'x86_64', 'x86_64': 'x86_64', 'arm64': 'aarch64',
           'aarch64': 'aarch64', 'riscv64': 'riscv64', 'risc-v64': 'riscv64'}
PROFILES = {
    'x86_64': {'debian': 'amd64', 'docker': 'linux/amd64', 'elf_machine': 62},
    'aarch64': {'debian': 'arm64', 'docker': 'linux/arm64', 'elf_machine': 183},
    'riscv64': {'debian': 'riscv64', 'docker': 'linux/riscv64', 'elf_machine': 243},
}


def normalize_arch(value):
    if not isinstance(value, str) or value.strip().lower() not in ALIASES:
        raise ValueError('unsupported_architecture')
    return ALIASES[value.strip().lower()]


def architecture_profile(value):
    name = normalize_arch(value)
    return {'name': name, **PROFILES[name]}


def case_architectures(platform):
    if not isinstance(platform, dict):
        raise ValueError('invalid_platform')
    source = normalize_arch(platform.get('source_arch'))
    target = normalize_arch(platform.get('target_arch'))
    direction = platform.get('direction')
    if direction is not None:
        if not isinstance(direction, str) or direction.count('-to-') != 1:
            raise ValueError('invalid_direction')
        left, right = direction.split('-to-')
        if (normalize_arch(left), normalize_arch(right)) != (source, target):
            raise ValueError('conflicting_direction')
    return source, target

