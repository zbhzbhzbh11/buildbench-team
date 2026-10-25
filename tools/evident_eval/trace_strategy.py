"""Versioned, named observer strategies; payload buffers are never traced."""
STRATEGY_VERSION = 'layered-failure-detail-v3'
DEFAULT_MODE = 'failure_detail'
POST_FAILURE_POLICY = 'existing-proven-scene-templates-v1'
DECISION_SHA256 = '4c18e48a5e51bb5a789d6c7b6289e9ec000c7051cb2a0b35d565e4346c17b344'
CONTRACT_SHA256 = 'cc74c5f6045eacab4e0ce1bf9c6c1b088c85c25bad4e40abdcd9dfd5d2b60e63'
WORKER_POLICY = 'trusted_pre_target'
PARSER_PROTOCOL = 'bounded-batch-v1-with-single-record-v1-boundary'
BASIC_FILTER = 'execve,execveat,clone,clone3,fork,vfork,chdir,chroot,fchdir,setns,unshare,pivot_root,exit,exit_group'
# Retained as historical policy data only; no current mode selects this filter.
SUPERSEDED_DETAILED_FILTER = BASIC_FILTER + ',%process,%file,%memory,close,dup,dup2,dup3,fcntl,lseek,fstat'


def validate_mode(mode):
    if mode == 'detailed':
        raise ValueError('superseded_continuous_detailed_strategy')
    if not isinstance(mode, str) or mode not in ('off', 'basic', 'failure_detail'):
        raise ValueError('invalid_trace_mode')
    return mode


def syscall_filter(mode):
    validate_mode(mode)
    return None if mode=='off' else BASIC_FILTER


def capture_policy(mode=DEFAULT_MODE):
    validate_mode(mode)
    return dict(strategy_version=STRATEGY_VERSION,mode=mode,primary_filter=syscall_filter(mode),
        post_failure_detail_policy=POST_FAILURE_POLICY,post_failure_detail_enabled=mode=='failure_detail',
        coverage='basic_process_command_directory_only;unobserved_syscalls_unknown',
        diagnostic_scope='existing_finite_nativeAMD64_contracts_only',
        worker_policy=WORKER_POLICY,parser_protocol=PARSER_PROTOCOL,
        decision_sha256=DECISION_SHA256,contract_sha256=CONTRACT_SHA256)
