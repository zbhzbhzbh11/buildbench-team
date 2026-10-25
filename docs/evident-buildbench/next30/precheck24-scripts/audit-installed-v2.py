import pathlib,json,hashlib,re,sys,datetime
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text())
def read(p):return json.loads(pathlib.Path(p).read_text())
def ident(p):p=pathlib.Path(p);return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size)
rows=[]
for item in read(R/'selection-freeze-v1.json'):
 deps=read(item['verified_dependencies']['path']);allowed={(d['package'],d['version'],d['arch']) for d in deps}
 for p in sorted((N/'runs').glob(item['id']+'-*/installed-observation.json')):
  raw=read(p);row={'candidate':item['id'],'attempt':p.parent.name,'raw_observation':ident(p),'raw_exit_code':raw.get('exit_code'),'observation_usable':False,'installed_set_within_locked_pool':None,'roots':[],'note':'Only a successful populated observation proves its installed-set subset. Old receipt installed_observation_available can mean attempted, so derive usability here; no raw receipt is changed. No independent hash of all installed payload files is claimed.'}
  try:
   if raw.get('exit_code')!=0:raise ValueError('observer_exit_nonzero; cause unknown, never infer OOM from137 alone')
   inner=json.loads(raw.get('stdout',''));roots=inner.get('roots') if isinstance(inner,dict) else None
   if not isinstance(roots,list) or not roots:raise ValueError('missing_observer_roots')
   for root in roots:
    text=root.get('stdout','').replace('\\t','\t')
    if '=== INSTALLED ===' not in text or '=== TOOLS ===' not in text:raise ValueError('missing_installed_section')
    section=text.split('=== INSTALLED ===',1)[1].split('=== TOOLS ===',1)[0];actual=[];noninstalled=[]
    for line in section.splitlines():
     parts=line.strip().split('\t')
     if len(parts)==4:
      d={'package':parts[0].split(':')[0],'version':parts[1],'arch':parts[2],'status':parts[3]};(actual if d['status']=='installed' else noninstalled).append(d)
    if not actual:raise ValueError('no_installed_records')
    outside=[d for d in actual if (d['package'],d['version'],d['arch']) not in allowed];row['roots'].append({'root':root.get('path'),'observer_shell_exit_code':root.get('exit_code'),'installed_count':len(actual),'noninstalled_records':noninstalled,'installed_records_outside_declared_closure':outside,'critical_installed':[d for d in actual if re.search(r'(^gcc|^g\+\+|^golang|^ocaml|^dpkg$|^dpkg-dev$|libdpkg-perl|^python3(?:\.\d+)?$|^nodejs$|^cargo$|^rustc$)',d['package'])],'shell_exit_limit':'Last optional CPU/cgroup probe can exit nonzero; actual populated installed section is recorded independently.'})
   row['observation_usable']=True;row['installed_set_within_locked_pool']=not any(root['installed_records_outside_declared_closure'] for root in row['roots'])
  except (ValueError,KeyError,TypeError) as exc:
   row['unavailable_reason']=str(exc);row['roots']=[]
  rows.append(row)
report={'generated_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'script':ident(__file__),'rows':rows,'usable_observations':sum(r['observation_usable'] for r in rows),'unavailable_observations':sum(not r['observation_usable'] for r in rows),'outside_pool_observations':[r['attempt'] for r in rows if r['installed_set_within_locked_pool'] is False],'case_build_verdicts_not_modified':True}
dest=R/('installed-closure-check-'+sys.argv[1]+'.json')
with dest.open('x') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
print('installed observations',len(rows),'usable',report['usable_observations'],'unknown',report['unavailable_observations'],'outside',report['outside_pool_observations'])
