"""Core update engine for Fenestra Update.

Supports:
- Reading current Fenestra OS version from /etc/fenestra-release or /etc/os-release
- Checking GitHub Releases for new Fenestra OS versions and release notes
- Inspecting upgradable Fenestra OS and Ubuntu APT packages
- Detecting reboot-required state
- Recording and reading persistent update history
- Installing updates via APT (GitHub Pages signed APT repo) or verified GitHub Release .deb fallback
"""

from __future__ import annotations

import configparser
import dataclasses
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

CONFIG_PATH = Path("/etc/fenestra/updater.conf")
FENESTRA_RELEASE_PATH = Path("/etc/fenestra-release")
OS_RELEASE_PATH = Path("/etc/os-release")
APT_SOURCE_PATH = Path("/etc/apt/sources.list.d/fenestra.sources")
STATE_DIR = Path("/var/lib/fenestra-updater")
STATUS_FILE = STATE_DIR / "status.json"
LOG_DIR = Path("/var/log/fenestra-updater")
HISTORY_FILE = LOG_DIR / "history.json"
REBOOT_FLAG = Path("/var/run/reboot-required")
REBOOT_PKGS = Path("/var/run/reboot-required.pkgs")

DEFAULT_REPO = "tlam720723-cell/fenestra-os"
DEFAULT_APT_URL = "https://tlam720723-cell.github.io/fenestra-os/apt"


@dataclasses.dataclass
class UpdaterConfig:
    github_repo: str = DEFAULT_REPO
    channel: str = "stable"
    apt_url: str = DEFAULT_APT_URL
    include_system_updates: bool = True
    auto_check: bool = True
    notify_on_updates: bool = True
    github_token: str = ""


@dataclasses.dataclass
class PackageUpdate:
    name: str
    current_version: str
    new_version: str
    origin: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class ReleaseInfo:
    version: str
    tag: str
    name: str
    body: str
    html_url: str
    published_at: str
    assets: list[dict] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def load_config(path: Path = CONFIG_PATH) -> UpdaterConfig:
    cfg = UpdaterConfig()
    if not path.is_file():
        return cfg
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except configparser.Error:
        return cfg
    if "updater" not in parser:
        return cfg
    sec = parser["updater"]
    cfg.github_repo = sec.get("github_repo", cfg.github_repo).strip() or DEFAULT_REPO
    cfg.channel = sec.get("channel", cfg.channel).strip().lower() or "stable"
    cfg.apt_url = sec.get("apt_url", cfg.apt_url).strip() or DEFAULT_APT_URL
    cfg.include_system_updates = sec.getboolean(
        "include_system_updates", fallback=cfg.include_system_updates
    )
    cfg.auto_check = sec.getboolean("auto_check", fallback=cfg.auto_check)
    cfg.notify_on_updates = sec.getboolean(
        "notify_on_updates", fallback=cfg.notify_on_updates
    )
    cfg.github_token = sec.get("github_token", "").strip()
    return cfg


def parse_version(raw: str) -> tuple[int, ...]:
    """Parse a semantic version like 'v1.0.4' or '1.0.4-rc1' into a sortable integer tuple."""
    cleaned = raw.strip().lstrip("vV")
    match = re.match(r"^(\d+(?:\.\d+)*)", cleaned)
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(candidate: str, current: str) -> bool:
    c_parts = parse_version(candidate)
    cur_parts = parse_version(current)
    max_len = max(len(c_parts), len(cur_parts))
    c_pad = c_parts + (0,) * (max_len - len(c_parts))
    cur_pad = cur_parts + (0,) * (max_len - len(cur_parts))
    return c_pad > cur_pad


def _parse_kv_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def get_os_info() -> dict[str, str]:
    """Return current Fenestra OS version, base distro, and pretty name."""
    fen = _parse_kv_file(FENESTRA_RELEASE_PATH)
    osr = _parse_kv_file(OS_RELEASE_PATH)

    version = fen.get("FENESTRA_VERSION", "")
    if not version:
        pretty = osr.get("PRETTY_NAME", "")
        m = re.search(r"Fenestra OS\s+([0-9]+(?:\.[0-9]+)*)", pretty)
        version = m.group(1) if m else "1.0.3"

    base = fen.get("FENESTRA_BASE") or f"Ubuntu {osr.get('VERSION', '24.04 LTS')}"
    pretty_name = osr.get("PRETTY_NAME") or f"Fenestra OS {version} (Ubuntu 24.04 base)"
    channel = fen.get("FENESTRA_CHANNEL") or "stable"

    return {
        "name": fen.get("FENESTRA_NAME", "Fenestra OS"),
        "version": version,
        "base": base,
        "pretty_name": pretty_name,
        "channel": channel,
    }


