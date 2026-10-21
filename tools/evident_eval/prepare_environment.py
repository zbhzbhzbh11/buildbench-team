"""Prepare an additive Ubuntu 24.04 toolchain image from local layers only."""
import argparse
import json
import re
import shlex
import subprocess
import uuid
from pathlib import Path
from .environment import architecture_profile
from .source import save

PACKAGES = 'build-essential dpkg-dev devscripts equivs fakeroot binutils file python3 git ca-certificates'


def preparation_script(mirror=None, ca=False):
    if mirror is not None and not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?', mirror):
        raise ValueError('mirror_requires_https_origin_without_credentials')
    replacements = ["'s@http://@https://@g'"]
    if mirror:
        for origin, path in [('archive.ubuntu.com/ubuntu','ubuntu'),
                             ('security.ubuntu.com/ubuntu','ubuntu'),
                             ('ports.ubuntu.com/ubuntu-ports','ubuntu-ports')]:
            replacements.append(shlex.quote('s@https://' + origin + '@' + mirror + '/' + path + '@g'))
    sed = ' '.join('-e ' + item for item in replacements)
    opts = '-o Acquire::Retries=1 -o Acquire::https::Timeout=30'
    if ca:
        opts += ' -o Acquire::https::CaInfo=/host-ca.crt'
    return '\n'.join([
        'set -eu', 'export DEBIAN_FRONTEND=noninteractive',
        '. /etc/os-release', 'test "$ID" = ubuntu && test "$VERSION_ID" = 24.04',
        "find /etc/apt -maxdepth 2 -type f \\( -name '*.sources' -o -name '*.list' \\) -exec sed -i " + sed + ' {} +',
        'apt-get ' + opts + ' -o APT::Update::Error-Mode=any update',
        'apt-get ' + opts + ' install -y --no-install-recommends ' + PACKAGES,
        'mkdir -p /opt/evident-environment',
        'dpkg-query -W > /opt/evident-environment/installed-packages.txt',
        'gcc --version > /opt/evident-environment/gcc.txt',
        'dpkg --print-architecture > /opt/evident-environment/architecture.txt',
        'cp /etc/os-release /opt/evident-environment/os-release.txt',
        'cp -a /etc/apt/sources.list.d /opt/evident-environment/', ''])


def prepare(architecture, output, base='ubuntu:24.04', mirror=None, ca_file=None):
    profile = architecture_profile(architecture)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('preserve_existing_environment_output')
    script = preparation_script(mirror, ca_file is not None)
    inspect = subprocess.run(['docker','image','inspect','--platform',profile['docker'],base],
                             capture_output=True,check=True,timeout=30)
    metadata = json.loads(inspect.stdout)[0]
    if metadata['Architecture'] != profile['debian']:
        raise ValueError('base_image_architecture_mismatch')
    output.mkdir(parents=True)
    (output/'prepare.sh').write_text(script,encoding='utf-8',newline='\n')
    token = uuid.uuid4().hex
    name = 'evident-env-' + token
    tag = 'evident-debian-builder:noble-' + profile['debian'] + '-' + token[:12]
    command = ['docker','run','--name',name,'--label','evident.environment='+token,
               '--pull','never','--platform',profile['docker'],'--cpus','2','--memory','2g',
               '--pids-limit','512','--entrypoint','/bin/sh']
    if ca_file:
        certificate = Path(ca_file).resolve(strict=True)
        command += ['-v',str(certificate)+':/host-ca.crt:ro']
    command += [metadata['Id'],'-c',script]
    save(output/'source-image.json',{k:metadata.get(k) for k in ('Id','RepoDigests','Architecture','Created')})
    try:
        with (output/'prepare.log').open('wb') as stream:
            subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=1800)
        subprocess.run(['docker','cp',name+':/opt/evident-environment',str(output/'inventory')],check=True,timeout=60)
        commit = subprocess.run(['docker','commit','--change','ENTRYPOINT []','--change','CMD ["/bin/bash"]',
                                  name,tag],capture_output=True,check=True,timeout=120)
        image = commit.stdout.decode().strip()
        value = {'image':image,'architecture':profile['name'],'distribution':'ubuntu',
                 'release':'24.04','series':'noble','network':'none','timeout_seconds':3600}
        save(output/'profile.json',value)
        save(output/'provenance.json',{'tag':tag,'base_image':metadata['Id'],'mirror':mirror,
                                      'architecture':profile['name'],'profile':value})
        return value
    finally:
        owned = subprocess.run(['docker','inspect','--format','{{index .Config.Labels "evident.environment"}}',name],
                               capture_output=True,timeout=30)
        if owned.returncode == 0 and owned.stdout.decode().strip() == token:
            subprocess.run(['docker','rm','-f',name],capture_output=True,timeout=30)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--architecture',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--base',default='ubuntu:24.04')
    parser.add_argument('--mirror')
    parser.add_argument('--ca-file',type=Path)
    args=parser.parse_args()
    print(json.dumps(prepare(args.architecture,args.output,args.base,args.mirror,args.ca_file),indent=2))


if __name__=='__main__':
    main()

