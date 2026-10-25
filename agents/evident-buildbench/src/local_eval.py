"""本地development入口：原生Agent循环；宿主负责验证及硬时限。"""
import time
STARTED=time.monotonic()
import json,os,pathlib
from .runtime import RoundTimeBudget
from .feedback import FeedbackProxy,FeedbackProxyV2
from .main import run_worker


def main():
    root=pathlib.Path(os.environ['BB_WORKSPACE']).resolve(strict=True)
    channel=root/'output/feedback'
    if channel.is_symlink() or not channel.resolve().is_relative_to(root/'output'):raise ValueError('invalid_feedback_channel')
    config=json.loads((channel/'config.json').read_text())
    maximum=config['repair_rounds']
    if type(maximum) is not int or not 1<=maximum<=3:raise ValueError('invalid_repair_rounds')
    case=json.loads((root/'input/case.json').read_text())
    if config['case_id']!=case['case_id']:raise ValueError('feedback_case_mismatch')
    budget=RoundTimeBudget(config['agent_seconds'],started=STARTED,status_path=channel/'runtime.json')
    proxy=(FeedbackProxyV2(channel,case['case_id'],budget,config)
           if config.get('protocol')=='agent-feedback-v2' else FeedbackProxy(channel,case['case_id']))
    return run_worker(mode='development',feedback_backend=proxy,round_budget=budget,max_builds=maximum)


if __name__=='__main__':raise SystemExit(main())
