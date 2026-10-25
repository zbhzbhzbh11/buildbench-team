"""Bounded public package/log evidence; no shell or build capability exposed."""
import difflib,hashlib,json,pathlib,re,subprocess,tempfile,time,os
from .source import inventory
from .acceptance import review_tests,execution_evidence


def locked_packages(case_dir,identity=None):
    root=pathlib.Path(case_dir).resolve();lock=root/'config/dependency-lock.json'
    manifest=json.loads((root/'manifest.json').read_text());raw=lock.read_bytes()
    if identity and identity.get('dependency_lock_hash')!=hashlib.sha256(raw).hexdigest():raise ValueError('dependency_lock_mismatch')
    packages=json.loads(raw)['dependencies'];directories=[]
    for name in manifest['build']['dependency_dirs']:
        path=(root/name).resolve()
        if not path.is_relative_to(root):raise ValueError('dependency_directory_escape')
        directories.append(path)
    result=[]
    for item in packages:
        name=item['filename']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_%~-]*\.deb',name):raise ValueError('unsafe_dependency_filename')
        paths=[d/name for d in directories if (d/name).is_file()]
        if len(paths)!=1 or paths[0].is_symlink():raise ValueError('frozen_package_unavailable')
        result.append((paths[0],item))
    return result


def query_index(index,query,identity,expected,candidate,limit=80,complete=True):
    base={'candidate_hash':candidate,'evidence_type':'frozen_package_contents','environment':identity,
          'installation_status':'unknown','observed_at':time.time(),'matches':[],'truncated':False}
    if identity!=expected:return {**base,'status':'unknown','reason':'environment_identity_mismatch'}
    matches=[]
    for package in index:
        files=[p for p in package.get('files',[]) if query in p or query in package.get('package','')]
        for name in files:matches.append({k:package.get(k) for k in ('package','version','sha256','path')}|{'file':name})
    return {**base,'status':'found' if matches else 'not_found' if complete else 'unknown',
            'reason':None if matches or complete else 'incomplete_package_inventory',
            'matches':matches[:limit],'truncated':len(matches)>limit,'inventory_complete':complete}


def query_packages(case_dir,query,identity,candidate,timeout=5,index_path=None):
    if timeout is None or timeout<=0:return {'status':'unavailable','reason':'query_limit_not_configured'}
    if not isinstance(query,str) or not re.fullmatch(r'[A-Za-z0-9_.+:/-]{1,160}',query):
        return {'status':'unknown','reason':'specific_package_or_filename_required'}
    started=time.monotonic();index=[];complete=True;failure=None
    try:files=locked_packages(case_dir,identity)
    except (OSError,ValueError,KeyError):return {'status':'unknown','reason':'matching_frozen_dependency_inventory_unavailable','candidate_hash':candidate}
    # Cache is host-private, keyed by a pinned case environment, never by model data.
    if index_path and pathlib.Path(index_path).is_file():
        cached=json.loads(pathlib.Path(index_path).read_text())
        if cached.get('identity')==identity:
            return query_index(cached['packages'],query,identity,identity,candidate,complete=cached['complete'])
    for path,locked in sorted(files,key=lambda x:x[0].name):
        remaining=timeout-(time.monotonic()-started)
        if remaining<=0:complete=False;failure='query_timeout';break
        try:
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            if digest!=locked['sha256']:raise ValueError('frozen_package_hash_mismatch')
            output=subprocess.run(['dpkg-deb','--contents',str(path)],capture_output=True,text=True,timeout=remaining,check=True).stdout
            names=[line.split(None,5)[-1].split(' -> ')[0].removeprefix('./') for line in output.splitlines() if len(line.split(None,5))==6]
            index.append({'package':locked['package'],'version':locked['version'],'path':str(path),
                          'sha256':digest,'files':names})
        except subprocess.TimeoutExpired:complete=False;failure='query_timeout';break
        except (OSError,ValueError,subprocess.SubprocessError):complete=False;failure='package_query_failed';break
    result=query_index(index,query,identity,identity,candidate,complete=complete)
    if failure:result['query_failure']=failure
    # Do not freeze a partial cache as if it were a complete package index.
    if index_path and complete:
        p=pathlib.Path(index_path);p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps({'identity':identity,'packages':index,'complete':True}))
    return result


def review_patch(original,candidate,contracts=(),parser=None):
    original,candidate=map(pathlib.Path,(original,candidate));a,b=inventory(original),inventory(candidate)
    changed=sorted(n for n in set(a)|set(b) if a.get(n)!=b.get(n))
    before={};after={};findings=[];pending=[];changes={};symbol_results=[]
    for name in changed:
        texts=[]
        for root in (original,candidate):
            p=root/name
            if p.is_symlink() or not p.is_file() or p.stat().st_size>512000:texts.append('');continue
            try:texts.append(p.read_text(encoding='utf-8'))
            except UnicodeError:texts.append('')
        before[name],after[name]=texts
        changes[name]={'added':'\n'.join(s[1:] for s in difflib.ndiff(texts[0].splitlines(),texts[1].splitlines()) if s.startswith('+ '))}
        if '.symbols' in pathlib.Path(name).name:
            for i,line in enumerate(texts[1].splitlines(),1):
                if re.match(r'^\+#(?:MISSING|NEW)',line):
                    findings.append({'file':name,'line':i,'reason':'symbols_false_object_header','text':line[:200]})
            if parser and not findings:
                result=parser(original/name,candidate/name);symbol_results.append({'file':name,**result})
                if result['status']=='rejected':findings.extend(result.get('findings',[]))
                elif result['status']!='pass':pending.append({'file':name,'reason':'matching_symbol_parser_unavailable'})
            elif not findings:pending.append({'file':name,'reason':'matching_symbol_parser_unavailable'})
    tests=review_tests(before,after,contracts)
    findings+=tests['findings'];pending+=tests['pending']
    return {'status':'rejected' if findings else 'pending' if pending else 'pass',
            'findings':findings,'pending':pending,'changed_paths':changed,'changes':changes,
            'symbols':symbol_results,'test_review':tests}


