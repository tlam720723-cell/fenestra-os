#!/usr/bin/env bash
# Build a signed APT repository + GitHub Pages site from dist/*.deb
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(tr -d '[:space:]' < "$ROOT_DIR/VERSION")}"
DIST_DIR="${DIST_DIR:-$ROOT_DIR/dist}"
PAGES_DIR="${PAGES_DIR:-$DIST_DIR/pages}"
APT_DIR="$PAGES_DIR/apt"
SUITE="noble"
COMPONENT="main"
GITHUB_REPO="${GITHUB_REPO:-tlam720723-cell/fenestra-os}"
PAGES_URL="${PAGES_URL:-https://tlam720723-cell.github.io/fenestra-os}"

rm -rf "$PAGES_DIR"
mkdir -p \
    "$APT_DIR/pool/$COMPONENT" \
    "$APT_DIR/dists/$SUITE/$COMPONENT/binary-amd64" \
    "$APT_DIR/dists/$SUITE/$COMPONENT/binary-all"

cp -a "$DIST_DIR"/*.deb "$APT_DIR/pool/$COMPONENT/"

# Generate Packages and Packages.gz for both binary-amd64 and binary-all
(
    cd "$APT_DIR"
    dpkg-scanpackages --multiversion "pool/$COMPONENT" > "dists/$SUITE/$COMPONENT/binary-amd64/Packages"
    gzip -9 -k -f "dists/$SUITE/$COMPONENT/binary-amd64/Packages"
    cp "dists/$SUITE/$COMPONENT/binary-amd64/Packages" "dists/$SUITE/$COMPONENT/binary-all/Packages"
    cp "dists/$SUITE/$COMPONENT/binary-amd64/Packages.gz" "dists/$SUITE/$COMPONENT/binary-all/Packages.gz"

    apt-ftparchive \
        -o APT::FTPArchive::Release::Origin="Fenestra OS" \
        -o APT::FTPArchive::Release::Label="Fenestra OS" \
        -o APT::FTPArchive::Release::Suite="$SUITE" \
        -o APT::FTPArchive::Release::Codename="$SUITE" \
        -o APT::FTPArchive::Release::Architectures="amd64 all" \
        -o APT::FTPArchive::Release::Components="$COMPONENT" \
        -o APT::FTPArchive::Release::Description="Fenestra OS Official APT Repository" \
        release "dists/$SUITE" > "dists/$SUITE/Release"
)

# Sign APT Release file if a GPG signing key is available
GPG_KEY_ID="${GPG_KEY_ID:-}"
if [[ -z "$GPG_KEY_ID" ]] && command -v gpg >/dev/null 2>&1; then
    GPG_KEY_ID="$(gpg --list-secret-keys --with-colons 2>/dev/null | awk -F: '$1=="sec"{print $5; exit}' || true)"
fi

if [[ -n "$GPG_KEY_ID" ]]; then
    echo "Signing APT Release metadata with GPG key: $GPG_KEY_ID"
    gpg --batch --yes --pinentry-mode loopback --default-key "$GPG_KEY_ID" \
        --digest-algo SHA256 -abs \
        -o "$APT_DIR/dists/$SUITE/Release.gpg" \
        "$APT_DIR/dists/$SUITE/Release"

    gpg --batch --yes --pinentry-mode loopback --default-key "$GPG_KEY_ID" \
        --digest-algo SHA256 --clearsign \
        -o "$APT_DIR/dists/$SUITE/InRelease" \
        "$APT_DIR/dists/$SUITE/Release"

    gpg --batch --yes --export "$GPG_KEY_ID" > "$APT_DIR/fenestra-archive-keyring.gpg"
    gpg --batch --yes --armor --export "$GPG_KEY_ID" > "$APT_DIR/fenestra.asc"
else
    echo "Warning: No GPG secret key found; APT repository is unsigned." >&2
    if [[ -f "$ROOT_DIR/packages/fenestra-base/root/usr/share/keyrings/fenestra-archive-keyring.gpg" ]]; then
        cp -a "$ROOT_DIR/packages/fenestra-base/root/usr/share/keyrings/fenestra-archive-keyring.gpg" \
            "$APT_DIR/fenestra-archive-keyring.gpg"
    fi
fi

# Copy enrollment script & manifest for easy one-liner setup
cp -a "$ROOT_DIR/scripts/enroll-fenestra-updates.sh" "$PAGES_DIR/install.sh"
cp -a "$DIST_DIR/manifest.json" "$PAGES_DIR/manifest.json"
cp -a "$DIST_DIR/SHA256SUMS" "$PAGES_DIR/SHA256SUMS"
touch "$PAGES_DIR/.nojekyll"

cat > "$PAGES_DIR/index.html" <<HTML
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Fenestra OS Updates &amp; APT Repository</title>
  <style>
    body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; max-width: 760px; margin: 48px auto; padding: 0 20px; line-height: 1.6; color: #1b1b1b; }
    h1 { color: #0067c0; margin-bottom: 4px; }
    .badge { display: inline-block; background: #0067c0; color: #fff; border-radius: 999px; padding: 2px 12px; font-size: 13px; font-weight: 600; }
    pre { background: #f3f4f6; padding: 14px 16px; border-radius: 8px; overflow-x: auto; }
    a { color: #0067c0; }
  </style>
</head>
<body>
  <h1>Fenestra OS</h1>
  <p><span class="badge">Current Release: v${VERSION}</span> &nbsp; Ubuntu 24.04 LTS (Noble) base</p>
  <p>This GitHub Pages site hosts the official signed APT repository and update metadata for <strong>Fenestra OS</strong>.</p>
  <h2>Enroll an Existing Fenestra OS PC</h2>
  <pre><code>curl -fsSL ${PAGES_URL}/install.sh | sudo bash</code></pre>
  <h2>Links</h2>
  <ul>
    <li><a href="https://github.com/${GITHUB_REPO}">GitHub Repository</a></li>
    <li><a href="https://github.com/${GITHUB_REPO}/releases">Release Notes &amp; Downloads</a></li>
    <li><a href="./manifest.json">Latest Release Manifest (JSON)</a></li>
    <li><a href="./apt/fenestra-archive-keyring.gpg">APT Signing Key (.gpg)</a></li>
  </ul>
</body>
</html>
HTML

echo "Built GitHub Pages APT repository in ${PAGES_DIR}"
