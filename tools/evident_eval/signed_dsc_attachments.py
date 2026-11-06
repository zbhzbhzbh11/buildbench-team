"""Recognize detached orig signatures in a verified archived native DSC reader."""

import base64
import binascii
from pathlib import Path
import re
import tarfile


_ORIG_SIGNATURE = re.compile(r'.+\.orig(?:-[a-zA-Z0-9][a-zA-Z0-9.+-]*)?\.tar\.(?:gz|bz2|xz|lzma|zst)\.asc\Z')
_BEGIN = b'-----BEGIN PGP SIGNATURE-----'
_END = b'-----END PGP SIGNATURE-----'
_MAX_ARMOR_BYTES = 128 * 1024


def _signature_packet(data):
    """Check the complete packet envelope without claiming signature trust."""
    if len(data) < 3 or not data[0] & 0x80:
        return False
    header, first = data[:2]
    if header & 0x40:
        if header & 0x3f != 2:
            return False
        if first < 192:
            size, offset = first, 2
        elif first < 224:
            size, offset = (first - 192) * 256 + data[2] + 192, 3
        elif first == 255 and len(data) >= 6:
            size, offset = int.from_bytes(data[2:6], 'big'), 6
        else:
            return False
    else:
        length_type = header & 3
        if (header >> 2) & 0xf != 2 or length_type == 3:
            return False
        offset = 1 + (1 << length_type)
        size = int.from_bytes(data[1:offset], 'big')
    return 0 < size == len(data) - offset and data[offset] in (3, 4, 5, 6)


def _crc24(data):
    value = 0xb704ce
    for octet in data:
        value ^= octet << 16
        for _ in range(8):
            value <<= 1
            if value & 0x1000000:
                value ^= 0x1864cfb
    return value.to_bytes(3, 'big')


def _check_signature_format(path, size):
    if size > _MAX_ARMOR_BYTES:
        raise ValueError('invalid_dsc_signature_format')
    lines = path.read_bytes().splitlines()
    try:
        if len(lines) < 4 or lines[0] != _BEGIN or lines[-1] != _END:
            raise ValueError
        separator = lines.index(b'', 1, -1)
        if any(not re.fullmatch(rb'[A-Za-z][A-Za-z0-9-]*: [ -~]*', line) for line in lines[1:separator]):
            raise ValueError
        payload = lines[separator + 1:-1]
        crc = base64.b64decode(payload.pop()[1:], validate=True) if payload and payload[-1].startswith(b'=') else None
        if not payload or any(not line for line in payload):
            raise ValueError
        packet = base64.b64decode(b''.join(payload), validate=True)
        if not _signature_packet(packet) or (crc is not None and crc != _crc24(packet)):
            raise ValueError
    except (ValueError, binascii.Error) as error:
        raise ValueError('invalid_dsc_signature_format') from error


def _read_signed_dsc(native, source, case, dsc, fields):
    if fields.get('Source') != case['package']['name'] or fields.get('Version') != case['package']['version']:
        raise ValueError('dsc_package_identity_mismatch')
    attachments = {}
    for line in fields.get('Checksums-Sha256', '').splitlines():
        if not line.strip():
            continue
        words = line.split()
        if len(words) != 3:
            raise ValueError('invalid_dsc_checksums')
        digest, size, name = words
        native._name(name)
        if '/' in name or name in attachments or not re.fullmatch('[0-9a-f]{64}', digest) or not size.isdigit():
            raise ValueError('invalid_dsc_source_name')
        path = native._plain(source / name)
        if not path.is_file() or path.stat().st_size != int(size) or native._sha(path) != digest:
            raise ValueError('dsc_source_checksum_mismatch')
        attachments[name] = (path, {'name': name, 'bytes': int(size), 'sha256': digest})
    if not attachments:
        raise ValueError('dsc_attachments_required')
    for name, (path, ref) in attachments.items():
        if name.endswith('.asc'):
            if not _ORIG_SIGNATURE.fullmatch(name):
                raise ValueError('invalid_dsc_signature_role')
            if name.removesuffix('.asc') not in attachments:
                raise ValueError('dsc_signature_companion_required')
            _check_signature_format(path, ref['bytes'])
        elif '.tar.' in name or name.endswith('.tar'):
            try:
                rows = native.inspect_tar(path, strip_first_component='.debian.tar' not in name)
            except tarfile.TarError as error:
                raise ValueError('invalid_dsc_source_archive') from error
            duplicates = [{'path': row['path'], 'entries': row['duplicate_entries']}
                          for row in rows if row.get('duplicate_entries')]
            if duplicates:
                ref['archive_duplicate_evidence'] = duplicates
    return dsc, [ref for _, ref in attachments.values()]


def install_signed_dsc_reader(native):
    """Amend only this fresh, checked module instance for preparation and export."""
    if hasattr(native, '_signed_dsc_overlay_path'):
        raise ValueError('signed_dsc_reader_already_installed')
    original = native._dsc

    def read(source, case):
        dscs = list(source.glob('*.dsc'))
        if len(dscs) != 1:
            return original(source, case)
        dsc = dscs[0]
        fields = native._fields(dsc.read_text(encoding='utf-8-sig'))
        names = [line.split()[-1] for line in fields.get('Checksums-Sha256', '').splitlines() if line.strip()]
        if not any(name.endswith('.asc') for name in names):
            return original(source, case)
        return _read_signed_dsc(native, source, case, dsc, fields)

    native._dsc = read
    native._signed_dsc_overlay_path = Path(__file__).resolve()
    return native
