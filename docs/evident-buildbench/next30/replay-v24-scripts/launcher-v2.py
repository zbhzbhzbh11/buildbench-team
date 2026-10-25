import pathlib,json,importlib.util,sys,concurrent.futures
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v24-run.txt').read_text());revision=sys.argv[1];src=R/('runner-'+revision+'.py');spec=importlib.util.spec_from_file_location('frozen_replay',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
items=[s for s in json.loads((R/'selection-freeze-v1.json').read_text()) if any(t in s['id'] for t in sys.argv[2:])];assert items
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 jobs=[pool.submit(mod.run,item,revision) for item in items]
 for job in jobs:job.result()