def is_reboot_required() -> tuple[bool, list[str]]:
    if not REBOOT_FLAG.exists():
        return False, []
    pkgs: list[str] = []
    if REBOOT_PKGS.is_file():
        pkgs = [
            line.strip()
            for line in REBOOT_PKGS.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip()
        ]
    return True, pkgs


def fetch_latest_github_release(
    config: Optional[UpdaterConfig] = None, timeout: int = 12
) -> tuple[Optional[ReleaseInfo], Optional[str]]:
    """Query GitHub Releases API for the latest Fenestra OS release."""
    cfg = config or load_config()
    if cfg.channel == "beta":
        url = f"https://api.github.com/repos/{cfg.github_repo}/releases?per_page=10"
    else:
        url = f"https://api.github.com/repos/{cfg.github_repo}/releases/latest"

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"Fenestra-Update/{get_os_info()['version']}",
    }
    if cfg.github_token:
        headers["Authorization"] = f"Bearer {cfg.github_token}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, None  # Repository has no published releases yet
        return None, f"GitHub API returned HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, f"Unable to reach GitHub: {exc}"
    except json.JSONDecodeError:
        return None, "Invalid JSON received from GitHub API"

    if isinstance(payload, list):
        rel = next((r for r in payload if not r.get("draft")), None)
        if not rel:
            return None, None
    else:
        rel = payload

    tag = str(rel.get("tag_name", "")).strip()
    version = tag.lstrip("vV")
    assets = [
        {
            "name": a.get("name", ""),
            "browser_download_url": a.get("browser_download_url", ""),
            "size": a.get("size", 0),
        }
        for a in rel.get("assets", [])
    ]
    return (
        ReleaseInfo(
            version=version,
            tag=tag,
            name=rel.get("name") or f"Fenestra OS {version}",
            body=rel.get("body") or "",
            html_url=rel.get("html_url") or f"https://github.com/{cfg.github_repo}/releases",
            published_at=rel.get("published_at") or "",
            assets=assets,
        ),
        None,
    )


