"""Competition has no local Docker capability. The host may supply a backend."""
import json,os,pathlib,time


def save_message(path,value):
    path=pathlib.Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
    os.replace(temp,path)


class FeedbackProxy:
    """Only request validation of the current candidate; never run a builder."""
    round_managed=True
    def __init__(self,root,case_id):
        self.root=pathlib.Path(root);self.case_id=case_id;self.round=0;self.parent=os.getppid()

    def checked(self,path,candidate):
        if path.is_symlink():raise ValueError('feedback_symlink')
        data=json.loads(path.read_text(encoding='utf-8'))
        if data.get('case_id')!=self.case_id or data.get('candidate_hash')!=candidate:raise ValueError('stale_feedback')
        log=pathlib.Path(data.get('log_path',''))
        if log.is_symlink() or not log.is_file() or not log.resolve().is_relative_to(self.root.resolve()):raise ValueError('invalid_feedback_log')
        return data

    def initial_feedback(self,candidate):return self.checked(self.root/'initial.json',candidate)

    def __call__(self,candidate):
        if not 1<=self.round<=3:raise ValueError('invalid_feedback_round')
        request=self.root/'requests'/f'{self.round:03d}.json'
        if request.exists():raise ValueError('preserve_existing_feedback_request')
        save_message(request,{'case_id':self.case_id,'round':self.round,'candidate_hash':candidate})
        response=self.root/'responses'/f'{self.round:03d}.json'
        while not response.exists():
            if os.getppid()!=self.parent:raise RuntimeError('feedback_host_exited')
            time.sleep(.025)
        return self.checked(response,candidate)
def unavailable(candidate):
    return {'candidate_hash':candidate,'validator':'none','status':'unverified','exit_code':None,'log_path':None,'artifacts':[]}
