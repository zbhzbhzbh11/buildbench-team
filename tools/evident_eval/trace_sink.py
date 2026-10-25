"""Filter tracer stdout before persistence; unknown environment values never hit disk."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from tools.evident_eval.failure_scene import sanitize_trace_line
from tools.evident_eval.source import save
path=Path(sys.argv[1])
limit=int(sys.argv[2]) if len(sys.argv)>2 else 16*1024**2
kept=0;truncated=False
with path.open('w') as output:
    for line in sys.stdin:
        safe=sanitize_trace_line(line)
        size=len(safe.encode('utf-8'))
        if kept+size<=max(0,limit-128):output.write(safe);output.flush();kept+=size
        else:truncated=True
    if truncated:output.write('trace_truncated_text_limit\n')
save(path.with_suffix('.complete.json'),dict(complete=True,truncated=truncated,bytes=path.stat().st_size))
