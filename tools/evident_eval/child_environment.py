"""Explicit runtime environment boundary for non-model child processes."""
import os

# Runtime values only. Provider credentials and configuration-file references
# are deliberately not accepted, including arbitrary unknown credential names.
RUNTIME_KEYS = frozenset({'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG',
    'LC_ALL', 'LC_CTYPE', 'TZ', 'TMPDIR', 'TMP', 'TEMP', 'TERM',
    'SOURCE_DATE_EPOCH', 'PYTHONDONTWRITEBYTECODE'})


def child_environment(source=None):
    source = os.environ if source is None else source
    result = {key: value for key, value in source.items()
              if key in RUNTIME_KEYS and isinstance(value, str) and '\0' not in value}
    result.setdefault('PATH', '/usr/bin:/bin')
    return result
