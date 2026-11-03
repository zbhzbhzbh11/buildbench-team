"""Measured time guidance, never an additional call quota or edit authority."""
import math


def time_plan(remaining_seconds, requests, reserved_calls):
    durations=[]
    for item in requests:
        value=item.get('duration_seconds')
        if (item.get('sent') is True and not item.get('error') and
                type(value) in (int,float) and math.isfinite(value) and value>0):
            durations.append(value)
    durations.sort()
    latency=durations[math.ceil(len(durations)*.75)-1] if durations else None
    workflow_seconds=latency*reserved_calls if latency is not None else None
    return {'planning_only':True,'basis':'observed completed model requests; not a guaranteed future latency',
            'latency_samples':len(durations),'latency_p75_seconds':latency,
            'estimated_remaining_requests':math.floor(remaining_seconds/latency) if latency else None,
            'reserved_workflow_calls':reserved_calls,'estimated_workflow_seconds':workflow_seconds,
            # Leave room for delivery plus another equally costly block of essential
            # evidence/correction. This hint never removes a tool or ends a request.
            'converge':workflow_seconds is not None and remaining_seconds<=2*workflow_seconds}
