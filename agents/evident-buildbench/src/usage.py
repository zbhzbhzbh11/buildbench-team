"""Validated usage facts shared by billing and failure diagnostics."""
def usage_facts(response, received=True):
    raw=response.get('usage') if isinstance(response,dict) else None
    values={};fields={}
    for native,chat in (('input_tokens','prompt_tokens'),('output_tokens','completion_tokens')):
        key=chat if isinstance(raw,dict) and ('prompt_tokens' in raw or 'completion_tokens' in raw) else native
        if not isinstance(raw,dict) or key not in raw:fields[native]='missing'
        elif type(raw[key]) is int and raw[key]>=0:values[native]=raw[key];fields[native]='known'
        else:fields[native]='invalid'
    status='complete' if len(values)==2 else 'partial' if values else 'invalid' if 'invalid' in fields.values() or (raw is not None and not isinstance(raw,dict)) else 'missing'
    return dict(response_received=received,status=status,values=values,fields=fields)
