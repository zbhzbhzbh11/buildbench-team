import pathlib,json,hashlib,re,datetime,sys
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text())
def read(p):return json.loads(pathlib.Path(p).read_text())
def ident(p):p=pathlib.Path(p);return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size)
notes={
 'cysignals':('两边执行bare/pari的check-doctest（各4个文件）和check-example，包构建与6项交付通过；不把FROZEN回显误当执行的dh_auto_test。','matching_adhoc_doctest_example_commands'),
 'lua-struct':('两边运行Lua5.1/5.2/5.3/5.4动态和静态teststruct.lua检查；包构建及3项交付通过。','matching_lua_multi_version_dynamic_static_tests'),
 'pyml':('两边执行dune runtest -p pyml（含numpy_tests），使用锁定OCaml/Python3.10；完整包构建及交付通过。','matching_dune_runtest_observed'),
 'r-cran-digest':('两边R4.3.1完成临时/最终位置加载和安装路径检查，包构建及交付通过；dh_auto_test无套件输出，均有tinytest Suggests不可得警告，未见tinytest执行。','matching_R_install_load_checks_no_tinytest_suite'),
 'kdsoap':('两边Qt6/KF6包构建及交付通过；dh_auto_test后无测试执行输出。原规则的EXAMPLES=OFF保持原样，不把包通过写成运行测试通过；精确manifest仍缺。','matching_package_build_no_runtime_test_observed'),
 'lib2geom':('两边24项CTest均23通过/1失败；ellipse-test.cpp:231的EllipseTest.EllipseIntersection失败，实际测试首错一致。JPEG准备冲突解除，但缺官网正例。','matching_ellipse_intersection_test_failure'),
 'xsimd':('本地完整编译失败，首个报错在xsimd_neon.hpp:9（detail未声明）；官网262144字节截断日志首错未知。共享common_memory.hpp:308直接加载断言和NEON诊断，本地另见i8mm实例，不能以同为失败认定首错或CPU条件相同；未到运行测试，缺官网正例和精确manifest。','negative_state_agrees_official_first_error_unavailable'),
 'libgnomecanvasmm':('两边CDBS包构建及交付通过；可用日志未观察到测试执行。两边文档生成缺dot警告非致命，不能按error字样误拒绝。','no_runtime_test_execution_observed_in_available_logs'),
 'python-pysam':('包构建及交付一致通过；两边无测试执行证据。原树空override_dh_auto_test已保留，不将其算作功能测试通过。','inherited_empty_test_override'),
 'node-re2':('两边81个测试函数/567项通过。','matching_test_counts'),
 'rust-blake3':('两边dh_auto_test实际调用cargo build --target aarch64-unknown-linux-gnu，非cargo test；包构建一致，不称运行测试通过。','build_only_inside_test_step'),
 'libbpp-core':('两边19项CTest通过，构建及交付一致；候选新增dh_makeshlibs -c0，额外质量审查拒绝。','matching_tests_quality_rejected'),
 'libbpp-popgen':('两边dh_auto_test无测试执行输出，后续dpkg-gensymbols缺失导出符号失败；无官网正例，不能推及修复后的接受能力。','no_runtime_test_execution_observed'),
 'libbpp-seq':('两边7项CTest通过，后续dpkg-gensymbols缺失导出符号失败；无官网正例。','matching_tests_then_symbols_failure'),
 'libbpp-raa':('两边dh_auto_test无测试执行输出，包构建及交付一致；symbols变更需ABI审查。当前安装集观察器137/空stdout，原因未知，不能宣称已采集安装集。','no_runtime_test_execution_observed'),
 'python-reportlab-b6':('两边原规则输出not yet running the tests，未执行包测试；构建和交付一致不等于功能测试通过。','inherited_explicit_no_tests'),
 'python-reportlab-247':('两边使用手写debian/rules构建/打包，未观察到测试执行；不同于Mantic例的not yet running the tests回显。构建和交付一致通过，功能测试未放行。','manual_rules_no_runtime_test_observed'),
 'python-jellyfish':('两边Python3.12/3.11分别329项通过。','matching_multi_python_test_counts'),
 'libunwind':('包构建及交付均通过；39项中本地PASS31/SKIP5/XFAIL2/FAIL1，官网PASS33/SKIP2/XFAIL2/FAIL2。原树与候选继承make check忽略退出；测试不等价，额外功能质量仍未知。','package_pass_test_counts_differ'),
}
negative={'libbpp-popgen':'dpkg-gensymbols: error: some symbols or patterns disappeared','libbpp-seq':'dpkg-gensymbols: error: some symbols or patterns disappeared'}
report={}
for item in read(R/'selection-freeze-v1.json'):
 files=sorted((N/'runs').glob(item['id']+'-*/receipt.json'))
 if not files:continue
 p=files[-1];rec=read(p)
 if rec['status'] not in ['succeeded','build_failed']:continue
 local=p.parent/'obs-results/build.log';text=local.read_text(errors='replace');key=next((key for key in notes if item['id'].startswith(key)),None)
 if key:
  note,test_scope=notes[key]
 else:note='待人工核对完整日志及官网测试范围。';test_scope='pending'
 row={'status':'reviewed' if key else 'pending review','local_log':ident(local),'test_scope_classification':test_scope,'test_and_quality_note':note,'same_first_effective_error':None,'official_sources':[ident(l['path']) for o in item['official_observations'] for l in o['logs']]}
 if key in negative:
  sig=negative[key];assert sig in text;root=[];missing=sorted(set(re.findall(r'#MISSING: [^#]*#\s+([^\n]+)',text)));assert missing
  for o in item['official_observations']:
   candidates=[pathlib.Path(l['path']) for l in o['logs'] if sig in pathlib.Path(l['path']).read_text(errors='replace')];assert candidates
   log=candidates[0];body=log.read_text(errors='replace');official_missing=sorted(set(re.findall(r'#MISSING: [^#]*#\s+([^\n]+)',body)));assert official_missing==missing,(item['id'],missing,official_missing);ls=body.splitlines();n=next(n for n,s in enumerate(ls) if sig in s);root.append({'run_id':o['run_id'],'log':ident(log),'line':n+1,'first_effective_error':ls[n],'missing_export_set_matches':True})
  ls=text.splitlines();n=next(n for n,s in enumerate(ls) if sig in s);row.update(same_first_effective_error=True,error_stage='binary packaging / dh_makeshlibs / dpkg-gensymbols',local_first_error={'line':n+1,'text':ls[n]},missing_export_set=missing,official_first_errors=root)
 elif key=='lib2geom':
  anchors=['ellipse-test.cpp:231: Failure','[  FAILED  ] EllipseTest.EllipseIntersection','96% tests passed, 1 tests failed out of 24'];assert all(a in text for a in anchors)
  evidence=[]
  for o in item['official_observations']:
   matches=[pathlib.Path(l['path']) for l in o['logs'] if all(a in pathlib.Path(l['path']).read_text(errors='replace') for a in anchors)];assert matches;evidence.append({'run_id':o['run_id'],'log':ident(matches[0]),'matching_test_and_assertion':anchors})
  row.update(same_first_effective_error=True,error_stage='package CTest: ellipse-test / EllipseTest.EllipseIntersection',matching_anchors=anchors,official_first_errors=evidence)
 elif key=='xsimd':
  errors=[{'line':n+1,'text':s} for n,s in enumerate(text.splitlines()) if ': error:' in s];assert errors and 'xsimd_neon.hpp:9:' in errors[0]['text'];shared='common_memory.hpp:308:59: error: static assertion failed: there should be a direct load for this type combination';assert shared in text;evidence=[]
  for o in item['official_observations']:
   files=[pathlib.Path(l['path']) for l in o['logs'] if shared in pathlib.Path(l['path']).read_text(errors='replace')];assert files;p=files[0];assert p.stat().st_size==262144;evidence.append({'run_id':o['run_id'],'log':ident(p),'first_effective_error':'unknown; archived fragment clipped','shared_diagnostic':shared})
  row.update(same_first_effective_error=None,error_stage='compile; official first error unavailable',local_first_error=errors[0],shared_later_diagnostic=shared,official_first_errors=evidence,not_equivalent_from_failed_state=True)
 elif rec['status']=='succeeded':row['same_first_effective_error']='not applicable; package pass, test scope recorded separately'
 report[item['id']]=row
version=sys.argv[1];dest=R/('adjudications-'+version+'.json')
with dest.open('x') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
print('Reviewed',sum(x['status']=='reviewed' for x in report.values()),'of',len(report),'source verdicts; pending',sum(x['status']!='reviewed' for x in report.values()))