def existing_diagnostics(log,candidate,evidence_candidate=None):
    if evidence_candidate is not None and evidence_candidate!=candidate:
        return {'status':'unknown','reason':'candidate_material_unavailable','requested_candidate_hash':candidate,
                'evidence_candidate_hash':evidence_candidate,'candidate_hash':candidate}
    path=pathlib.Path(log)
    if not path.is_file():return {'status':'unknown','reason':'candidate_log_missing','candidate_hash':candidate}
    # Bound reads; report missing full-log coverage honestly.
    with path.open('rb') as stream:raw=stream.read(8*1024*1024)
    lines=raw.decode(errors='replace').splitlines()
    excerpts=[{'line':i+1,'text':s[:700]} for i,s in enumerate(lines)
              if re.search(r'Segmentation fault|signal \d|backtrace|^.*#\d+\s+0x|core dumped|FAIL:|Fatal Error:|cannot find',s)]
    return {'status':'observed' if excerpts else 'unknown','candidate_hash':candidate,'source':str(path),
            'sha256':hashlib.sha256(raw).hexdigest(),'truncated':path.stat().st_size>len(raw),
            'requested_candidate_hash':candidate,'evidence_candidate_hash':evidence_candidate or candidate,
            'crash_stack_status':'log_text_only_binary_unverified' if any(re.search(r'#\d+\s+0x',x['text']) for x in excerpts) else 'not_available',
            'excerpts':excerpts[:80],'real_diagnostic_runs':0}


def frozen_symbol_parser(case_dir,scratch,timeout=10):
    """Load the exact public frozen libdpkg-perl package; no target execution."""
    try:packages=[(p,item) for p,item in locked_packages(case_dir) if item['package']=='libdpkg-perl']
    except (OSError,ValueError,KeyError):return None
    if len(packages)!=1:return None
    package,item=packages[0];sha=hashlib.sha256(package.read_bytes()).hexdigest()
    if sha!=item['sha256']:raise ValueError('frozen_parser_package_changed')
    root=pathlib.Path(scratch)/sha
    module=root/'usr/share/perl5/Dpkg/Shlibs/SymbolFile.pm'
    if not module.is_file():
        root.mkdir(parents=True,exist_ok=True)
        subprocess.run(['dpkg-deb','--extract',str(package),str(root)],capture_output=True,check=True,timeout=timeout)
    script=pathlib.Path(__file__).with_name('symbols_probe.pl')
    def parse(old,new):
        env={**os.environ,'PERL5LIB':str(root/'usr/share/perl5')}
        try:
            p=subprocess.run(['perl',str(script),str(old),str(new)],env=env,capture_output=True,text=True,timeout=timeout,check=True)
            objects=json.loads(p.stdout);introduced=set(objects[1])-set(objects[0])
            invalid=[n for n in introduced if n.startswith(('+','#','-'))]
            ownership=symbol_ownership_review(objects[0],objects[1])
            return {**ownership,'status':'rejected' if invalid else ownership['status'],'findings':[{'reason':'invalid_symbol_object','object':n} for n in invalid]+ownership['findings'],
                    'parsed_objects':objects,'parser_package_sha256':sha,
                    'parser_module_sha256':hashlib.sha256(module.read_bytes()).hexdigest()}
        except (OSError,subprocess.SubprocessError,ValueError):return {'status':'pending','reason':'symbol_parser_failed'}
    return parse


def symbol_ownership_review(before,after,actual=None):
    def owners(objects):
        result={}
        for name,symbols in objects.items():
            for symbol in symbols:result.setdefault(symbol,[]).append(name)
        return {symbol:sorted(names) for symbol,names in result.items()}
    old,new=owners(before),owners(after)
    changes=[{'symbol':s,'before':old.get(s,[]),'after':new.get(s,[])} for s in sorted(set(old)|set(new)) if old.get(s)!=new.get(s)]
    findings=[]
    if actual is not None:
        for symbol,names in new.items():
            if symbol in actual and sorted(actual[symbol])!=names:
                findings.append({'reason':'symbol_owner_mismatch','symbol':symbol,'declared':names,'actual':actual[symbol]})
    confirmed=actual is not None and all(s in actual for s in new)
    return {'status':'rejected' if findings else 'pass' if confirmed else 'pending','syntax_status':'pass',
            'ownership_status':'verified' if confirmed else 'unknown','ownership_changes':changes,'findings':findings,
            'reason':None if confirmed else 'candidate_binary_symbol_ownership_not_verified'}
