import json,pathlib,tempfile,threading,time,unittest
from src import feedback
from src.runtime import RoundTimeBudget


class ProxyV2(unittest.TestCase):
    def test_R4_missing_response_times_out_and_stale_response_is_rejected(self):
        cls=getattr(feedback,'FeedbackProxyV2',None);self.assertTrue(callable(cls),'v2 proxy missing')
        for stale in (False,True):
            with tempfile.TemporaryDirectory() as folder:
                root=pathlib.Path(folder);budget=RoundTimeBudget(.3);proxy=cls(root,'toy',budget,{'build_timeout':0})
                thread=None
                if stale:
                    def serve():
                        end=time.monotonic()+1
                        while time.monotonic()<end:
                            paths=list((root/'requests').glob('*.json'))
                            if paths:break
                            time.sleep(.005)
                        data=json.loads(paths[0].read_text());data['candidate_hash']='wrong'
                        feedback.save_message(root/'responses'/paths[0].name,{**data,'result':{'status':'unknown'}})
                    thread=threading.Thread(target=serve);thread.start()
                with self.assertRaises(ValueError if stale else RuntimeError):proxy.request('hash',1,'dependencies',{'query':'x'})
                if thread:thread.join(2)
                self.assertEqual(len(list((root/'abandoned').glob('*.json'))),1)

    def test_R4_unique_request_and_bound_response(self):
        cls=getattr(feedback,'FeedbackProxyV2',None);self.assertTrue(callable(cls),'v2 proxy missing')
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);budget=RoundTimeBudget(1200);proxy=cls(root,'toy',budget,{'build_timeout':10})
            observed=[]
            def serve():
                for _ in range(2):
                    end=time.monotonic()+2
                    while time.monotonic()<end:
                        paths=[p for p in (root/'requests').glob('*.json') if p.name not in observed]
                        if paths:break
                        time.sleep(.01)
                    request=paths[0];data=json.loads(request.read_text());observed.append(request.name)
                    feedback.save_message(root/'responses'/request.name,{**data,'result':{'status':'unknown','source':'fixture'}})
            thread=threading.Thread(target=serve);thread.start()
            try:
                self.assertEqual(proxy.request('hash',1,'dependencies',{'query':'x'})['status'],'unknown')
                self.assertEqual(proxy.request('hash',1,'dependencies',{'query':'x'})['status'],'unknown')
                self.assertNotEqual(observed[0],observed[1])
            finally:thread.join(3)


if __name__=='__main__':unittest.main()
