"""Consume published material facts without executing or repeating the producer audit."""
import csv
import io

from .identity import is_sha

MATERIAL_STATES={'official_exact_complete','exact_materials_partial','local_alternative_only','identity_unverified'}


def _present(ref,snapshot):
    return isinstance(ref,dict) and is_sha(ref.get('sha256')) and snapshot.read(ref) is not None


def read_published_materials(entry,catalog_sha256,originals,snapshot):
    """The shared final entry pins all files of the explicit v2 coverage release."""
    from .handoffs import find_artifact
    if entry.get('status')!='final':return {}
    cref=find_artifact(entry,'buildbench.material-case-catalog.v2',snapshot)
    vref=find_artifact(entry,'buildbench.material-expansion-static-verification.v1',snapshot)
    if vref is None:vref=find_artifact(entry,'buildbench.configuration-only-catalog-verification.v1',snapshot)
    catalog=snapshot.json(cref) if cref else None
    verification=snapshot.json(vref) if vref else None
    expected=set(originals)
    if not isinstance(catalog,dict) or (catalog.get('schema_version'),catalog.get('publication_state'))!=('2.0.0','final'):
        snapshot.issue('material_final_catalog_unverified',entry['entry']['path']);return {}
    rows=catalog.get('cases');baseline=catalog.get('baseline',{})
    if (not isinstance(rows,list) or not all(isinstance(r,dict) and isinstance(r.get('case_id'),str) for r in rows)
            or len(rows)!=len(expected) or {r['case_id'] for r in rows}!=expected
            or catalog.get('case_count')!=len(expected) or not isinstance(baseline,dict)
            or baseline.get('manifest',{}).get('sha256')!=catalog_sha256
            or baseline.get('case_count')!=len(expected) or set(baseline.get('case_ids',[]))!=expected):
        snapshot.issue('material_catalog_frozen_case_set_mismatch',cref['path']);return {}
    if (not isinstance(verification,dict) or verification.get('publication_stage',verification.get('publication_state'))!='final'
            or verification.get('passed') is not True or verification.get('catalog_sha256')!=cref['sha256']
            or verification.get('case_count')!=len(expected)
            or (verification.get('schema')=='buildbench.configuration-only-catalog-verification.v1'
                and (verification.get('CSV_rows')!=len(expected) or verification.get('prior_case_ID_package_platform_and_dependency_evidence_unchanged') is not True))):
        snapshot.issue('material_final_verification_pending',cref['path']);return {}
    csvrefs=[r for r in entry['artifacts'] if r['path'].lower().endswith('.csv')]
    # Only the published coverage CSV with the same exact set is accepted.
    matching=[]
    for ref in csvrefs:
        try:
            raw=snapshot.read(ref)
            csvrows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))) if raw is not None else []
            if len(csvrows)==len(expected) and {r.get('case_id') for r in csvrows}==expected:matching.append(ref)
        except (ValueError,UnicodeError,csv.Error):pass
    if len(matching)!=1:
        snapshot.issue('material_csv_catalog_mismatch',cref['path']);return {}
    return _case_rows(rows,originals,snapshot,cref,[entry['entry'],cref,vref,matching[0]],v2=True)


def read_final_materials(handoff_ref,catalog_sha256,originals,snapshot):
    h=snapshot.json(handoff_ref)
    if not isinstance(h,dict) or (h.get('schema'),h.get('schema_version'),h.get('publication_state'))!=('buildbench.material-handoff.v1','1.0.0','final'):
        snapshot.issue('material_final_handoff_required',handoff_ref.get('path'))
        return {}
    catalog=snapshot.json(h.get('catalog'))
    verification=snapshot.json(h.get('verification'))
    raw_csv=snapshot.read(h.get('csv'))
    if not isinstance(catalog,dict) or (catalog.get('schema'),catalog.get('schema_version'),catalog.get('publication_state'))!=('buildbench.material-case-catalog.v1','1.0.0','final'):
        snapshot.issue('material_final_catalog_unverified',handoff_ref['path'])
        return {}
    expected=set(originals)
    rows=catalog.get('cases')
    baseline=catalog.get('baseline',{})
    if (not isinstance(rows,list) or not all(isinstance(c,dict) and isinstance(c.get('case_id'),str) for c in rows)
            or len(rows)!=len(expected) or {c['case_id'] for c in rows}!=expected
            or baseline.get('manifest',{}).get('sha256')!=catalog_sha256
            or baseline.get('case_count')!=len(expected) or set(baseline.get('case_ids',[]))!=expected):
        snapshot.issue('material_catalog_frozen_case_set_mismatch',handoff_ref['path'])
        return {}
    if not isinstance(verification,dict) or verification.get('schema')!='buildbench.material-catalog-verification.v1' or verification.get('publication_state')!='final' or verification.get('success') is not True or verification.get('case_records')!=len(expected) or verification.get('errors'):
        snapshot.issue('material_final_verification_pending',handoff_ref['path'])
        return {}
    try:
        csv_rows=list(csv.DictReader(io.StringIO(raw_csv.decode('utf-8-sig')))) if raw_csv is not None else []
        if len(csv_rows)!=len(expected) or {r.get('case_id') for r in csv_rows}!=expected:
            raise ValueError('csv_ids_mismatch')
    except (ValueError,UnicodeError,csv.Error):
        snapshot.issue('material_csv_catalog_mismatch',handoff_ref['path'])
        return {}
    return _case_rows(rows,originals,snapshot,h['catalog'],[handoff_ref,h['catalog'],h['verification'],h['csv']])


