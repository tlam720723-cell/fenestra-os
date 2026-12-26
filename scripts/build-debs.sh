#!/usr/bin/env bash
# Build Fenestra OS Debian packages (.deb), SHA256SUMS, and manifest.json
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(tr -d '[:space:]' < "$ROOT_DIR/VERSION")}"
OUT_DIR="${OUT_DIR:-$ROOT_DIR/dist}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

if [[ -z "$VERSION" ]]; then
    echo "Error: VERSION is empty" >&2
    exit 1
fi

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR"/*.deb "$OUT_DIR/SHA256SUMS" "$OUT_DIR/manifest.json"

PACKAGES=(fenestra-base fenestra-desktop fenestra-updater)

for pkg in "${PACKAGES[@]}"; do
    src="$ROOT_DIR/packages/$pkg"
    stage="$WORK_DIR/$pkg"
    mkdir -p "$stage/DEBIAN"

    # Copy package filesystem tree
    if [[ -d "$src/root" ]]; then
        cp -a "$src/root/." "$stage/"
    fi

    # Copy Debian metadata
    cp -a "$src/DEBIAN/." "$stage/DEBIAN/"

    # Render @VERSION@ templates
    if [[ -f "$stage/DEBIAN/control.in" ]]; then
        sed "s|@VERSION@|${VERSION}|g" "$stage/DEBIAN/control.in" > "$stage/DEBIAN/control"
        rm -f "$stage/DEBIAN/control.in"
    fi
    if [[ -f "$stage/DEBIAN/postinst" ]]; then
        sed -i "s|@VERSION@|${VERSION}|g" "$stage/DEBIAN/postinst"
        chmod 0755 "$stage/DEBIAN/postinst"
    fi
    if [[ -f "$stage/DEBIAN/prerm" ]]; then
        sed -i "s|@VERSION@|${VERSION}|g" "$stage/DEBIAN/prerm"
        chmod 0755 "$stage/DEBIAN/prerm"
    fi
    if [[ -f "$stage/etc/fenestra-release.in" ]]; then
        sed "s|@VERSION@|${VERSION}|g" "$stage/etc/fenestra-release.in" > "$stage/etc/fenestra-release"
        rm -f "$stage/etc/fenestra-release.in"
    fi

    # Strip any Python bytecode caches from staged package tree
    find "$stage" -type d -name '__pycache__' -exec rm -rf {} +
    find "$stage" -type f -name '*.py[co]' -delete

    # Normalize directory & file permissions (dpkg-deb requires DEBIAN to be 0755..0775)
    find "$stage" -type d -exec chmod 0755 {} +
    find "$stage" -type f -exec chmod go-w {} +
    chmod 0644 "$stage/DEBIAN/control"
    [[ -f "$stage/DEBIAN/conffiles" ]] && chmod 0644 "$stage/DEBIAN/conffiles"
    [[ -f "$stage/DEBIAN/postinst" ]] && chmod 0755 "$stage/DEBIAN/postinst"
    [[ -f "$stage/DEBIAN/prerm" ]] && chmod 0755 "$stage/DEBIAN/prerm"
    [[ -f "$stage/etc/fenestra-release" ]] && chmod 0644 "$stage/etc/fenestra-release"
    [[ -d "$stage/usr/bin" ]] && chmod 0755 "$stage/usr/bin/"*
    [[ -d "$stage/usr/local/bin" ]] && chmod 0755 "$stage/usr/local/bin/"*

    # Compute Installed-Size (in KiB)
    installed_kb="$(du -sk --exclude=DEBIAN "$stage" | awk '{print $1}')"
    printf 'Installed-Size: %s\n' "$installed_kb" >> "$stage/DEBIAN/control"

    deb_out="$OUT_DIR/${pkg}_${VERSION}_all.deb"
    dpkg-deb --root-owner-group --build "$stage" "$deb_out"
done

# Generate SHA256SUMS
(
    cd "$OUT_DIR"
    sha256sum ./*.deb | sed 's| \./| |' > SHA256SUMS
)

# Generate manifest.json
python3 - "$VERSION" "$OUT_DIR" <<'PY'
import datetime, hashlib, json, sys
from pathlib import Path

version = sys.argv[1]
out_dir = Path(sys.argv[2])
packages = []
for deb in sorted(out_dir.glob("*.deb")):
    sha = hashlib.sha256(deb.read_bytes()).hexdigest()
    packages.append({
        "filename": deb.name,
        "size": deb.stat().st_size,
        "sha256": sha,
    })

manifest = {
    "os": "Fenestra OS",
    "version": version,
    "base": "Ubuntu 24.04 LTS (noble)",
    "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    "packages": packages,
}
(out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY

echo "Built Fenestra OS ${VERSION} packages in ${OUT_DIR}:"
ls -lh "$OUT_DIR"/*.deb "$OUT_DIR/SHA256SUMS" "$OUT_DIR/manifest.json"
