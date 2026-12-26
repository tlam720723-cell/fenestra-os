# Fenestra OS

**Fenestra OS** is a custom, Windows-familiar Linux distribution built on **Ubuntu 24.04 LTS (Noble Numbat)** and **XFCE**, designed to be developed with Antigravity and updated continuously through **Fenestra Update** — a Windows-Update-style updater backed by **GitHub Pages (signed APT)** and **GitHub Releases**.

---

## How Updates Work (Mimicking Windows Update)

Instead of pushing multi-gigabyte disk images for every change, Fenestra OS separates the **Ubuntu 24.04 LTS base** from the **Fenestra OS customization & software layer**:

```
Develop in Antigravity  ──▶  Bump VERSION & tag v1.0.4  ──▶  GitHub Actions CI/CD
                                                                  │
                    ┌─────────────────────────────────────────────┴────────────────────────────────┐
                    ▼                                                                              ▼
       Signed APT Repository (GitHub Pages)                                           GitHub Release (v1.0.4)
       https://tlam720723-cell.github.io/fenestra-os/apt                              .deb + SHA256SUMS + Release Notes
                    │                                                                              │
                    └──────────────────────────▶  Fenestra Update (on PCs)  ◀──────────────────────┘
                                                  • Background systemd timer checks every 6h
                                                  • Desktop notification when updates arrive
                                                  • GTK3 GUI: release notes, one-click install,
                                                    update history, and Restart Required prompt
```

## Repository Structure

| Path | Description |
| --- | --- |
| `VERSION` | Single source of truth for the Fenestra OS version (e.g. `1.0.3`). |
| `CHANGELOG.md` | Release notes automatically displayed in GitHub Releases and **Fenestra Update**. |
| `packages/fenestra-base/` | OS identity (`/etc/fenestra-release`, `/etc/os-release`, `/etc/issue`), branding SVGs, GRUB drop-in, `no-snapd` & Mozilla APT pins, and the GitHub Pages APT repo config + signing keyring. |
| `packages/fenestra-desktop/` | Windows-like XFCE panel/Whisker Menu/window defaults (`/etc/xdg/xdg-fenestra`), LightDM greeter config, and `fenestra-session-setup`. |
| `packages/fenestra-updater/` | **Fenestra Update** — GTK3 GUI (`fenestra-update-gui`), CLI (`fenestra-update`), Polkit privileged helper (`fenestra-update-helper`), and systemd timer (`fenestra-update-check.timer`). |
| `manifests/packages-1.0.3.txt` | Package snapshot of the Fenestra OS 1.0.3 baseline. |
| `scripts/` | Build scripts (`build-debs.sh`, `build-apt-repo.sh`), enrollment script (`enroll-fenestra-updates.sh`), and Fluent theme installer (`install-fluent-themes.sh`). |
| `.github/workflows/` | `ci.yml` (PR/push validation) and `release.yml` (tag → signed APT repo on GitHub Pages + GitHub Release). |

---

## Enroll an Existing Fenestra OS PC

Once the first release (`v1.0.3`) has deployed to GitHub Pages, enroll any existing Fenestra OS 1.0.3 machine with:

```bash
curl -fsSL https://tlam720723-cell.github.io/fenestra-os/install.sh | sudo bash
```

After enrolling:
- Open **Fenestra Update** from the Start Menu (or run `fenestra-update-gui`).
- Or use the CLI:
  ```bash
  fenestra-update check          # Check GitHub Releases & APT status
  fenestra-update check --refresh # Refresh APT cache & check
  fenestra-update install        # Install Fenestra OS + Ubuntu security updates
  fenestra-update history        # View past installed updates
  ```

---

## Developing & Shipping a New OS Update

1. Make your changes to Fenestra OS configs, default packages (`packages/fenestra-desktop/DEBIAN/control.in`), branding, or the updater.
2. Bump `VERSION` (for example, `1.0.3` → `1.0.4`) and add a `## [1.0.4]` section to `CHANGELOG.md`.
3. Validate locally:
   ```bash
   ./scripts/build-debs.sh
   ```
4. Commit, push to `main`, and push a matching release tag:
   ```bash
   git tag v1.0.4
   git push origin main --tags
   ```
5. GitHub Actions automatically builds the `.deb` packages, signs the APT repository with your GPG key (`APT_GPG_PRIVATE_KEY` secret), deploys GitHub Pages, and creates the `v1.0.4` GitHub Release.
6. Enrolled Fenestra OS PCs detect the update automatically via `fenestra-update-check.timer` (or immediately when clicking **Check for updates** in **Fenestra Update**).
