"""Bounded candidate preflight subprocess: no model, Docker or target build."""
import argparse,json,pathlib,sys,hashlib
from .source import clean_replay,export_worktree,save
from .evidence_tools import review_patch,frozen_symbol_parser
from .candidate_checks import check_candidate,entrypoint_risks,script_advice
from .isolated_templates import automake_check


def run(workspace,output,case_dir,acceptance_manifest=None):
    workspace,output=map(pathlib.Path,(workspace,output));output.mkdir(parents=True,exist_ok=False)
    log=output/'preflight.log';result={'status':'pass','log_path':str(log)}
    try:
        parser=None
        changed=any('.symbols' in p.name for p in (workspace/'work/repo/debian').glob('*'))
        if changed:
            try:parser=frozen_symbol_parser(case_dir,output/'parser-cache')
            except (OSError,ValueError):pass
        contracts=[]
        if acceptance_manifest:
            raw=pathlib.Path(acceptance_manifest).read_bytes();manifest=json.loads(raw)
            result['acceptance_manifest_sha256']=hashlib.sha256(raw).hexdigest();contracts=manifest.get('protected_tests',[])
        review=review_patch(workspace/'original-source',workspace/'work/repo',contracts,parser)
        result['patch_review']=review
        if review['status']=='rejected':result['status']='candidate_rejected'
        else:
            def mandatory():
                result['replay']=clean_replay(workspace,output/'replay')
                audit=export_worktree(workspace,output/'export')
                result['source_audit']=str(output/'export/source-audit.json')
                return audit
            checks=check_candidate(workspace/'work/repo',output/'checks',mandatory,[automake_check])
            result['candidate_checks']=checks['checks']
            if checks['status']!='ready':result.update(status=checks['status'],reason='candidate_checks_failed')
            result['entrypoint_risks']=entrypoint_risks(workspace/'original-source',workspace/'work/repo')
            flags=result.get('replay',{}).get('review_flags',[])
            if flags:
                review['pending'].append({'reason':'replay_flags_require_review','flags':flags})
                review['status']='pending'
    except ValueError as error:
        result.update(status='candidate_rejected',reason=str(error).split(':',1)[0])
    log.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    for name in ('source-build.log','roundtrip.log'):
        path=output/'export'/name
        if path.is_file():
            with log.open('a') as stream:stream.write('\n'+name+'\n'+path.read_text(errors='replace'))
    save(output/'preflight.json',result);return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--workspace',required=True);p.add_argument('--output',required=True);p.add_argument('--case-dir',required=True)
    p.add_argument('--acceptance-manifest')
    a=p.parse_args();r=run(a.workspace,a.output,a.case_dir,a.acceptance_manifest);return 0 if r['status']=='pass' else 1


if __name__=='__main__':sys.exit(main())
