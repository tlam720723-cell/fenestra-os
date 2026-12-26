#!/usr/bin/env bash
# Enroll an existing Fenestra OS (or Ubuntu 24.04) machine into Fenestra Update.
set -euo pipefail

PAGES_URL="${PAGES_URL:-https://tlam720723-cell.github.io/fenestra-os}"
APT_URL="${PAGES_URL}/apt"
KEYRING="/usr/share/keyrings/fenestra-archive-keyring.gpg"
SOURCE_FILE="/etc/apt/sources.list.d/fenestra.sources"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Please run this script with sudo: curl -fsSL ${PAGES_URL}/install.sh | sudo bash" >&2
    exit 1
fi

echo "==> Installing Fenestra OS APT signing key..."
install -d -m 0755 /usr/share/keyrings
curl -fsSL "${APT_URL}/fenestra-archive-keyring.gpg" -o "${KEYRING}"
chmod 0644 "${KEYRING}"

echo "==> Configuring Fenestra OS APT repository (${APT_URL})..."
cat > "${SOURCE_FILE}" <<EOF
Types: deb
URIs: ${APT_URL}
Suites: noble
Components: main
Architectures: amd64 all
Signed-By: ${KEYRING}
EOF
chmod 0644 "${SOURCE_FILE}"

echo "==> Updating package lists and installing Fenestra OS update packages..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y fenestra-base fenestra-desktop fenestra-updater

echo ""
echo "Fenestra Update is now installed and active!"
echo "  - Launch GUI : Fenestra Update (in the Start Menu) or run 'fenestra-update-gui'"
echo "  - Run CLI    : fenestra-update check"
echo "  - Background : systemctl status fenestra-update-check.timer"
