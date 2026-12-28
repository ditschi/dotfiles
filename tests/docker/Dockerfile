# Supported versions: UBUNTU_VERSIONS in tests/integration/conftest.py
ARG UBUNTU_VERSION=26.04
FROM ubuntu:${UBUNTU_VERSION}
ARG UBUNTU_VERSION
# Test-only: skip TLS verification when the build host intercepts TLS (set INSECURE_TLS=1)
ARG INSECURE_TLS=0

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8

# Test-only: no recommended packages, so the Ansible APT runs install only what we
# ask for (the GNOME set pulls ~450 extra packages otherwise)
RUN printf 'APT::Install-Recommends "false";\n' >/etc/apt/apt.conf.d/99-no-recommends \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        python3 \
        python3-venv \
        zsh \
        sudo \
        unzip \
        ansible-core \
    # 25.10+ default to sudo-rs; classic sudo stays available as sudo.ws
    && case "$UBUNTU_VERSION" in 24.04) ;; *) apt-get install -y --no-install-recommends sudo-rs ;; esac \
    && rm -rf /var/lib/apt/lists/* \
    && if [ "$INSECURE_TLS" = 1 ]; then echo insecure >/root/.curlrc; fi \
    && curl -fsSL https://mise.run | MISE_VERSION=v2026.10.17 MISE_INSTALL_PATH=/usr/local/bin/mise sh \
    && curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL=/usr/local/bin sh \
    && mkdir -p /usr/share/ansible/collections \
    && if [ "$INSECURE_TLS" = 1 ]; then export GIT_SSL_NO_VERIFY=1; fi \
    && ansible-galaxy collection install "git+https://github.com/ansible-collections/ansible.posix.git,1.6.2" \
        $([ "$INSECURE_TLS" = 1 ] && echo --ignore-certs) \
        -p /usr/share/ansible/collections \
    && rm -f /root/.curlrc \
    && useradd --create-home --shell /bin/bash tester \
    && echo 'tester ALL=(ALL) NOPASSWD:ALL' >/etc/sudoers.d/tester \
    && chmod 0440 /etc/sudoers.d/tester \
    # Second user whose sudo asks for a password (test credential, containers only)
    && useradd --create-home --shell /bin/bash --groups sudo pwtester \
    && echo 'pwtester:machine-test-password' | chpasswd \
    && echo 'machine-test-password' >/home/pwtester/.become-password \
    && chown pwtester:pwtester /home/pwtester/.become-password \
    && chmod 0600 /home/pwtester/.become-password

USER tester
ENV HOME=/home/tester
WORKDIR /dotfiles
