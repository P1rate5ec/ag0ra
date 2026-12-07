# cloud-init's own schema validator for the harness (cloud-init is not on PyPI). Ubuntu 24.04's package.
FROM ubuntu:24.04
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends cloud-init \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --no-create-home --shell /usr/sbin/nologin cloudinit
USER cloudinit
ENTRYPOINT ["cloud-init"]
