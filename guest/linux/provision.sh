#!/usr/bin/env bash
# Xenarch analysis-guest provisioning (Debian 12 / Ubuntu 24.04 golden image).
#
# Run ONCE inside a fresh VM during the controlled provisioning phase (temporary internet switch),
# then shut down, detach the internet switch, checkpoint "clean", and use the VHDX as golden image.
# Status: written for Xenarch 0.1.0, NOT yet executed end-to-end by the maintainers — review before use.
#
# Installs only from distro repositories and official upstream release pages. Versions are pinned
# below; update them deliberately and verify checksums published by each project.
set -euo pipefail

JADX_VERSION="${JADX_VERSION:-1.5.1}"
APKTOOL_VERSION="${APKTOOL_VERSION:-2.10.0}"
NODE_MAJOR="${NODE_MAJOR:-22}"
AGENT_USER="${AGENT_USER:-xenarch}"

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run as root"; exit 1; }; }
need_root

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  ca-certificates curl unzip git openssh-server python3 python3-venv python3-pip pipx \
  openjdk-17-jre-headless radare2 yara binutils file hyperv-daemons || \
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  ca-certificates curl unzip git openssh-server python3 python3-venv python3-pip pipx \
  openjdk-17-jre-headless radare2 yara binutils file linux-cloud-tools-virtual

# Node.js from the distro or NodeSource is a policy decision; we use the official tarball + SHASUMS.
cd /tmp
NODE_DIST="https://nodejs.org/dist/latest-v${NODE_MAJOR}.x"
curl -fsSLO "$NODE_DIST/SHASUMS256.txt"
NODE_TGZ=$(grep -o "node-v[0-9.]*-linux-x64.tar.xz" SHASUMS256.txt | head -1)
curl -fsSLO "$NODE_DIST/$NODE_TGZ"
grep " $NODE_TGZ\$" SHASUMS256.txt | sha256sum -c -
tar -xJf "$NODE_TGZ" -C /usr/local --strip-components=1
npm install -g @qwen-code/qwen-code@latest

# JADX (official GitHub release) and apktool (official jar).
curl -fsSLO "https://github.com/skylot/jadx/releases/download/v${JADX_VERSION}/jadx-${JADX_VERSION}.zip"
echo "Verify jadx-${JADX_VERSION}.zip against the checksum on the release page before continuing:"; sha256sum "jadx-${JADX_VERSION}.zip"
mkdir -p /opt/jadx && unzip -oq "jadx-${JADX_VERSION}.zip" -d /opt/jadx && ln -sf /opt/jadx/bin/jadx /usr/local/bin/jadx
curl -fsSL -o /opt/apktool.jar "https://bitbucket.org/iBotPeaches/apktool/downloads/apktool_${APKTOOL_VERSION}.jar"
sha256sum /opt/apktool.jar
printf '#!/bin/sh\nexec java -jar /opt/apktool.jar "$@"\n' > /usr/local/bin/apktool && chmod +x /usr/local/bin/apktool

# Python analysis tools in an isolated venv.
python3 -m venv /opt/xenarch-tools
/opt/xenarch-tools/bin/pip install --upgrade pip
/opt/xenarch-tools/bin/pip install androguard lief capstone pefile flare-capa flare-floss
ln -sf /opt/xenarch-tools/bin/capa /usr/local/bin/capa
ln -sf /opt/xenarch-tools/bin/floss /usr/local/bin/floss

# Agent user: no sudo, no host shares; SSH key-only; accept only the Xenarch proxy variables.
id "$AGENT_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$AGENT_USER"
install -d -m 700 -o "$AGENT_USER" -g "$AGENT_USER" "/home/$AGENT_USER/.ssh" "/home/$AGENT_USER/workspaces"
cat > /etc/ssh/sshd_config.d/xenarch.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowTcpForwarding no
X11Forwarding no
AllowAgentForwarding no
AcceptEnv OPENAI_BASE_URL OPENAI_MODEL OPENAI_API_KEY
CONF
systemctl enable ssh

echo
echo "Provisioning done. Next steps (host side):"
echo " 1. Put the host's agent SSH public key into /home/$AGENT_USER/.ssh/authorized_keys"
echo " 2. Shut down, attach the VM only to the 'Xenarch-Agent' switch, give it a static IP in 172.30.86.0/24"
echo " 3. Record its host key into a dedicated known_hosts file (XENARCH_GUEST_KNOWN_HOSTS)"
echo " 4. Create checkpoint 'clean'"
