"""Read only bounded ELF headers; validate regular files without executing them."""
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from .environment import architecture_profile
from .host_tools import run_tool


def inspect_elf(path, target, package_arch=None):
    path = Path(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        return None
    with path.open('rb') as stream:
        header = stream.read(64)
    if not header.startswith(b'\x7fELF'):
        return None
    if len(header) < 64 or header[4] != 2 or header[5] != 1 or header[6] != 1:
        raise ValueError('unsupported_elf_class_or_endianness')
    machine = int.from_bytes(header[18:20], 'little')
    if machine != architecture_profile(target)['elf_machine']:
        raise ValueError('elf_target_machine_mismatch')
    if package_arch == 'all':
        raise ValueError('architecture_independent_package_contains_elf')
    return {'machine': machine, 'class': 64, 'endianness': 'little'}


def inspect_deb_payload(package, target, package_arch):
    # dpkg-deb --fsys-tarfile streams the data archive; Python controls extraction,
    # so absolute names, parent traversals and archive link tricks are rejected.
    import tarfile
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / 'payload.tar'
        with archive.open('wb') as stream:
            run_tool(['dpkg-deb', '--fsys-tarfile', str(package)], stdout=stream,
                           stderr=subprocess.PIPE, check=True, timeout=120)
        headers = []
        total = 0
        with tarfile.open(archive) as tar:
            for member in tar:
                name = Path(member.name)
                if name.is_absolute() or '..' in name.parts:
                    raise ValueError('unsafe_package_payload_path')
                if member.isdir() or member.issym() or member.islnk():
                    continue  # Never follow or extract package links.
                if not member.isfile():
                    raise ValueError('unsupported_package_payload_type')
                total += member.size
                if total > 4 * 1024**3:
                    raise ValueError('package_payload_too_large')
                source = tar.extractfile(member)
                header = source.read(64)
                if header.startswith(b'\x7fELF'):
                    probe = Path(directory) / 'header'
                    probe.write_bytes(header)
                    headers.append({'path': member.name, **inspect_elf(probe, target, package_arch)})
        return headers

