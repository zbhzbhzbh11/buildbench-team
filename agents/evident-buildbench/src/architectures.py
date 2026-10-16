"""Expected architecture names are separate from observed execution and ABI."""
ALIASES={'amd64':'x86_64','x86_64':'x86_64','arm64':'aarch64','aarch64':'aarch64','riscv64':'riscv64'}
DEBIAN={'x86_64':'amd64','aarch64':'arm64','riscv64':'riscv64'}


def profile(value):
    try: canonical=ALIASES[value]
    except (KeyError,TypeError): raise ValueError('unsupported_architecture') from None
    return {'canonical_arch':canonical,'debian_arch':DEBIAN[canonical],
            'execution_platform':'linux/'+DEBIAN[canonical],
            'observed_abi':None,'execution_verified':False,
            'scope':'expected naming only; the host must separately attest rootfs, compiler, ABI, dependencies and target execution'}
