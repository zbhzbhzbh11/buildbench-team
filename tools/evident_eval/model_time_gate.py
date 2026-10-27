"""Pure admission; never sleeps, starts work, changes STOP or writes a ledger.

The provider's billing point for a request spanning a boundary remains unknown.
The case margin reduces exposure; it does not guarantee a zero peak-time bill.
"""
import datetime as dt
import hashlib
import json
import math
from pathlib import Path

SHANGHAI=dt.timezone(dt.timedelta(hours=8),'Asia/Shanghai')


class ModelTimeWait(ValueError):
    """Pre-start waiting condition, not an attempted repair failure."""
    def __init__(self,decision):
        self.decision=decision
        super().__init__('model_time_wait:'+decision['reason'])


def _stamp(value):
    stamp=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('timezone_required')
    return stamp.astimezone(SHANGHAI)


def _utcnow():
    return dt.datetime.now(dt.timezone.utc)


def _peak_permission(config,gate,point,end):
    reference=gate.get('peak_authorization')
    if not isinstance(reference,dict):return False
    try:
        path=Path(reference['path'])
        if path.is_symlink() or not path.is_file():return False
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=reference['sha256']:return False
        permission=json.loads(raw.decode('utf-8-sig'))
        amount=float(permission['max_additional_cny']);budget=float(config['batch_budget_cny'])
        pricing=config.get('pricing',{})
        peak_rates=all(float(pricing.get(key,0))==rate for key,rate in (
            ('uncached_input_cny_per_m',2),('cached_input_cny_per_m',0.04),('output_cny_per_m',8)))
        start,expiry=_stamp(permission['valid_from']),_stamp(permission['valid_until'])
        return bool(permission.get('schema')=='buildbench-model-peak-authorization-v1'
            and permission.get('explicit_human_authorization') is True
            and permission.get('scope')=='R1_model_requests'
            and isinstance(config.get('experiment_id'),str) and bool(config['experiment_id'])
            and permission.get('experiment_id')==config['experiment_id']
            and isinstance(permission.get('authorization_text'),str) and permission['authorization_text'].strip()
            and type(permission['max_additional_cny']) in (int,float)
            and type(config.get('batch_budget_cny')) in (int,float) and peak_rates
            and math.isfinite(amount) and math.isfinite(budget) and 0<budget<=amount
            and start<=point<expiry and end<=expiry)
    except (KeyError,TypeError,ValueError,OSError):return False


def _period(calendar,point):
    day=point.date();key=day.isoformat()
    if key in calendar.get('uncertain_dates',[]):return 'unknown_calendar'
    # The tariff says weekends, including a shifted working weekend, are off peak.
    if day.weekday()>=5:return 'offpeak'
    if key in calendar.get('statutory_holidays',[]):return 'offpeak'
    known=any(dt.date.fromisoformat(start)<=day<=dt.date.fromisoformat(end)
              for start,end in calendar.get('ordinary_weekday_ranges',[]))
    if not known:return 'unknown_calendar'
    second=point.hour*3600+point.minute*60+point.second
    return 'peak' if 9*3600<=second<12*3600 or 14*3600<=second<18*3600 else 'offpeak'


def _decision(config,now,horizon,phase):
    try:
        gate=config['model_time_gate'];calendar=gate['calendar']
        margin=gate['case_margin_seconds']
        if gate['timezone']!='Asia/Shanghai' or type(margin) is not int or margin<120:
            raise ValueError('invalid_gate_contract')
        if not isinstance(calendar,dict) or not calendar.get('source_url'):
            raise ValueError('calendar_source_required')
        now=now or _utcnow()
        if now.tzinfo is None:raise ValueError('timezone_required')
        now=now.astimezone(SHANGHAI)
        end=now+dt.timedelta(seconds=horizon+margin if phase=='case' else 0)
        points=[now]
        day=now.date()
        while day<=end.date():
            for hour in (0,9,12,14,18):
                point=dt.datetime.combine(day,dt.time(hour),SHANGHAI)
                if now<point<end:points.append(point)
            day+=dt.timedelta(days=1)
        used_peak_permission=False
        for point in sorted(points):
            period=_period(calendar,point)
            if period=='unknown_calendar':
                return dict(allowed=False,reason='unknown_calendar',phase=phase,observed_at=now.isoformat())
            if period=='peak':
                if not _peak_permission(config,gate,point,end):
                    return dict(allowed=False,reason='peak_without_current_authorization' if point==now
                                else 'insufficient_offpeak_window',phase=phase,observed_at=now.isoformat())
                used_peak_permission=True
        return dict(allowed=True,reason='explicit_peak_authorization' if used_peak_permission else 'offpeak',
                    phase=phase,observed_at=now.isoformat(),required_until=end.isoformat(),
                    case_agent_limit_seconds=horizon if phase=='case' else None,
                    case_margin_seconds=margin)
    except (KeyError,TypeError,ValueError,OverflowError):
        return dict(allowed=False,reason='invalid_or_missing_time_gate',phase=phase)


def case_start(config,*,now=None):
    return _decision(config,now,1200,'case')


def request_start(config,*,now=None):
    return _decision(config,now,0,'request')


def require_case_start(config,*,now=None):
    result=case_start(config,now=now)
    if not result['allowed']:raise ModelTimeWait(result)
    return result


def require_request_start(config,*,now=None):
    result=request_start(config,now=now)
    if not result['allowed']:raise ModelTimeWait(result)
    return result
