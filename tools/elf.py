"""Bounded read-only ELF payload checks, adapted from team EvidenT (MIT).

No extracted links or package programs are executed. This does not establish
optional instruction-set support, every ABI property, or static archive members.
"""
import subprocess
import tarfile
import tempfile
from pathlib import Path,PurePosixPath


def inspect_elf_header(header,target,package_arch=None):
    if not header.startswith(b'\x7fELF'):return None
    machines={'amd64':62,'x86_64':62,'arm64':183,'aarch64':183,'riscv64':243}
    if target not in machines:raise ValueError('unsupported_elf_target')
    if len(header)<64 or header[4:7]!=b'\x02\x01\x01':raise ValueError('unsupported_elf_class_or_endianness')
    machine=int.from_bytes(header[18:20],'little')
    if machine!=machines[target]:raise ValueError('elf_target_machine_mismatch')
    if package_arch=='all':raise ValueError('architecture_all_contains_elf')
    return {'machine':machine,'class':64,'endianness':'little'}


def inspect_deb_payload(package,target,package_arch):
    headers=[];total=0
    with tempfile.TemporaryFile() as stream:
        subprocess.run(['dpkg-deb','--fsys-tarfile',str(package)],stdout=stream,stderr=subprocess.PIPE,check=True,timeout=120)
        stream.seek(0)
        with tarfile.open(fileobj=stream,mode='r|') as tar:
            for member in tar:
                path=PurePosixPath(member.name)
                if path.is_absolute() or '..' in path.parts:raise ValueError('unsafe_package_payload_path')
                if member.isdir() or member.issym() or member.islnk():continue
                if not member.isfile():raise ValueError('unsupported_package_payload_type')
                total+=member.size
                if total>4*1024**3:raise ValueError('package_payload_too_large')
                source=tar.extractfile(member)
                checked=inspect_elf_header(source.read(64),target,package_arch)
                if checked:headers.append({'path':member.name,**checked})
    return headers
