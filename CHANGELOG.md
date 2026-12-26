# Changelog

All notable changes to **Fenestra OS** are documented here.
Each tagged release (`vX.Y.Z`) is built by GitHub Actions into signed Debian packages,
published to the GitHub Pages APT repository, and attached to a GitHub Release so
installed Fenestra OS systems receive updates automatically through **Fenestra Update**.

## [1.0.3] - 2026-12-25

### Added
- Initial Fenestra OS 1.0.3 baseline built on Ubuntu 24.04 LTS (Noble Numbat) with XFCE.
- `fenestra-base`: Fenestra OS branding (`/etc/fenestra-release`, `/etc/os-release`, GRUB branding, wallpaper & logos), Snap-free APT pinning (`no-snapd.pref`), native Mozilla APT pinning (`mozilla.pref`), and GitHub Pages APT repository configuration.
- `fenestra-desktop`: Windows-familiar XFCE desktop defaults (`/etc/xdg/xdg-fenestra`), LightDM GTK greeter configuration (Fluent theme/icons), and first-login session setup (`fenestra-session-setup`).
- `fenestra-updater`: **Fenestra Update** — Windows-Update-style GTK3 GUI, CLI (`fenestra-update`), Polkit privileged helper, and systemd background check timer delivering both Fenestra OS releases and Ubuntu security updates.
- Automated GitHub Actions CI and release workflow publishing signed APT metadata to GitHub Pages and `.deb` assets to GitHub Releases.