def list_upgradable_apt_packages() -> tuple[list[PackageUpdate], list[PackageUpdate]]:
    """Inspect APT for upgradable packages, split into (fenestra_updates, system_updates)."""
    fenestra: list[PackageUpdate] = []
    system: list[PackageUpdate] = []

    if not shutil.which("apt"):
        return fenestra, system

    env = os.environ.copy()
    env["LC_ALL"] = "C"
    proc = subprocess.run(
        ["apt", "list", "--upgradable"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        return fenestra, system

    # Format: pkg/suite new_ver arch [upgradable from: old_ver]
    pattern = re.compile(
        r"^([^/\s]+)/(\S+)\s+(\S+)\s+\S+\s+\[upgradable from:\s+([^\]]+)\]"
    )
    for line in proc.stdout.splitlines():
        m = pattern.match(line.strip())
        if not m:
            continue
        pkg, suite, new_ver, old_ver = m.groups()
        item = PackageUpdate(
            name=pkg,
            current_version=old_ver.strip(),
            new_version=new_ver.strip(),
            origin=suite.strip(),
        )
        if pkg.startswith("fenestra-"):
            fenestra.append(item)
        else:
            system.append(item)

    fenestra.sort(key=lambda p: p.name)
    system.sort(key=lambda p: p.name)
    return fenestra, system


def refresh_apt_cache(
    log_cb: Optional[Callable[[str], None]] = None,
) -> tuple[bool, str]:
    """Run apt-get update (requires root)."""
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    cmd = ["apt-get", "update"]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    lines: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        clean = line.rstrip()
        lines.append(clean)
        if log_cb:
            log_cb(clean)
    rc = proc.wait()
    return rc == 0, "\n".join(lines[-20:])


def check_updates(
    refresh_apt: bool = False,
    config: Optional[UpdaterConfig] = None,
    log_cb: Optional[Callable[[str], None]] = None,
) -> dict:
    """Perform a full check against GitHub Releases and APT, returning a status dict."""
    cfg = config or load_config()
    os_info = get_os_info()
    apt_refresh_error: Optional[str] = None

    if refresh_apt:
        if os.geteuid() == 0:
            ok, msg = refresh_apt_cache(log_cb=log_cb)
            if not ok:
                apt_refresh_error = msg
        else:
            apt_refresh_error = "APT refresh requires root privileges"

    latest_release, github_error = fetch_latest_github_release(cfg)
    fenestra_pkgs, system_pkgs = list_upgradable_apt_packages()
    if not cfg.include_system_updates:
        system_pkgs = []

    os_update_available = bool(
        latest_release and is_newer_version(latest_release.version, os_info["version"])
    )
    reboot_needed, reboot_pkgs = is_reboot_required()
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(
        timespec="seconds"
    )

    status = {
        "checked_at": now_iso,
        "os": os_info,
        "apt_configured": APT_SOURCE_PATH.is_file(),
        "github_repo": cfg.github_repo,
        "channel": cfg.channel,
        "latest_release": latest_release.to_dict() if latest_release else None,
        "os_update_available": os_update_available,
        "fenestra_updates": [p.to_dict() for p in fenestra_pkgs],
        "system_updates": [p.to_dict() for p in system_pkgs],
        "total_updates": len(fenestra_pkgs) + len(system_pkgs),
        "has_updates": os_update_available or bool(fenestra_pkgs) or bool(system_pkgs),
        "reboot_required": reboot_needed,
        "reboot_packages": reboot_pkgs,
        "github_error": github_error,
        "apt_refresh_error": apt_refresh_error,
    }

    if os.geteuid() == 0:
        save_status(status)
    return status


def save_status(status: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
        tmp.replace(STATUS_FILE)
    except OSError:
        pass


def load_cached_status() -> Optional[dict]:
    if not STATUS_FILE.is_file():
        return None
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_history() -> list[dict]:
    if not HISTORY_FILE.is_file():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def append_history(entry: dict) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        history = load_history()
        history.insert(0, entry)
        history = history[:100]
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
        tmp.replace(HISTORY_FILE)
    except OSError:
        pass


def _stream_cmd(
    cmd: list[str],
    log_cb: Optional[Callable[[str], None]] = None,
    env: Optional[dict[str, str]] = None,
) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        if log_cb:
            log_cb(line.rstrip())
    return proc.wait()


def _verify_sha256(file_path: Path, expected_hex: str) -> bool:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_hex.lower()


def install_from_github_release(
    release: ReleaseInfo,
    config: UpdaterConfig,
    log_cb: Optional[Callable[[str], None]] = None,
) -> bool:
    """Download .deb assets from a GitHub Release, verify SHA256SUMS, and install via APT."""
    deb_assets = [a for a in release.assets if a["name"].endswith(".deb")]
    sums_asset = next((a for a in release.assets if a["name"] == "SHA256SUMS"), None)
    if not deb_assets:
        if log_cb:
            log_cb("No .deb packages attached to this GitHub release.")
        return False
    if not sums_asset:
        if log_cb:
            log_cb("Refusing to install GitHub release without SHA256SUMS checksum file.")
        return False

    headers = {"User-Agent": f"Fenestra-Update/{get_os_info()['version']}"}
    if config.github_token:
        headers["Authorization"] = f"Bearer {config.github_token}"

    with tempfile.TemporaryDirectory(prefix="fenestra-release-") as tmpdir:
        tmp = Path(tmpdir)
        sums_path = tmp / "SHA256SUMS"
        if log_cb:
            log_cb(f"Downloading SHA256SUMS for Fenestra OS {release.version}...")
        req = urllib.request.Request(sums_asset["browser_download_url"], headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            sums_path.write_bytes(resp.read())

        expected_hashes: dict[str, str] = {}
        for line in sums_path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2:
                expected_hashes[Path(parts[1]).name] = parts[0]

        downloaded_debs: list[str] = []
        for asset in deb_assets:
            name = Path(asset["name"]).name
            if name not in expected_hashes:
                if log_cb:
                    log_cb(f"Checksum missing for {name}; aborting.")
                return False
            dest = tmp / name
            if log_cb:
                log_cb(f"Downloading {name}...")
            req = urllib.request.Request(asset["browser_download_url"], headers=headers)
            with urllib.request.urlopen(req, timeout=120) as resp:
                dest.write_bytes(resp.read())
            if not _verify_sha256(dest, expected_hashes[name]):
                if log_cb:
                    log_cb(f"SHA-256 verification FAILED for {name}; aborting.")
                return False
            if log_cb:
                log_cb(f"Verified SHA-256 for {name}")
            downloaded_debs.append(str(dest))

        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        cmd = [
            "apt-get",
            "install",
            "-y",
            "-o",
            "Dpkg::Options::=--force-confdef",
            "-o",
            "Dpkg::Options::=--force-confold",
            *downloaded_debs,
        ]
        if log_cb:
            log_cb(f"Installing Fenestra OS {release.version} packages...")
        return _stream_cmd(cmd, log_cb=log_cb, env=env) == 0


def install_updates(
    mode: str = "all",
    log_cb: Optional[Callable[[str], None]] = None,
) -> bool:
    """Install updates (requires root). mode: 'all' | 'fenestra' | 'release'."""
    if os.geteuid() != 0:
        if log_cb:
            log_cb("Error: installing updates requires root privileges.")
        return False

    cfg = load_config()
    before_os = get_os_info()
    before_fen, before_sys = list_upgradable_apt_packages()

    if log_cb:
        log_cb("Refreshing package lists...")
    ok, _ = refresh_apt_cache(log_cb=log_cb)
    if not ok and log_cb:
        log_cb("Warning: apt-get update reported errors; continuing carefully...")

    fen_pkgs, sys_pkgs = list_upgradable_apt_packages()
    latest_release, _ = fetch_latest_github_release(cfg)
    release_newer = bool(
        latest_release and is_newer_version(latest_release.version, before_os["version"])
    )

    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    success = True
    installed_names: list[str] = []

    if mode == "release" or (release_newer and not fen_pkgs and latest_release):
        assert latest_release is not None
        success = install_from_github_release(latest_release, cfg, log_cb=log_cb)
        if success:
            installed_names.append(f"Fenestra OS {latest_release.version}")

    if success and mode in ("all", "fenestra"):
        if mode == "fenestra":
            targets = [p.name for p in fen_pkgs]
            if targets:
                if log_cb:
                    log_cb(f"Upgrading Fenestra OS packages: {', '.join(targets)}")
                rc = _stream_cmd(
                    [
                        "apt-get",
                        "install",
                        "-y",
                        "--only-upgrade",
                        "-o",
                        "Dpkg::Options::=--force-confdef",
                        "-o",
                        "Dpkg::Options::=--force-confold",
                        *targets,
                    ],
                    log_cb=log_cb,
                    env=env,
                )
                success = rc == 0
                if success:
                    installed_names.extend(targets)
        else:
            if fen_pkgs or sys_pkgs:
                if log_cb:
                    log_cb(
                        f"Installing {len(fen_pkgs)} Fenestra OS and {len(sys_pkgs)} system update(s)..."
                    )
                rc = _stream_cmd(
                    [
                        "apt-get",
                        "upgrade",
                        "-y",
                        "--with-new-pkgs",
                        "-o",
                        "Dpkg::Options::=--force-confdef",
                        "-o",
                        "Dpkg::Options::=--force-confold",
                    ],
                    log_cb=log_cb,
                    env=env,
                )
                success = rc == 0
                if success:
                    installed_names.extend([p.name for p in fen_pkgs + sys_pkgs])
            elif not installed_names and log_cb:
                log_cb("System is already up to date.")

    after_os = get_os_info()
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(
        timespec="seconds"
    )
    summary = (
        f"Updated to Fenestra OS {after_os['version']}"
        if after_os["version"] != before_os["version"]
        else (
            f"Installed {len(installed_names)} package update(s)"
            if installed_names
            else "Checked and verified system is up to date"
        )
    )
    append_history(
        {
            "timestamp": now_iso,
            "mode": mode,
            "status": "succeeded" if success else "failed",
            "from_version": before_os["version"],
            "to_version": after_os["version"],
            "packages_count": len(installed_names) or len(before_fen) + len(before_sys),
            "packages": installed_names[:50],
            "summary": summary,
        }
    )

    # Refresh cached status after install
    check_updates(refresh_apt=False, config=cfg)
    return success


def notify_desktop_users(title: str, body: str) -> None:
    """Send a best-effort desktop notification to active logged-in graphical sessions."""
    if not shutil.which("notify-send") or not shutil.which("loginctl"):
        return
    proc = subprocess.run(
        ["loginctl", "list-sessions", "--no-legend"],
        capture_output=True,
        text=True,
        check=False,
    )
    seen_uids: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        uid, user = parts[1], parts[2]
        if uid in seen_uids or not uid.isdigit() or int(uid) < 1000:
            continue
        bus_path = Path(f"/run/user/{uid}/bus")
        if not bus_path.exists():
            continue
        seen_uids.add(uid)
        subprocess.run(
            [
                "sudo",
                "-u",
                user,
                f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus_path}",
                "notify-send",
                "-a",
                "Fenestra Update",
                "-i",
                "fenestra-logo",
                title,
                body,
            ],
            check=False,
        )
