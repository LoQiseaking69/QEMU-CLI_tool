# qemu-cli agent as a container (Railway, Fly, any Docker host).
# Uses KVM when /dev/kvm is passed in; otherwise QEMU's TCG software emulation.
FROM debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      qemu-system-x86 qemu-system-arm qemu-utils genisoimage libarchive-tools \
      python3 python3-pip ca-certificates curl tini \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/qemu-cli
COPY pyproject.toml README.md MANIFEST.in ./
COPY qemu_cli_tool ./qemu_cli_tool
RUN pip3 install --no-cache-dir --break-system-packages '.[agent]'

COPY docker/entrypoint.sh /usr/local/bin/qemu-agent-entrypoint
RUN chmod +x /usr/local/bin/qemu-agent-entrypoint

# Images + instance state live on a volume mounted at /data.
ENV QEMU_VM_DIR=/data/vms \
    QEMU_CLI_STATE_DIR=/data/state \
    QEMU_AGENT_HOST=:: \
    QEMU_AGENT_PORT=8787

EXPOSE 8787
# tini reaps the daemonized QEMU processes when they exit.
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/qemu-agent-entrypoint"]
