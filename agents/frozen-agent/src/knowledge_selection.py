"""One deterministic priority for retained and projected diagnostic references."""
from copy import deepcopy
import json


def priority(item):
    score=item.get('score',0)
    if type(score) is not int:score=0
    confirmed=item.get('applicability',{}).get('status','matched')=='matched'
    return (-int(confirmed),-score,item['id'])


def select_packet(packet,max_bytes):
    result=deepcopy({k:v for k,v in packet.items() if k not in ('items','omitted_items')})
    rows=sorted(packet.get('items',[]),key=priority)
    result.update(items=[],omitted_items=len(rows)+packet.get('omitted_items',0))
    for row in rows:
        proposed={**result,'items':result['items']+[deepcopy(row)],'omitted_items':result['omitted_items']-1}
        if len(json.dumps(proposed,ensure_ascii=False).encode())<=max_bytes:result=proposed
    return result
