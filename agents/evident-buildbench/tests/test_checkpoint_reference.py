import hashlib,importlib.util,json,pathlib,tempfile,types,unittest
from src.investigation import Investigation
from src.investigation_tools import InvestigationTools
class OldReference(unittest.TestCase):
 def test_M11_actual_old_checkpoint(self):
  fixtures=pathlib.Path(__file__).parent/'fixtures/old-checkpoint'
  manifest=json.loads((fixtures/'manifest.json').read_text())
  for name,digest in manifest['files'].items():self.assertEqual(hashlib.sha256((fixtures/name).read_bytes()).hexdigest(),digest)
  self.assertEqual(pathlib.Path(__import__('src.investigation',fromlist=['x']).__file__).read_text(),(fixtures/'investigation.py').read_text())
  # Relative imports resolve to unchanged production dependencies; old method byte source is pinned.
  spec=importlib.util.spec_from_file_location('src.old_checkpoint_reference',fixtures/'investigation_tools.py')
  old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
  spec_state=importlib.util.spec_from_file_location('old_investigation_reference',fixtures/'investigation.py')
  old_state=importlib.util.module_from_spec(spec_state);spec_state.loader.exec_module(old_state)
  with tempfile.TemporaryDirectory() as tmp:
   states=[]
   for method,cls,n in ((old.InvestigationTools.investigation_checkpoint,old_state.Investigation,'old'),(InvestigationTools.investigation_checkpoint,Investigation,'new')):
    clock=[0]
    obj=types.SimpleNamespace(context=types.SimpleNamespace(mode='development'),state=types.SimpleNamespace(investigation=cls(pathlib.Path(tmp)/n,'case','baseline')),remaining_activity=lambda:900-clock[0],attempt=1)
    sequence=[]
    for i in range(12):
     clock[0]=800 if i>=9 else i*10
     obj.attempt=1 if i<5 else 2
     allowed=method(obj,'read_log',{'text':'same'})
     with obj.state.investigation.connect() as db:
      sequence.append(dict(allowed=allowed,corrections=obj.state.investigation.get(db,'corrections',{}),no_progress=obj.state.investigation.get(db,'no_progress',0),database={table:db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall() for table in ('kv','events','hypotheses','revisions')}))
    states.append(sequence)
   self.assertEqual(states[0],states[1]);self.assertEqual(states[1][-1]['corrections']['total'],2)
