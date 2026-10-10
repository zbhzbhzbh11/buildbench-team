"""Bound facts and narrow queries; never execute a model-supplied shell command."""
import hashlib
import json
import re
import shlex


def collect_build_facts(context: dict) -> dict:
    facts = {key: context.get(key) for key in ('candidate_sha256','image_id','packages','python','compiler','defines','architecture')}
    facts['packages'] = sorted(facts.get('packages') or [])
    facts['fingerprint'] = hashlib.sha256(json.dumps(facts,sort_keys=True).encode()).hexdigest()
    return facts


def validate_query(kind: str, query: str) -> None:
    if kind not in {'dependencies','files','python_api','pkgconfig','header'}:
        raise ValueError('Unknown query kind')
    if not isinstance(query,str) or not re.fullmatch(r'[A-Za-z0-9_.+-]{1,120}',query) or '..' in query:
        raise ValueError('Query must be a literal package/module/header identifier')


def claim_probe(state: dict, package: str) -> int:
    used = state.get(package,0)
    if used >= 2:
        raise ValueError('Shared preparation/environment probe budget exhausted (2)')
    state[package] = used+1
    return used+1


def query_script(kind: str, query: str, python: str) -> str:
    validate_query(kind,query)
    q = shlex.quote(query)
    if kind == 'dependencies':
        return f"rpm -qa | grep -F -- {q} | head -80"
    if kind == 'files':
        return f"rpm -qal | grep -F -- {q} | head -120"
    if kind == 'header':
        return f"find /usr/include -type f -name {q} -exec head -200 {{}} \\;"
    if kind == 'pkgconfig':
        return f"pkg-config --modversion --cflags --libs {q}"
    return f'''cd /tmp
{shlex.quote(python)} - {q} <<'PYAPI'
import importlib,inspect,sys
m=importlib.import_module(sys.argv[1])
print('module',m.__name__,'file',getattr(m,'__file__',None))
for name in sorted(n for n in dir(m) if not n.startswith('_'))[:80]:
    value=getattr(m,name)
    try: print(name,inspect.signature(value))
    except (ValueError,TypeError): print(name,type(value).__name__)
PYAPI
'''


def facts_script(defines: list[str]) -> str:
    encoded = json.dumps(defines)
    return """python3 - <<'PYFACTS'
import json,subprocess,platform
from pathlib import Path
def out(args):
    try: return subprocess.check_output(args,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',timeout=20).strip()
    except Exception: return 'unavailable'
data=dict(packages=out(['rpm','-qa','--qf','%{NAME} %{VERSION}-%{RELEASE} %{ARCH}\\n']).splitlines(),python=out(['/usr/bin/python3.13','--version']),compiler=out(['gcc','--version']).splitlines()[0],architecture=platform.machine(),defines=DEFINES)
Path('/output/environment-facts.json').write_text(json.dumps(data),encoding='utf-8')
PYFACTS
""".replace('DEFINES',repr(json.loads(encoded)))
