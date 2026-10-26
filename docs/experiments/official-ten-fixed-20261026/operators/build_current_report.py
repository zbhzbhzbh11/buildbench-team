"""Publish a fixed-universe inventory from verified history and real blockers.

Success sets come only from the existing dual-score reducer output. This is a
current inventory with version groups, not a new uniform ten-case experiment.
"""
from pathlib import Path
import csv,datetime,hashlib,json,sys
from decimal import Decimal
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1]
VERSION=sys.argv[1] if len(sys.argv)>1 else 'v1'
assert VERSION in ('v1','v2','v3')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def ref(p):
    p=Path(p);data=p.read_bytes();return dict(path=str(p),bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
def verify(r):
    assert ref(r['path'])['sha256']==r['sha256'];return read(r['path'])
def once(p,v):
    raw=(json.dumps(v,ensure_ascii=False,indent=2)+'\n').encode()
    if p.exists():assert p.read_bytes()==raw;return
    with p.open('xb') as stream:stream.write(raw)
materials=read(OUT/'adopted-materials.json');manifest=read(OUT/'fixed-case-manifest.json')
history=read(OUT/'history-audit.json');diagnostics=read(OUT/'retained-history-diagnostics.json')
resource_path=sorted(OUT.glob('resource-snapshot-*.json'))[-1];resources=read(resource_path)
assert resources['new_model_requests']==0 and Decimal(resources['new_spent_cny'])==0
assert resources['vm_connectivity']['connected'] is False
assert resources['shared_VM_claim']['identity']['attempt_id']=='e9ca6ab087613b083724be25f81fdbf4'
assert manifest['N']==10 and len(materials['cases'])==10
ids=[r['case']['case_id'] for r in manifest['cases']];assert len(set(ids))==10
groups=[];score_rows={};L=set();S=set()
for label in ('core','pybigwig'):
    root=OUT/('scoring-'+label+'-history-v1');path=next((root/'report').glob('*/*/summary.json'));score=read(path)
    assert score['counts']['N']==1 and score['simulation'] is False and len(score['cases'])==1
    assert score['frozen_identity']['agent_git_sha']=='42b3326893e0652e641293b78d571880548af097'
    assert score['frozen_identity']['agent_zip_sha256']=='bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769'
    for row in score['cases']:
        cid=row['case_id'];assert cid in ids and cid not in score_rows;score_rows[cid]=row
        if row['local_category']=='L':L.add(cid)
        if row['official_status']=='succeeded':S.add(cid)
    groups.append(dict(kind='historical_reuse',experiment_id=score['experiment_id'],identity=score['frozen_identity'],
        counts=score['counts'],summary=ref(path),snapshot=score['snapshot_id'],statistics_cutoff=score['statistics_cutoff']))
sample={r['sample']:r for r in diagnostics['samples']}
assert sample['HTML-new-route']['diagnosis']['category']=='passed'
assert sample['Libunwind-proved-internal-QEMU-unit']['diagnosis']['category']=='environment_blocked'
assert sample['Pybigwig-non-PIC']['diagnosis']['trusted_feedback'] is True
# Verify the adopted historical route references, not a working producer file.
retained_refs=[]
for name in ('HTML','Libunwind'):
    route=history[name]['route']
    for item in [*route['evidence'],route['scope_source']]:verify(item) if Path(item['path']).suffix=='.json' else None;assert ref(item['path'])['sha256']==item['sha256'];retained_refs.append(item)
html_analysis=verify(next(r for r in history['HTML']['route']['evidence'] if Path(r['path']).name=='html-original-qemu11-independent-analysis.json'))
html_audit=verify(next(r for r in history['HTML']['route']['evidence'] if Path(r['path']).name=='html-original-qemu11-artifact-audit.json'))
assert html_audit['all_declared_artifact_integrity_matches'] is True and not html_audit['errors'] and not html_audit['missing_expected_artifacts']
html_original=html_analysis['official_execution']['controller_receipt'];assert html_original['source_modified'] is False and html_original['input_kind']=='original_public_source'
assert html_analysis['source_artifact_comparison']['member_order_names_types_contents_links_times_ownership_equal'] is True
html_material=next(r for r in materials['cases'] if r['package']['name']=='html-xml-utils')
assert {Path(r['path']).name:(r['bytes'],r['sha256']) for r in html_original['input_files']}=={Path(r['path']).name:(r['bytes'],r['sha256']) for r in html_material['source']['case_input_files']}
core_rows=verify(history['Core']['book'])['cases'][ids[0]]
pilot_rows=verify(history['Pybigwig']['book'])['cases']
provider=verify(history['Pybigwig']['config'])['provider']
records=[];historical_models=[]
for material in materials['cases']:
    cid=material['case_id'];name=material['package']['name'];build=material['configuration']['build']
    row=dict(case_id=cid,package=name,version=material['package']['version'],target_architecture=material['target_architecture'],
        material_variant=material['selected_material_variant'],material_release=material['material_release'],
        build_contract=dict(timeout_seconds=build['timeout_seconds'],jobs=build['jobs'],manifest=material['configuration']['manifest'],
            buildconfig=material['configuration']['buildconfig'],dependency_lock=material['configuration']['dependency_lock'],
            dependency_count=len(material['configuration']['dependency_files']),image=material['image']['oci_index_digest'],
            expected_artifacts=read(material['configuration']['manifest']['path'])['expected_artifacts']),
        historical_reuse=False,Agent_executed=False,Agent_git='42b3326893e0652e641293b78d571880548af097',
        Agent_ZIP_sha256='bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769',
        provider=provider,returned_model=None,backend_revision='unknown',actual_rounds=0,new_rounds=0,new_cost_cny='0',
        historical_cost_cny='0',Agent_seconds=[],build_seconds=[],candidate=None,official='not_submitted',
        local_repair_success=cid in L,official_repair_success=cid in S,
        source=material['source'],environment_notes=[],evidence=[])
    if name=='libbpp-core':
        summary=history['Core']['summary'];selected=history['Core']['selected_row'];episodes=core_rows
        row.update(historical_reuse=True,Agent_executed=True,actual_rounds=len(episodes),
            primary_status='repair_pass_historical',actual_dates='本地 2026-10-25；官网任务 2026-10-25—26（北京时间）',
            repair='更新 debian/libbpp-core4.symbols.amd64；有限源码审查未发现明确违规；额外历史 ABI 未知，未增加验收门槛。',
            candidate=dict(round=2,tree_sha256=summary['source_tree_sha256'],dsc_sha256=summary['selected_DSC_sha256']),
            local='R2 独立完整构建通过，CTest 19/19，8 个正式产物齐全；R1 未修改，只复用原包失败反馈。',
            official=dict(status='success',normalized_validator_status='succeeded',task_id=summary['official_task_id'],receipt=history['Core']['official_receipt'],full_log_obtained=False),
            next='已结束；复用精确候选，不重建、不重复上传。',build_seconds=[summary['independent_final_acceptance_seconds']],
            evidence=[history['Core']['report'],history['Core']['book'],history['Core']['official_receipt'],summary['finite_legality_review']])
        config=read(Path(history['Core']['book']['path']).parent/'run-config.json');row['Runner_git']=config['code_commit']
    elif name=='pybigwig':
        episodes=pilot_rows[cid];selection=read(OUT/'pybigwig-final/final-selection.json')['candidates'][cid]
        row.update(historical_reuse=True,Agent_executed=True,actual_rounds=len(episodes),primary_status='ended_no_fix_historical',actual_dates='2026-10-25（北京时间）',
            repair='R1 在 debian/rules 加入 -Wl,-z,notext；R2 撤销修改，恢复原树并停止。',
            candidate=dict(round=selection['round'],tree_sha256=selection['candidate_hash'],dsc_sha256=selection['dsc_sha256']),
            local='R1 完整构建仍因 libBigWig.a 非 PIC 的 R_X86_64_PC32 重定位失败；R2 未修改，不重复构建。',
            failure_category='Agent_no_fix_after_source_build_failure',official='pending_browser_safety_block',
            next='不补 R3。R1 为最后合法净修改失败对照，ZIP/上传意向已冻结，待官网控制恢复后核对槽位再提交。',
            build_seconds=[episodes[0]['validation']['independent_final_acceptance_seconds']],
            evidence=[history['Pybigwig']['book'],ref(OUT/'pybigwig-final/final-selection.json'),ref(OUT/'pybigwig-final/final-upload-intent.json'),ref(OUT/'retained-history-diagnostics.json')],
            statistical_selection_note='旧计分器 fallback 将未修改 R2 列为 selected_round；保留原统计输出。提交选择严格使用 Runner 的 R1 净修改选择，未用原包替补。')
        row['Runner_git']=verify(history['Pybigwig']['config'])['code_commit']
    elif name=='ectrans':
        episodes=pilot_rows[cid];restored=history['Ectrans']['restored_result_data']
        row.update(historical_reuse=True,Agent_executed=True,actual_rounds=1,primary_status='continuation_blocked',actual_dates='2026-10-25（北京时间）',
            repair='R1 修改 CMake 配置及 Fortran 模块打包规则。保留原 Windows 链接交付失败，以及后续 POSIX 恢复记录。',
            candidate=dict(round=1,tree_sha256=restored['source_admission']['candidate_hash'],dsc_sha256=restored['source_admission']['dsc_sha256'],selection='continuation_input_not_final_pass'),
            local='恢复候选 --check=0、完整构建=1；339/339 依赖通过。CMake 导入 fiat 的 Fortran 目录不存在；仅生成 3 个源码产物，无必需 arm64 二进制。原始 receipt 为 source_failure，通用诊断仍为 undetermined。',
            failure_category='R1_build_failure_with_R2_external_resource_block',next='R1 已消费，不重跑。恢复固定 VM 和共享槽位后，用已绑定候选及原始完整失败日志进入 R2；不注入人工 fiat 分析。',
            build_seconds=[restored['acceptance_seconds']],Runner_git=verify(history['Ectrans']['original_config'])['code_commit'],
            recovery_Runner_git=restored['runner_git'],evidence=[history['Ectrans']['original_book'],history['Ectrans']['restored_result'],ref(OUT/'ectrans-history/resume-manifest-v3.json')])
    elif name=='html-xml-utils':
        episodes=[]
        row.update(historical_reuse=True,primary_status='unmodified_pass_historical',actual_dates='2026-10-24（北京时间）',repair='无 Agent、无源码修改。',
            local='精确原包经未修改官方 run.sh、临时 QEMU11 路线完整通过；7 个产物已核验。不是修复成功。',
            build_seconds=[html_analysis['official_execution']['full_receipt']['duration_seconds']],next='保留未修改通过；不强迫制造补丁，不上传原包凑数。',
            environment_notes=[history['HTML']['route']['route']],evidence=history['HTML']['route']['evidence'])
    elif name=='libunwind':
        episodes=[]
        row.update(historical_reuse=True,primary_status='environment_blocked',actual_dates='2026-10-23—24 的历史环境证据',repair='未启动固定 Agent，不修改源码迎合仿真。',
            local='默认路线原包 3600 秒初始化超时；保留孤立 QEMU internal SIGSEGV 证据。CPU/安全/仿真反馈条件尚不能作为可信修复输入；其他普通目标崩溃不一概归因为 QEMU。',
            failure_category='environment_feedback_untrusted',next='保留环境阻塞；不绕过平台安全限制，不占用本批其他 Case 的修复轮次。',
            environment_notes=[history['Libunwind']['route']['route']],evidence=history['Libunwind']['route']['evidence'])
    else:
        episodes=[];notes=['本批首次 Agent 尚未启动；共享其他任务活动声明仍在，固定 VM SSH 两次超时。']
        if name in ('libbpp-qt','python-intbitset','libevtx'):
            notes.append('另有原生 x86 路线资格检查拒绝 Unexpected binfmt handler set；未改 binfmt 或绕过资格检查。')
        if name=='libmceliece':notes.append('尚需最小 Linux 源码准备证明；未扩建新 VM 或绕过共享锁。')
        row.update(primary_status='unrun_external_block',actual_dates=None,repair='无；未运行不能计成功。',local='未运行 Agent 或本批独立完整构建。',
            failure_category='external_VM_and_route_block',next='恢复固定 VM、由原任务对账释放槽位后首次 R1；只用原源码及对应真实官方失败日志。',environment_notes=notes,Runner_git='bff371b969e5b46eccc009a2738b1b58955c4716')
    if episodes:
        row['historical_cost_cny']=str(sum((Decimal(r['cost_cny']) for r in episodes),Decimal(0)))
        row['Agent_seconds']=[r['agent_seconds'] for r in episodes]
        models=set()
        for episode in episodes:
            journal=Path(episode['vm_request']['path']).parent/'broker-journal.json'
            journal_data=read(journal);round_models=set()
            for request in journal_data['requests'].values():
                model=request.get('response',{}).get('model')
                if model:models.add(model);round_models.add(model)
            binding=journal_data['binding']
            historical_models.append(dict(case_id=cid,round=episode['round'],journal=ref(journal),returned_models=sorted(round_models),
                Runner_git=binding.get('runner_git_sha'),provider=binding.get('provider'),pricing=binding.get('pricing')))
        row['returned_model']=sorted(models)
    records.append(row)
assert [r['case_id'] for r in records]==ids
count=lambda status:sum(r['primary_status']==status for r in records)
report=dict(schema='official-ten-fixed-current-report-v1',publication_state='final_current_snapshot',
    generated_at=resources['at'],experiment_complete=False,status='blocked_external_no_new_Agent_execution',
    interpretation='固定清单当前已核证成功占比；历史版本分组，不是十例统一新运行或最终修复率。',N=len(ids),
    counts=dict(local_L=len(L),official_S=len(S),L_case_ids=sorted(L),S_case_ids=sorted(S),
        ended_no_fix=count('ended_no_fix_historical'),unmodified_pass=count('unmodified_pass_historical'),
        environment_blocked=count('environment_blocked'),continuation_blocked=count('continuation_blocked'),unrun=count('unrun_external_block')),
    frozen_Agent=dict(git='42b3326893e0652e641293b78d571880548af097',zip_sha256='bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769',own_smoke_passed=True,new_smoke_required=False),
    execution_Runner_git='bff371b969e5b46eccc009a2738b1b58955c4716',score_tool_git='6b3fd7386c27fc20823c414a85942bf0f9113d24',
    source_snapshots=dict(fixed_manifest=ref(OUT/'fixed-case-manifest.json'),adopted_materials=ref(OUT/'adopted-materials.json'),latest_final_check=ref(OUT/'latest-material-final-check.json')),
    score_groups=groups,historical_models=historical_models,first_new_model_response='not_obtained_no_new_requests',
    budget=resources,official_browser_block='Computer Use stopped because the current browser URL on Windows could not be determined with enough confidence to enforce policy. No upload or task created.',
    official_pending=[r['case_id'] for r in records if r['official']=='pending_browser_safety_block'],
    free_checks=dict(total=404,passed=398,skipped=6,failed=0,log=ref(OUT/'prepaid-final-free-suite.log'),real_builds_this_batch=0,new_Agent_rounds=0,new_model_requests=0),
    cases=records,next_batch_basis=False,next_batch_reason='尚无本批新增 Case 的 Agent→独立完整构建→回执实测；固定 VM、官网控制和原生资格检查仍有阻塞。先接续本十例，不继续扩材料。')
once(OUT/('current-report.'+VERSION+'.json'),report)
lines=['**官方十例固定 Agent 评估：当前结果与阻塞**','',
    f'当前本地估计 **{len(L)}/10**，官网确认 **{len(S)}/10**。成功均来自明确标注的历史 Core 精确候选。本批新增 Agent 轮数、模型请求和完整构建均为 0；本任务未完成全部十例，不能称最终修复率。','',
    '固定清单没有 Digest、uhub 或其他扩展样本。两个已执行历史组各用原 Agent、模型别名和环境合同独立计分，再按精确 Case ID 对固定清单展示已确认占比；未包装为同一轮新实验。','',
    '| Case | 实际 Agent 轮数（新增） | 本地与官网 | 当前处置 |','|---|---:|---|---|']
for row in records:
    state={'repair_pass_historical':'历史修复通过；官网通过','ended_no_fix_historical':'历史未修好；官网待提交','continuation_blocked':'R1 失败；R2 外部阻塞','unmodified_pass_historical':'历史未修改通过，排除修复分子','environment_blocked':'环境反馈阻塞','unrun_external_block':'本批首次 Agent 未运行'}[row['primary_status']]
    lines.append(f"| {row['package']} | {row['actual_rounds']}（0） | {state} | {row['next']} |")
lines+=['','已结束未修好 1 例；未修改通过 1 例；Libunwind 环境阻塞 1 例；Ectrans 接续阻塞 1 例；5 例首次 Agent 未运行。后五例的阻塞不记为 Agent 失败。','',
    '固定 VM 172.18.165.211:22 的两次只读 SSH 检查均超时。共享声明 e9ca6ab087613b083724be25f81fdbf4 属于另一项 Rust 原包验收，终态未明。本任务没有清锁、取消他人任务、重启 VM、提权或改动 binfmt。Hyper-V 只读查询被本机权限拒绝。','',
    '官网 Computer Use 因无法可靠确定 Windows 当前浏览器 URL 而停止。没有新上传或新官网任务。Pybigwig 的合法 R1 候选 ZIP 与上传意向已保存；Core 不重复上传。没有确认最终参赛版本或启动隐藏评测。','',
    f"本批新增模型费用 {resources['new_spent_cny']} 元，10 元批次预算剩余 {resources['batch_remaining_cny']} 元。唯一共享 200 元账本：已结算 {resources['shared_spent_cny']} 元，未知预留 {resources['historical_held_cny']} 元（76 条全部保留），余量 {resources['shared_remaining_cny']} 元。实时服务商余额 {resources['account_balance_cny']} 元；账户余额与共享预算分别记录。较初始 68.80 元的账户变动未归属本批，未拿它释放或重置历史预留。",'',
    '免费受保护检查 404 项：398 通过，6 个条件跳过，0 失败。它们是免费检查/模拟，不是新 Case 的真实构建。Runner 接入代码已验证并普通 push，Agent 的 18 个生产文件和 ZIP 均未修改。','',
    '1. 固定身份与逐例详情：','']
for index,row in enumerate(records,1):
    lines += [f"**{index}. {row['package']} {row['version']} · {row['target_architecture']}**",'',
        f"Case ID：`{row['case_id']}`。材料：{row['material_release']} / {row['material_variant']}；jobs={row['build_contract']['jobs']}，完整构建上限 {row['build_contract']['timeout_seconds']} 秒。",'',
        f"历史复用：{'是' if row['historical_reuse'] else '否'}。实际 Agent 轮数 {row['actual_rounds']}，新增 0。历史日期：{row['actual_dates'] or '未运行'}。实际返回模型：{row['returned_model'] or '未取得本批真实响应'}；可验证后端修订未知。",'',
        row['repair'],row['local'],
        '候选：'+(json.dumps(row['candidate'],ensure_ascii=False) if row['candidate'] else '无合法可提交候选，不用原包补位。'),
        f"Agent 秒数：{row['Agent_seconds']}；独立构建/验收秒数：{row['build_seconds']}。历史已结算费用 {row['historical_cost_cny']} 元；本批新增 0 元。",'官网：'+json.dumps(row['official'],ensure_ascii=False),'下一步：'+row['next'],'']
    if row.get('statistical_selection_note'):lines += [row['statistical_selection_note'],'']
lines += ['Core 官网任务为 DV-20261025T151011Z-a69d322b。原始 observation 状态 success，页面“通过”，现有 parser 从精确 Task/Case 的存档 DOM 验得 Validator succeeded。完整官网日志仍缺失，保存的是可取得片段，不伪称完整。','',
    'Ectrans 只完成 R1 的可靠恢复与 R2 接续输入冻结；41 文件的真实反馈包免费封装通过。通用诊断对缺目录根因仍保留 undetermined，原始 source_failure 回执及完整原始日志均未改写。没有把人工 fiat 分析放进自动修复输入。','',
    '目前尚无继续扩大到下一批的依据。先恢复固定 VM 连通性，由原任务对账处理其活动声明，再接续 Rust 首轮与 Ectrans R2。原生三例还需通过既定安全资格检查；官网控制恢复后只送最终合法候选。无需扩大材料任务。','',
    '确切哈希、逐轮证据、计分组、预算快照和产物引用见同目录 current-report.'+VERSION+'.json。']
md=OUT/('当前报告.'+VERSION+'.md');raw=('\n'.join(lines)+'\n').encode()
if md.exists():assert md.read_bytes()==raw
else:md.write_bytes(raw)
csvpath=OUT/('case-ledger.'+VERSION+'.csv')
assert not csvpath.exists()
with csvpath.open('w',encoding='utf-8-sig',newline='') as stream:
    fields=['case_id','package','version','target_architecture','primary_status','historical_reuse','actual_rounds','new_rounds','local_repair_success','official_repair_success','historical_cost_cny','new_cost_cny','next']
    writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows({k:r[k] for k in fields} for r in records)
print(json.dumps(dict(report=ref(OUT/('current-report.'+VERSION+'.json')),markdown=ref(md),csv=ref(csvpath),counts=report['counts']),ensure_ascii=False))
