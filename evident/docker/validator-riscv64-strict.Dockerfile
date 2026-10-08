FROM --platform=linux/riscv64 evident-opensuse-riscv64:latest

# The preheated image contains GCC 15 packages while the rolling repository
# now serves GCC 16. Replace the conflicting bootstrap set once so each case
# starts with a consistent RPM toolchain.
RUN set -eux; \
    zypper --non-interactive modifyrepo --no-gpgcheck --all; \
    zypper --non-interactive modifyrepo --disable repo-openh264 || true; \
    sed -i '/^gpgkey=/d' /etc/zypp/repos.d/*.repo; \
    zypper --non-interactive --no-gpg-checks refresh; \
    zypper --non-interactive --no-gpg-checks remove libgomp1-gcc15; \
    zypper --non-interactive --no-gpg-checks install \
      bash coreutils rpm-build tar gzip bzip2 xz unzip patch diffutils \
      findutils which file make gcc gcc-c++ pkg-config
