#!/usr/bin/env bash
# Reproducibly install upstream Fluent GTK and Icon themes used by Fenestra OS.
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Please run with sudo." >&2
    exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Installing Fluent GTK theme..."
git clone --depth=1 https://github.com/vinceliuice/Fluent-gtk-theme.git "$WORK/Fluent-gtk-theme"
"$WORK/Fluent-gtk-theme/install.sh" -d /usr/share/themes -t default

echo "==> Installing Fluent Icon theme..."
git clone --depth=1 https://github.com/vinceliuice/Fluent-icon-theme.git "$WORK/Fluent-icon-theme"
"$WORK/Fluent-icon-theme/install.sh" -d /usr/share/icons

echo "Done! Fluent GTK and Icon themes installed."
