"""Read only the already configured DeepSeek profile; retain key in memory.

This never boots/mounts WSL or writes a recovered credential. The VHDX reader
is an explicitly supplied D: dependency directory, not part of the Agent ZIP.
"""
import dataclasses
import hashlib
import pathlib
import re
import shlex
import sys

VHDX=pathlib.Path('D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/active/ubuntu/ext4.vhdx')
READER=pathlib.Path('D:/竞赛/build-bench/environment/official-validator-vm-20261023/tools/python/disk-reader')


@dataclasses.dataclass(repr=False)
class Credential:
    secret:bytes
    profile:dict
    metadata:dict
    def __repr__(self): return '<ConfiguredDeepSeekCredential redacted>'


def parse_configured(environment,key,metadata):
    values={}
    try:
        text=environment.decode('utf-8-sig')
        for name in ('BB_DEV_MODEL_NAME','BB_DEV_MODEL_BASE_URL'):
            matches=re.findall(r'^\s*(?:export\s+)?'+name+r'=(.*)$',text,re.M)
            if len(matches)!=1: raise ValueError()
            parsed=shlex.split(matches[0],comments=True)
            if len(parsed)!=1: raise ValueError()
            values[name]=parsed[0]
        secret=key.strip()
        if (values['BB_DEV_MODEL_NAME']!='deepseek-flash'
                or values['BB_DEV_MODEL_BASE_URL']!='https://api.deepseek.com'
                or not secret or len(secret)>4096 or any(c<=32 or c>=127 for c in secret)):
            raise ValueError()
    except Exception: raise ValueError('configured_DeepSeek_profile_or_credential_invalid') from None
    public={**metadata,'credential_storage':'existing_VHDX_only_read_rb_memory_only',
        'credential_identity_sha256':hashlib.sha256(b'evident-provider-credential-v1\0'+secret).hexdigest(),
        'account_identity_sha256':hashlib.sha256(b'deepseek-configured-account\0'+secret).hexdigest(),
        'account_identity_kind':'configured_credential_profile'}
    return Credential(secret,{'name':'deepseek','model':'deepseek-flash','protocol':'responses',
                              'endpoint':'https://api.deepseek.com/responses'},public)


def load_configured():
    """Resolve UID1000 home then read exactly its two known configured files."""
    before=VHDX.stat()
    sys.path.insert(0,str(READER))
    from dissect.hypervisor.disk.vhdx import VHDX as Disk
    from dissect.extfs import ExtFS
    with VHDX.open('rb') as source:
        fs=ExtFS(Disk(source))
        with fs.get('/etc/passwd').open() as f: passwd=f.read().decode('utf-8')
        rows=[r.split(':') for r in passwd.splitlines() if len(r.split(':'))==7 and r.split(':')[2]=='1000']
        if len(rows)!=1: raise ValueError('configured_UID1000_home_not_unique')
        home=rows[0][5]
        if not home.startswith('/home/') or '..' in pathlib.PurePosixPath(home).parts:
            raise ValueError('configured_UID1000_home_invalid')
        paths=[home+'/.config/buildbench/'+n for n in ('deepseek-env.sh','deepseek.key')]
        nodes=[fs.get(p) for p in paths]
        if any(n.size>16384 or n.inode.i_mode&0o077 for n in nodes):
            raise ValueError('configured_credential_file_permissions_or_size_invalid')
        data=[]
        for n in nodes:
            with n.open() as f: data.append(f.read())
        metadata={'vhdx_path':str(VHDX),'vhdx_bytes':before.st_size,'vhdx_mtime_ns':before.st_mtime_ns,
                  'configured_profile':paths[0],'configured_key':paths[1],
                  'file_modes':[oct(n.inode.i_mode&0o777) for n in nodes]}
    after=VHDX.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
        raise ValueError('configured_VHDX_changed_during_read')
    return parse_configured(data[0],data[1],metadata)
