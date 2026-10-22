"""Host-only three-architecture profiles, adapted from team EvidenT (MIT)."""
import re

ALIASES={'amd64':'x86_64','x86_64':'x86_64','x86-64':'x86_64','arm64':'aarch64','aarch64':'aarch64','riscv64':'riscv64','risc-v64':'riscv64'}
PROFILES={'x86_64':('amd64',62),'aarch64':('arm64',183),'riscv64':('riscv64',243)}
RELEASES={'focal':'20.04','groovy':'20.10','hirsute':'21.04','impish':'21.10','jammy':'22.04','kinetic':'22.10',
          'lunar':'23.04','mantic':'23.10','noble':'24.04','oracular':'24.10','plucky':'25.04','questing':'25.10','resolute':'26.04'}


def architecture_profile(value):
    normalized=ALIASES.get(value.strip().lower()) if isinstance(value,str) else None
    if normalized is None:raise ValueError('unsupported_architecture')
    debian,machine=PROFILES[normalized]
    return {'name':normalized,'debian':debian,'docker':'linux/'+debian,'elf_machine':machine}


def validate_direction(platform):
    target=architecture_profile(platform.get('target_arch'))
    direction=platform.get('direction')
    if direction is not None:
        if not isinstance(direction,str) or direction.count('-to-')!=1:raise ValueError('invalid_direction')
        left,right=direction.split('-to-')
        if (architecture_profile(left)['name']!=architecture_profile(platform.get('source_arch'))['name'] or
                architecture_profile(right)['name']!=target['name']):raise ValueError('conflicting_direction')
    return target


class BuildEnvironment:
    def __init__(self,image,architecture,distribution,release,series,timeout_seconds=None):
        self.image=image;self.architecture=architecture;self.distribution=distribution
        self.release=release;self.series=series;self.timeout_seconds=timeout_seconds;self.network='none'

    @property
    def platform(self):return architecture_profile(self.architecture)['docker']

    @classmethod
    def from_dict(cls,value,case):
        if not isinstance(value,dict):raise ValueError('invalid_build_profile')
        image=value.get('image')
        if not isinstance(image,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',image):raise ValueError('pinned_build_image_required')
        target=validate_direction(case.get('platform',{}));arch=architecture_profile(value.get('architecture'))
        if arch['name']!=target['name']:raise ValueError('profile_target_mismatch')
        series=value.get('series');release=value.get('release');distribution=value.get('distribution')
        platform=case.get('platform',{})
        if (distribution!='ubuntu' or RELEASES.get(series)!=release or platform.get('distribution')!=distribution or
                platform.get('series')!=series or value.get('network','none')!='none' or
                value.get('platform',arch['docker'])!=arch['docker']):raise ValueError('profile_environment_mismatch')
        timeout=value.get('timeout_seconds')
        if timeout is not None and (type(timeout) is not int or timeout<1):raise ValueError('invalid_build_timeout')
        return cls(image,arch['name'],distribution,release,series,timeout)
