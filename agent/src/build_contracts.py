"""Read-only packaging/build constraints. Declarations are not solver results."""
import re
import tomllib
from pathlib import PurePosixPath

BUILD_NAMES={'control','rules','makefile','gnumakefile','makefile.am','makefile.in',
             'cmakelists.txt','meson.build','dune','dune-project','cargo.toml',
             'pyproject.toml','setup.py','setup.cfg','configure','configure.ac','configure.in','build.rs'}


def relevant(path):
    p=PurePosixPath(path)
    return p.name.lower() in BUILD_NAMES or p.suffix.lower() in {'.spec','.cmake','.mk','.am','.ac'}


def _split(value, delimiter):
    # Debian conditions contain commas/operators; preserve raw constraints.
    result=[];start=0;depth=0
    for i,c in enumerate(value):
        if c in '([':depth+=1
        elif c in ')]':depth=max(0,depth-1)
        elif c==delimiter and depth==0:
            result.append(value[start:i].strip());start=i+1
    result.append(value[start:].strip())
    return [x for x in result if x]


def _dependency(path,line,declaration,ecosystem,metadata):
    alternatives=[]
    for value in _split(declaration,'|'):
        match=re.match(r'([A-Za-z0-9_+.-]+)(?::([a-zA-Z0-9_-]+))?',value)
        alternatives.append({'name':match[1] if match else 'unknown',
            'qualifier':match[2] if match else None,'constraint':value[:2048]})
    inventory=metadata.get('available_build_dependencies')
    complete=metadata.get('dependency_inventory_complete') is True
    known=set(inventory) if isinstance(inventory,(dict,list)) and all(isinstance(x,str) for x in inventory) else None
    # A package name being present does not solve versions/profiles/virtual deps.
    availability=('present' if any(a['name'] in known for a in alternatives) else 'absent' if complete else 'unknown') if known is not None else 'unknown'
    return {'path':path,'line':line,'ecosystem':ecosystem,'declaration':declaration[:2048],
        'declaration_truncated':len(declaration)>2048,'alternatives':alternatives,
        'availability':availability,'constraints_satisfied':'unverified'}


def _control_fields(text):
    current=None
    for number,line in enumerate(text.splitlines(),1):
        if line[:1].isspace() and current:
            current[2]+=' '+line.strip()
        else:
            if current:yield tuple(current)
            match=re.match(r'([A-Za-z][A-Za-z0-9-]*):\s*(.*)',line)
            current=[match[1],number,match[2]] if match else None
    if current:yield tuple(current)


def analyze_documents(documents, metadata):
    dependencies=[];commands=[];systems=[];warnings=[];references=[]
    from .recipe_context import recipe_facts
    recipes=[]
    markers={'cmakelists.txt':'cmake','meson.build':'meson','dune-project':'dune',
        'dune':'dune','cargo.toml':'cargo','pyproject.toml':'python','makefile':'make',
        'gnumakefile':'make','configure.ac':'autotools','configure.in':'autotools'}
    for path,text in sorted(documents.items()):
        recipes.extend(recipe_facts(path,text))
        name=PurePosixPath(path).name.lower()
        if name in markers:systems.append({'path':path,'system':markers[name],'basis':'file marker, not effective backend proof'})
        if name=='control':
            for field,line,value in _control_fields(text):
                if field.lower() in {'build-depends','build-depends-indep','build-depends-arch'}:
                    dependencies.extend(_dependency(path,line,x,'debian',metadata) for x in _split(value,','))
        if name in {'cargo.toml','pyproject.toml'}:
            try:
                value=tomllib.loads(text)
                if name=='cargo.toml':
                    sections=[value.get(k,{}) for k in ('dependencies','build-dependencies','dev-dependencies')]
                    for target in value.get('target',{}).values():
                        if isinstance(target,dict):sections.extend(target.get(k,{}) for k in ('dependencies','build-dependencies'))
                    for section in sections:
                        if isinstance(section,dict):
                            for dep in section:dependencies.append(_dependency(path,1,dep,'cargo',{}))
                else:
                    section=value.get('build-system',{})
                    for dep in section.get('requires',[]):
                        if isinstance(dep,str):dependencies.append(_dependency(path,1,dep,'python',{}))
            except (ValueError,TypeError,AttributeError):
                warnings.append({'kind':'unparsed_manifest','path':path,'reason':'Manifest requires direct source inspection.'})
        for line_no,line in enumerate(text.splitlines(),1):
            if name.endswith('.spec'):
                match=re.match(r'\s*BuildRequires\s*:\s*(.*)',line,re.I)
                if match:
                    dependencies.extend(_dependency(path,line_no,x,'rpm',{}) for x in _split(match[1],','))
            for pattern,ecosystem in ((r'\bfind_package\s*\(([^)]+)','cmake'),
                    (r"\bdependency\s*\(\s*['\"]([^'\"]+)",'meson')):
                match=re.search(pattern,line,re.I)
                if match:dependencies.append(_dependency(path,line_no,match[1],ecosystem,{}))
            if re.search(r'\b(?:dh_auto_\w+|dune\s+(?:build|runtest)|ctest|pytest|cargo\s+(?:test|build)|go\s+test|meson\s+(?:test|setup)|make\b.*\b(?:test|check))',line):
                commands.append({'path':path,'line':line_no,'command':line[:1200],'effective_backend':'unverified'})
            if re.search(r'cython|swig|bindgen|protoc|generate|codegen|configure_file|add_custom_command|build\.rs',line,re.I):
                references.append({'path':path,'line':line_no,'text':line[:600],'relation':'possible generator/build rule; heuristic'})
    return {'schema_version':'build-contracts.1','dependencies':dependencies,'commands':commands,
        'recipe_facts':recipes,
        'build_systems':systems,'generator_references':references,'warnings':warnings,
        'build_verified':False,'source_observed':False,
        'limitations':['No macro execution, dependency solving or host probes.',
            'Presence is not version/architecture/profile satisfaction. Read cited source before editing.']}


def compare_documents(before, after, metadata):
    old=analyze_documents(before,metadata);new=analyze_documents(after,metadata)
    warnings=[]
    for path,text in after.items():
        prior=before.get(path,'')
        if prior==text:continue
        if re.search(r'\bdune\s+runtest',prior) and 'dh_auto_test' in text and not re.search(r'--buildsystem[=\s]+dune',text):
            warnings.append({'kind':'test_backend_change','path':path,
                'reason':'Dune test replaced by debhelper without explicit Dune selection; inspect backend and argument semantics.'})
        if any(re.search(token,prior) and not re.search(token,text) for token in (r'\bctest\b',r'\bpytest\b',r'\bcargo\s+test',r'\bgo\s+test')):
            warnings.append({'kind':'test_command_change','path':path,'reason':'Check original test registration, backend, cwd and flags.'})
        if re.search(r'-l\w+|CFLAGS|CXXFLAGS|LDFLAGS|target_link_libraries',prior+text):
            warnings.append({'kind':'link_or_flags_change','path':path,'reason':'Review retained hardening, architecture flags and link ordering.'})
    old_deps={(d['path'],d['declaration']) for d in old['dependencies']}
    for dep in new['dependencies']:
        if (dep['path'],dep['declaration']) not in old_deps:
            warnings.append({'kind':'added_dependency','path':dep['path'],'declaration':dep['declaration'],
                'availability':dep['availability'],'reason':'Verify necessity and locked-environment availability; presence alone does not solve constraints.'})
    return {**new,'warnings':new['warnings']+warnings}
