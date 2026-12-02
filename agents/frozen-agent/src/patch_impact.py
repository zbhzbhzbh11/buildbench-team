"""Heuristic change-family discovery; no semantic or build success claims."""
import re
from .common import digest

FAMILIES={
    'atomic':r'__atomic_\w+|__sync_\w+|atomic_\w+|memory_order_\w+',
    'simd':r'\b(?:v[a-z0-9_]+q?_[usfp]\d+|_mm\w+|sv[a-z0-9_]+|__ARM_NEON|__AVX\w*|__SSE\w*)\b',
    'generated':r'\b(?:cython|swig|bindgen|protoc|codegen|generate\w*)\b',
    'abi':r'#MISSING:|@Base|\b(?:visibility|dllexport|dllimport)\b',
    'boundary':r'\b(?:size_t|ssize_t|ptrdiff_t|uint\d+_t|int\d+_t|overflow|underflow)\b',
}


def analyze_impact(changes, documents):
    families=set();symbols=set();changed=[]
    for path,(before,after) in changes.items():
        changed.append(path)
        # Changed lines only, not a whole-file keyword lottery.
        import difflib
        delta='\n'.join(line[1:] for line in difflib.ndiff(before.splitlines(),after.splitlines()) if line[:2] in ('+ ','- '))
        for name,pattern in FAMILIES.items():
            if re.search(pattern,delta,re.I):families.add(name)
        symbols.update(set(re.findall(r'\b[A-Za-z_]\w{3,}\b',delta))-{
            'return','const','static','unsigned','include','define','while','false','true',
            'void','auto','using','public','private','class','struct'})
    related=[]
    for path,text in sorted(documents.items()):
        version=digest(text.encode('utf-8'))
        for line,content in enumerate(text.splitlines(),1):
            matched=[name for name in sorted(families) if re.search(FAMILIES[name],content,re.I)]
            if not matched and symbols.intersection(re.findall(r'\b[A-Za-z_]\w*\b',content)):
                matched=['literal_reference']
            for family in matched:
                related.append({'path':path,'sha256':version,'line':line,'family':family,'modified_file':path in changes,
                    'text':content[:400],'judgment':'heuristic; read current source and establish causality'})
    return {'schema_version':'patch-impact.1','modified_paths':sorted(changed),'families':sorted(families),
        'related_sites':related,'repair_verified':False,'source_observed':False,
        'checks':['Check same-mechanism sites, widths and architecture branches.',
                  'Preserve ABI, concurrency and registered tests; related text is not proof.']}
