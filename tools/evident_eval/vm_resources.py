"""Read-only native host admission for the two explicitly selected pilot Cases."""
import ctypes
from ctypes import wintypes
import datetime
import os
import shutil


def host_snapshot():
    if os.name!='nt':
        raise ValueError('pilot_resource_native_Windows_required')
    class Memory(ctypes.Structure):
        _fields_=[('dwLength',wintypes.DWORD),('dwMemoryLoad',wintypes.DWORD)]+[
            (name,ctypes.c_ulonglong) for name in ('total_phys','available_phys','total_page',
                'available_page','total_virtual','available_virtual','extended_virtual')]
    value=Memory();value.dwLength=ctypes.sizeof(value)
    query=ctypes.WinDLL('kernel32',use_last_error=True).GlobalMemoryStatusEx
    query.argtypes=[ctypes.POINTER(Memory)];query.restype=wintypes.BOOL
    if not query(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return dict(observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        d_free_bytes=shutil.disk_usage('D:/').free,physical_available_bytes=value.available_phys,
        source='native disk and physical-memory metadata; no lifecycle operations')


def host_check(value=None):
    value=host_snapshot() if value is None else value
    if (value.get('d_free_bytes',0)<20*2**30
            or value.get('physical_available_bytes',0)<4*2**30):
        raise ValueError('pilot_host_resource_insufficient')
    return value
