import pathlib,json,hashlib,re,sys
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text())
def read(p):return json.loads(p.read_text())
rows=[]
for item in read(R/'selection-freeze-v1.json'):
 deps=read(pathlib.Path(item['verified_dependencies']['path']));allowed={(d['package'],d['version'],d['arch']) for d in deps}
 for p in sorted((N/'runs').glob(item['id']+'-*/installed-observation.json')):
  raw=read(p);inner=json.loads(raw['stdout']);roots=[]
  for root in inner['roots']:
   text=root['stdout'].replace('\\t','\t');section=text.split('=== INSTALLED ===',1)[1].split('=== TOOLS ===',1)[0];actual=[]
   for line in section.splitlines():
    parts=line.strip().split('\t')
    if len(parts)==4:actual.append({'package':parts[0].split(':')[0],'version':parts[1],'arch':parts[2],'status':parts[3]})
   unmatched=[d for d in actual if (d['package'],d['version'],d['arch']) not in allowed]
   roots.append({'root':root['path'],'observer_exit_code':root['exit_code'],'installed_count':len(actual),'installed_records_outside_declared_closure':unmatched,'critical_installed':[d for d in actual if re.search(r'(^gcc|^g\+\+|^golang|^ocaml|jane-street|^dpkg$|^dpkg-dev$|libdpkg-perl|qtls|fftw|^python3$|^nodejs$)',d['package'])],'note':'This validates observed installed Package/Version/Architecture against the verified closure. It does not assert every payload is installed or independently hash all installed files. Observer exits can reflect unavailable cgroup paths, separately from build verdict.'})
  rows.append({'candidate':item['id'],'attempt':p.parent.name,'observation_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'roots':roots})
(R/('installed-closure-check-'+sys.argv[1]+'.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
for row in rows:
 print(row['attempt'],[(r['installed_count'],len(r['installed_records_outside_declared_closure'])) for r in row['roots']])
