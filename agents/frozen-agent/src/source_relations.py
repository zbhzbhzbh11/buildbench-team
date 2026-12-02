"""Literal definition/reference/generator leads; never a semantic call graph."""
import re
from pathlib import PurePosixPath
from .common import AgentError, digest

GENERATORS = re.compile(r'cython|swig|bindgen|protoc|codegen|generate\w*|add_custom_command|configure_file|'
                        r'OUT_DIR|rerun-if-changed|\boutputs?\b|\btargets?\b|\.pyx\b|\.proto\b',re.I)
TEMPLATES = {'.pyx','.pxd','.pxi','.i','.in','.tmpl','.template','.j2','.proto','.y','.l'}


def analyze_relations(query, documents, paths, relation='all'):
    if not isinstance(query,str) or not query.strip() or len(query)>512:
        raise AgentError('invalid_relation_query')
    if relation not in {'all','definition','reference','generator'}:raise AgentError('invalid_relation_kind')
    query=query.strip();name=PurePosixPath(query).name;stem=PurePosixPath(name).stem
    artifact=('/' in query or bool(PurePosixPath(query).suffix))
    exact=[p for p in paths if p==query or p.endswith('/'+query) or PurePosixPath(p).name==name] if artifact else []
    sites=[]
    token=re.escape(query)
    word=re.compile(r'(?<![\w])'+token+r'(?![\w])')
    for path,content in sorted(documents.items()):
        version=digest(content.encode('utf-8'));p=PurePosixPath(path);rows=content.splitlines()
        if artifact and p.suffix.lower() in TEMPLATES and (p.stem==stem or p.name==name+'.in'):
            sites.append({'path':path,'sha256':version,'line':1,'kinds':['generation_input'],
                'text':rows[0][:400] if rows else '',
                'basis':'Template/input filename shares the requested artifact stem; verify generator arguments.'})
        for number,line in enumerate(rows,1):
            hit=bool(word.search(line)) or (artifact and name in line)
            if not hit:continue
            kinds=['reference']
            if not artifact:
                if (re.search(r'\b(?:def|class|fn|func|function)\s+(?:\([^)]*\)\s*)?'+token+r'\b',line) or
                        re.search(r'\b'+token+r'\s*\([^;{}]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{',line)):
                    kinds=['definition']
                elif re.search(r'^\s*(?:extern\s+)?[\w:*&<>]+\s+'+token+r'\s*\([^{}]*\)\s*;',line):
                    kinds=['declaration']
            # Adjacent lines are only a lexical lead, not macro/command execution.
            nearby='\n'.join(rows[max(0,number-2):number+2])
            if GENERATORS.search(nearby):kinds.append('generation_rule')
            if relation=='definition' and not {'definition','declaration'}.intersection(kinds):continue
            if relation=='reference' and 'reference' not in kinds:continue
            if relation=='generator' and 'generation_rule' not in kinds:continue
            sites.append({'path':path,'sha256':version,'line':number,'kinds':kinds,
                'text':line[:400],'basis':'Literal match and local syntax only; read the complete current definition/rule.'})
    if relation not in {'all','generator'}:
        sites=[s for s in sites if 'generation_input' not in s['kinds']]
    return {'schema_version':'source-relations.1','query':query,'relation':relation,'sites':sites,
        'artifact_present':bool(exact) if artifact else None,'artifact_paths':sorted(exact),
        'artifact_paths_total':len(exact),'ambiguous_artifact':len(exact)>1,
        'source_observed':False,'semantic_relation_verified':False,
        'guidance':'Read exact current source. Missing generated output is a reason to inspect inputs, '
                   'generator rules and consumers. Filename/syntax matches are leads, not verified dependencies.'}
