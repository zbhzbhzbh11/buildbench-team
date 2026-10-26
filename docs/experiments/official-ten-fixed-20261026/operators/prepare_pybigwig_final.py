"""Read historical rounds and freeze their final selection in this task only."""
from pathlib import Path
import hashlib,json,sys
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1]
sys.path.insert(0,str(BASE/'tmp/official-ten-fixed-eval'))
from tools.evident_eval import local_rounds as local,case_batch as batch
from tools.evident_eval.source import sha
old=BASE/'测试结果/pilot-live-20261025T073614Z'
audit=json.loads((OUT/'history-audit.json').read_text(encoding='utf-8-sig'))
view=OUT/'pybigwig-final';view.mkdir(exist_ok=True)
config=local.read(old/'run-config.json');book=local.read(old/'local-rounds.json')
assert config['package_sha256']=='bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769'
assert book['package_sha256']==config['package_sha256']
batch.once(view/'historical-inputs.json',dict(schema='official-ten-history-selection-input-v1',
    historical_reuse=True,new_Agent_runs=0,new_model_POSTs=0,
    config=batch.ref(old/'run-config.json'),book=batch.ref(old/'local-rounds.json'),
    audited_history=batch.ref(OUT/'history-audit.json')))
selection=local._final_selection(view,config,book)
assert len(selection['candidates'])==1
cid='launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce'
assert selection['candidates'][cid]['round']==1
assert selection['candidates'][cid]['candidate_hash']=='9f85996b686708e18a633d6c42c71818895de49a2c24a9e2f17cb7acc029d697'
intent=local._final_upload(view,config,book)
batch.once(view/'source-run-config.json',config)
batch.once(view/'source-local-rounds.json',book)
print(json.dumps(dict(selection=batch.ref(view/'final-selection.json'),upload_intent=intent),ensure_ascii=False))
