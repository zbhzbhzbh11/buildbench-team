"""Independent evidence classification; no model text grants verification."""


def load_registered_checks(config: dict, original_sha256: str, review: dict) -> list:
    import fnmatch
    import hashlib
    import json
    from pathlib import Path
    path=config.get('functional_review',{}).get('registry_path')
    if not path:return []
    registry=Path(path).resolve(strict=True)
    entries=json.loads(registry.read_text(encoding='utf-8')).get('checks',[])
    selected=[]
    for entry in entries:
        if entry.get('original_sha256')!=original_sha256 or not entry.get('expected_basis'):continue
        script=(registry.parent/entry['script']).resolve(strict=True)
        if not script.is_relative_to(registry.parent) or script.is_symlink():raise ValueError('Unsafe trusted check path')
        raw=script.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=entry['script_sha256']:raise ValueError('Trusted check hash mismatch')
        contracts=[c for c in review['affected_contracts'] if any(fnmatch.fnmatchcase(c,p) for p in entry.get('contract_patterns',[]))]
        selected.append({**entry,'script_content':raw.decode('utf-8'),'covers_contracts':contracts,'trusted':True})
    return selected


def container_checks_script(checks: list) -> str:
    """Trusted Python check definitions execute inside the existing build container."""
    import base64
    import json
    if not checks:return ''
    data=base64.b64encode(json.dumps(checks).encode()).decode()
    return """python3 - <<'PYQUALITY'
import base64,json,time,subprocess,traceback
from pathlib import Path
checks=json.loads(base64.b64decode('CHECK_DATA'))
deadline=time.monotonic()+300
results=[]
rpms=list(Path('/tmp/rpmbuild/RPMS').rglob('*.rpm'))
try:
    with open('/output/functional-install.log','wb') as output:
        installed=subprocess.run(['rpm','-Uvh']+[str(p) for p in rpms],stdout=output,stderr=subprocess.STDOUT,timeout=min(120,max(1,deadline-time.monotonic()))).returncode==0
except Exception: installed=False
for index,check in enumerate(checks):
    item={k:v for k,v in check.items() if k!='script_content'}
    item.update(status='environment_error',tests_run=0)
    if not installed or deadline<=time.monotonic():
        item['reason']='Candidate install unavailable or total deadline exceeded'
        results.append(item);continue
    script=Path('/tmp/evident-independent-%d.py'%index)
    body=check['script_content']
    wrapper='''import json,traceback
try:
    namespace={}
    exec(compile(CONTENT, '<trusted-check>', 'exec'),namespace)
    count=namespace['check']()
    print('EVIDENT_FUNCTION='+json.dumps(dict(status='passed',tests_run=int(count))))
except AssertionError:
    traceback.print_exc()
    print('EVIDENT_FUNCTION='+json.dumps(dict(status='failed',tests_run=1)))
except Exception:
    traceback.print_exc()
    print('EVIDENT_FUNCTION='+json.dumps(dict(status='environment_error',tests_run=0)))
'''.replace('CONTENT',repr(body))
    script.write_text(wrapper,encoding='utf-8')
    log=Path('/output/functional-%d.log'%index)
    try:
        with log.open('wb') as output:
            subprocess.run(['/usr/bin/python3.13',str(script)],cwd='/tmp',stdout=output,stderr=subprocess.STDOUT,timeout=min(120,int(check.get('timeout',120)),max(1,deadline-time.monotonic())))
        records=[line.split('=',1)[1] for line in log.read_text(encoding='utf-8',errors='replace').splitlines() if line.startswith('EVIDENT_FUNCTION=')]
        if records:item.update(json.loads(records[-1]))
    except subprocess.TimeoutExpired:item.update(status='timeout',reason='Independent check deadline exceeded')
    except Exception as exc:item['reason']=type(exc).__name__
    item['log_name']=log.name
    results.append(item)
Path('/output/functional-checks.json').write_text(json.dumps(dict(results=results)),encoding='utf-8')
PYQUALITY
""".replace('CHECK_DATA',data)


def classify_functional_review(build: dict, review: dict, checks: dict) -> dict:
    candidate=build.get('candidate_sha256') or build.get('source_sha256')
    needed=set(review.get('affected_contracts',[])); risks=set(review.get('risks',[]))
    result=dict(status='pending',effective_repair=False,candidate_sha256=candidate,
                missing_coverage=sorted(needed),reason='Insufficient trusted functional evidence',checks=checks.get('results',[]),risks=sorted(risks))
    if (build.get('status')!='succeeded' or build.get('artifacts_checked') is not True
            or review.get('candidate_sha256')!=candidate or checks.get('candidate_sha256')!=candidate
            or not build.get('environment_fingerprint') or checks.get('environment_fingerprint')!=build['environment_fingerprint']):return result
    covered,covered_risks=set(),set(); trusted_count=0
    for item in checks.get('results',[]):
        if item.get('trusted') is not True or not item.get('expected_basis') or item.get('tests_run',0)<1:continue
        if item.get('status')=='failed':
            result.update(status='regression_found',reason='Trusted original contract check failed')
            return result
        if item.get('status')=='passed':
            covered.update(item.get('covers_contracts',[]));covered_risks.update(item.get('covers_risks',[]));trusted_count+=1
    result['missing_coverage']=sorted(needed-covered)+['risk:'+r for r in sorted(risks-covered_risks)]
    if (trusted_count and not result['missing_coverage'] and 'unknown_semantics' not in risks
            and review.get('intent_complete') is True and review.get('original_checks_preserved') is True):
        result.update(status='verified',effective_repair=True,reason='Trusted checks cover identified contracts; limited to recorded scope')
    return result


def run_registered_checks(context: dict, review: dict, executor) -> dict:
    import hashlib
    import time
    from pathlib import Path
    deadline=time.monotonic()+300
    results=[]
    for check in context.get('registered_checks',[]):
        item={**check,'trusted':False,'tests_run':0,'status':'environment_error'}
        try:
            path=Path(check['script_path']).resolve(strict=True)
            trusted=Path(context['trusted_root']).resolve(strict=True)
            if not path.is_relative_to(trusted) or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=check['script_sha256']:
                raise ValueError('Check definition is not trusted')
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            observed=executor(check,min(120,int(check.get('timeout',120)),remaining))
            item.update(observed,trusted=True)
        except Exception as exc:item['reason']=type(exc).__name__
        results.append(item)
    return dict(candidate_sha256=review['candidate_sha256'],environment_fingerprint=context.get('environment_fingerprint'),results=results)
