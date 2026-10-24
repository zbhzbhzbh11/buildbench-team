"""Competition has no local Docker capability. The host may supply a backend."""
def unavailable(candidate):
    return {'candidate_hash':candidate,'validator':'none','status':'unverified','exit_code':None,'log_path':None,'artifacts':[]}