def _case_rows(rows,originals,snapshot,catalog_ref,publication_refs,v2=False):
    result={}
    for row in rows:
        cid=row['case_id'];source=row.get('source',{});deps=row.get('dependency_lock',{})
        source=source if isinstance(source,dict) else {};deps=deps if isinstance(deps,dict) else {}
        refs=list(publication_refs)
        meta=snapshot.json(source.get('public_case_metadata'))
        source_ok=(source.get('all_source_bytes_verified') is True and isinstance(meta,dict) and meta.get('case_id')==cid
                   and isinstance(meta.get('integrity'),dict) and meta['integrity'].get('source_input_aggregate_sha256')==originals[cid])
        inv_ref=deps.get('inventory');inv=snapshot.json(inv_ref) if inv_ref else None
        dep_count=present=missing=None
        if isinstance(inv,dict) and (inv.get('schema'),inv.get('schema_version'),inv.get('case_id'))==('buildbench.material-dependency-inventory.v1','1.0.0',cid):
            files=inv.get('files',[])
            if (isinstance(files,list) and all(isinstance(f,dict) for f in files)
                    and all(type(inv.get(k)) is int and inv[k]>=0 for k in ['count','present','missing'])
                    and inv['count']==len(files)==inv['present']+inv['missing']):
                confirmed=sum(f.get('status')=='verified_present' and f.get('hash_verified') is True and is_sha(f.get('sha256')) for f in files)
                if confirmed==inv['present']:
                    dep_count,present,missing=(inv[k] for k in ['count','present','missing'])
                    refs.append(inv_ref)
        if dep_count is None:
            snapshot.issue('material_dependency_inventory_pending',catalog_ref['path'],case_id=cid)
        cfg=row.get('build_configuration',{})
        variants=row.get('runner_handoff',{}).get('material_variants',[])
        variants=variants if isinstance(variants,list) else []
        cfg_ok=_present(cfg.get('physical_exact_buildconfig'),snapshot)
        lock_ok=_present(deps.get('physical_online_exact_lock'),snapshot)
        manifest_ok=None;online_complete=row.get('official_online_environment',{}).get('all_required_physical_parts_present') is True
        if v2:
            online=row.get('online_configuration',{});online=online if isinstance(online,dict) else {}
            available={}
            for name in ['manifest','buildconfig','dependency_lock']:
                part=online.get(name,{});part=part if isinstance(part,dict) else {}
                ref=part.get('file')
                available[name]=is_sha(part.get('official_expected_sha256')) and isinstance(ref,dict) and ref.get('sha256')==part['official_expected_sha256'] and _present(ref,snapshot)
                if available[name]:refs.append(ref)
            cfg_ok=available['buildconfig'];lock_ok=available['dependency_lock'];manifest_ok=available['manifest']
            measurements=row.get('measurements',{});measurements=measurements if isinstance(measurements,dict) else {}
            online_complete=measurements.get('online_materials_complete') is True and all(available.values())
            variants=row.get('material_variants',[]);variants=variants if isinstance(variants,list) else []
            for name in ['online_build_configuration_profile','selected_variant_execution_profile']:
                profile=row.get(name)
                if isinstance(profile,dict) and _present(profile,snapshot):refs.append(profile)
        status=row.get('material_status')
        row_schema=('buildbench.runner-material-case.v2','2.0.0') if v2 else ('buildbench.material-case.v1','1.0.0')
        if (row.get('schema'),row.get('schema_version'))!=row_schema or not isinstance(status,str) or status not in MATERIAL_STATES or not source_ok or (v2 and row.get('official_200_member') is not True):
            snapshot.issue('material_case_identity_pending',catalog_ref['path'],case_id=cid)
            status='unknown'
        result[cid]={
            'material_status':status,'material_raw_status':row.get('material_status'),
            'material_variant':row.get('selected_material_variant') if v2 else row.get('material_variant'),
            'material_scope':row.get('material_status_scope') if v2 else row.get('status_scope'),
            'source_identity_status':'producer_verified_exact_case' if source_ok else 'pending',
            'configuration_status':'online_buildconfig_available' if cfg_ok else 'online_buildconfig_missing',
            'online_buildconfig_present':cfg_ok,'online_dependency_lock_present':lock_ok,'online_manifest_present':manifest_ok,
            'online_exact_materials_complete':online_complete,
            'dependency_count':dep_count,'dependencies_present':present,'dependencies_missing':missing,
            'dependency_evidence_scope':'final material producer inventory; no DEB re-audit or build by scorer',
            'available_material_variants':[v.get('variant_id') for v in variants if isinstance(v,dict)],
            'complete_material_variants':[v.get('variant_id') for v in variants if isinstance(v,dict) and v.get('material_complete') is True],
            'route_integration_status':'not_assessed','real_build_validation_status':'not_run',
            'material_gaps':row.get('gaps',[]),'known_differences':row.get('known_differences',[]),
            'blocking_reasons':[g.get('type',g.get('code')) for g in row.get('gaps',[]) if isinstance(g,dict)],
            'material_evidence':refs+[source['public_case_metadata']] if isinstance(source.get('public_case_metadata'),dict) else refs,
            'material_catalog_sha256':catalog_ref['sha256']}
    return result
