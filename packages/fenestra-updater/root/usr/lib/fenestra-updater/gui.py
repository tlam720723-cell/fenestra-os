"""Fenestra Update GTK3 GUI — Windows-Update-style experience for Fenestra OS."""

from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

import core  # noqa: E402

HELPER_BIN = "/usr/bin/fenestra-update-helper"
LOGO_PATH = Path("/usr/share/fenestra/logo.svg")

CSS = b"""
window.fenestra-update {
    background-color: @theme_bg_color;
}
.hero-card {
    background-color: @theme_base_color;
    border: 1px solid alpha(@theme_fg_color, 0.12);
    border-radius: 10px;
    padding: 20px;
}
.section-card {
    background-color: @theme_base_color;
    border: 1px solid alpha(@theme_fg_color, 0.10);
    border-radius: 8px;
    padding: 14px 16px;
}
.hero-title {
    font-size: 20px;
    font-weight: 700;
}
.hero-subtitle {
    font-size: 13px;
    opacity: 0.78;
}
.section-heading {
    font-size: 14px;
    font-weight: 700;
}
.muted-label {
    font-size: 12px;
    opacity: 0.72;
}
.badge-fenestra {
    background-color: #0067c0;
    color: #ffffff;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
.badge-ok {
    background-color: #107c10;
    color: #ffffff;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
.badge-warn {
    background-color: #c50f1f;
    color: #ffffff;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
button.primary-action {
    background-image: none;
    background-color: #0067c0;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 9px 18px;
    font-weight: 600;
}
button.primary-action:hover {
    background-color: #1975c5;
}
button.primary-action:disabled {
    opacity: 0.55;
}
textview.log-view {
    font-family: monospace;
    font-size: 11px;
}
"""


def _format_timestamp(iso_str: str) -> str:
    if not iso_str:
        return "Never"
    try:
        dt = datetime.datetime.fromisoformat(iso_str)
        return dt.strftime("%b %d, %Y at %I:%M %p")
    except ValueError:
        return iso_str


class FenestraUpdateWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application) -> None:
        super().__init__(application=app, title="Fenestra Update")
        self.set_default_size(780, 620)
        self.set_border_width(0)
        self.get_style_context().add_class("fenestra-update")

        if LOGO_PATH.is_file():
            try:
                self.set_icon_from_file(str(LOGO_PATH))
            except GLib.Error:
                pass

        self.busy = False
        self.status: Optional[dict] = None
        self._pulse_id: Optional[int] = None

        self._apply_css()
        self._build_ui()

        # Load cached status immediately, then run a background check
        cached = core.load_cached_status()
        if cached:
            self._render_status(cached)
        self._refresh_history()
        self.on_check_clicked(None, refresh_apt=False)

    def _apply_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = Gdk.Screen.get_default()
        if screen:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.set_margin_top(18)
        root.set_margin_bottom(18)
        root.set_margin_start(22)
        root.set_margin_end(22)
        self.add(root)

        # Header row
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        if LOGO_PATH.is_file():
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(LOGO_PATH), 34, 34, True)
                header.pack_start(Gtk.Image.new_from_pixbuf(pix), False, False, 0)
            except GLib.Error:
                pass

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_lbl = Gtk.Label(label="Fenestra Update")
        title_lbl.set_xalign(0)
        title_lbl.get_style_context().add_class("hero-title")
        self.os_subtitle_lbl = Gtk.Label(label=core.get_os_info()["pretty_name"])
        self.os_subtitle_lbl.set_xalign(0)
        self.os_subtitle_lbl.get_style_context().add_class("hero-subtitle")
        title_box.pack_start(title_lbl, False, False, 0)
        title_box.pack_start(self.os_subtitle_lbl, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        self.switcher = Gtk.StackSwitcher()
        header.pack_end(self.switcher, False, False, 0)
        root.pack_start(header, False, False, 0)

        # Hero Status Card (Windows Update style)
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        hero.get_style_context().add_class("hero-card")

        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.status_icon = Gtk.Image.new_from_icon_name("emblem-default", Gtk.IconSize.DIALOG)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(36, 36)

        icon_stack_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        icon_stack_box.pack_start(self.status_icon, False, False, 0)
        icon_stack_box.pack_start(self.spinner, False, False, 0)
        hero_top.pack_start(icon_stack_box, False, False, 0)

        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.hero_headline = Gtk.Label(label="Checking for updates...")
        self.hero_headline.set_xalign(0)
        self.hero_headline.get_style_context().add_class("hero-title")
        self.hero_detail = Gtk.Label(label="Contacting GitHub and package repositories")
        self.hero_detail.set_xalign(0)
        self.hero_detail.set_line_wrap(True)
        self.hero_detail.get_style_context().add_class("hero-subtitle")
        hero_text.pack_start(self.hero_headline, False, False, 0)
        hero_text.pack_start(self.hero_detail, False, False, 0)
        hero_top.pack_start(hero_text, True, True, 0)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.secondary_btn = Gtk.Button(label="Check for updates")
        self.secondary_btn.connect("clicked", lambda b: self.on_check_clicked(b, refresh_apt=True))
        self.primary_btn = Gtk.Button(label="Check for updates")
        self.primary_btn.get_style_context().add_class("primary-action")
        self.primary_btn.connect("clicked", self.on_primary_clicked)
        btn_box.pack_start(self.secondary_btn, False, False, 0)
        btn_box.pack_start(self.primary_btn, False, False, 0)
        hero_top.pack_end(btn_box, False, False, 0)

        hero.pack_start(hero_top, False, False, 0)

        # Progress bar + collapsible live console log
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_show_text(True)
        self.progress_bar.set_no_show_all(True)
        hero.pack_start(self.progress_bar, False, False, 0)

        self.log_expander = Gtk.Expander(label="View update progress log")
        self.log_expander.set_no_show_all(True)
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(130)
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.get_style_context().add_class("log-view")
        self.log_buf = self.log_view.get_buffer()
        log_scroll.add(self.log_view)
        self.log_expander.add(log_scroll)
        hero.pack_start(self.log_expander, False, False, 0)

        root.pack_start(hero, False, False, 0)

        # Main tabbed stack
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.switcher.set_stack(self.stack)

        self.stack.add_titled(self._build_updates_tab(), "updates", "Updates")
        self.stack.add_titled(self._build_history_tab(), "history", "Update history")
        self.stack.add_titled(self._build_settings_tab(), "settings", "Settings")
        root.pack_start(self.stack, True, True, 0)

    def _build_updates_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.updates_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.add(self.updates_box)
        return scroll

    def _build_history_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.history_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.add(self.history_box)
        return scroll

    def _build_settings_tab(self) -> Gtk.Widget:
        cfg = core.load_config()
        os_info = core.get_os_info()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.get_style_context().add_class("section-card")

        heading = Gtk.Label(label="Fenestra Update Delivery Settings")
        heading.set_xalign(0)
        heading.get_style_context().add_class("section-heading")
        card.pack_start(heading, False, False, 0)

        grid = Gtk.Grid(column_spacing=18, row_spacing=8)
        rows = [
            ("OS Version", f"Fenestra OS {os_info['version']}"),
            ("Base System", os_info["base"]),
            ("Update Channel", cfg.channel),
            ("GitHub Repository", cfg.github_repo),
            ("Signed APT Source", cfg.apt_url),
            (
                "APT Repo Enrolled",
                "Yes (/etc/apt/sources.list.d/fenestra.sources)"
                if core.APT_SOURCE_PATH.is_file()
                else "Not yet (GitHub Releases fallback active)",
            ),
            ("Config File", str(core.CONFIG_PATH)),
        ]
        for idx, (k, v) in enumerate(rows):
            kl = Gtk.Label(label=k)
            kl.set_xalign(0)
            kl.get_style_context().add_class("muted-label")
            vl = Gtk.Label(label=v)
            vl.set_xalign(0)
            vl.set_selectable(True)
            grid.attach(kl, 0, idx, 1, 1)
            grid.attach(vl, 1, idx, 1, 1)

        card.pack_start(grid, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        open_gh = Gtk.Button(label="View Releases on GitHub")
        open_gh.connect(
            "clicked",
            lambda _b: subprocess.Popen(
                ["xdg-open", f"https://github.com/{cfg.github_repo}/releases"]
            ),
        )
        actions.pack_start(open_gh, False, False, 0)
        card.pack_start(actions, False, False, 4)

        box.pack_start(card, False, False, 0)
        return box

    def _set_busy(self, busy: bool, headline: str = "", detail: str = "") -> None:
        self.busy = busy
        self.primary_btn.set_sensitive(not busy)
        self.secondary_btn.set_sensitive(not busy)
        if busy:
            self.status_icon.hide()
            self.spinner.show()
            self.spinner.start()
            if headline:
                self.hero_headline.set_text(headline)
            if detail:
                self.hero_detail.set_text(detail)
            self.progress_bar.show()
            self.progress_bar.set_text(headline or "Working...")
            if self._pulse_id is None:
                self._pulse_id = GLib.timeout_add(120, self._pulse_progress)
        else:
            self.spinner.stop()
            self.spinner.hide()
            self.status_icon.show()
            if self._pulse_id is not None:
                GLib.source_remove(self._pulse_id)
                self._pulse_id = None
            self.progress_bar.hide()

    def _pulse_progress(self) -> bool:
        if not self.busy:
            return False
        self.progress_bar.pulse()
        return True

    def _append_log(self, line: str) -> None:
        end_iter = self.log_buf.get_end_iter()
        self.log_buf.insert(end_iter, line + "\n")
        mark = self.log_buf.create_mark(None, self.log_buf.get_end_iter(), False)
        self.log_view.scroll_to_mark(mark, 0.0, True, 0.0, 1.0)

    def _clear_box(self, box: Gtk.Box) -> None:
        for child in list(box.get_children()):
            box.remove(child)

    def _render_status(self, status: dict) -> None:
        self.status = status
        os_info = status.get("os", core.get_os_info())
        self.os_subtitle_lbl.set_text(os_info.get("pretty_name", f"Fenestra OS {os_info.get('version', '')}"))

        checked = _format_timestamp(status.get("checked_at", ""))
        reboot_req = bool(status.get("reboot_required"))
        has_updates = bool(status.get("has_updates"))
        os_upd = bool(status.get("os_update_available"))
        fen_pkgs = status.get("fenestra_updates", [])
        sys_pkgs = status.get("system_updates", [])
        latest_rel = status.get("latest_release")

        if reboot_req and not has_updates:
            self.status_icon.set_from_icon_name("system-reboot", Gtk.IconSize.DIALOG)
            self.hero_headline.set_text("Restart required")
            self.hero_detail.set_text(
                f"Updates were installed and require a restart to finish. Last checked: {checked}"
            )
            self.primary_btn.set_label("Restart now")
            self.secondary_btn.show()
        elif has_updates:
            self.status_icon.set_from_icon_name("software-update-available", Gtk.IconSize.DIALOG)
            self.hero_headline.set_text("Updates are available")
            parts = []
            if os_upd and latest_rel:
                parts.append(f"Fenestra OS {latest_rel['version']}")
            if fen_pkgs:
                parts.append(f"{len(fen_pkgs)} Fenestra package(s)")
            if sys_pkgs:
                parts.append(f"{len(sys_pkgs)} Ubuntu security/system update(s)")
            self.hero_detail.set_text(f"{' • '.join(parts)}\nLast checked: {checked}")
            self.primary_btn.set_label("Download & install")
            self.secondary_btn.show()
        else:
            self.status_icon.set_from_icon_name("emblem-default", Gtk.IconSize.DIALOG)
            self.hero_headline.set_text("You're up to date")
            err = status.get("github_error")
            if err:
                self.hero_detail.set_text(f"Last checked: {checked}  ({err})")
            else:
                self.hero_detail.set_text(f"Last checked: {checked}")
            self.primary_btn.set_label("Check for updates")
            self.secondary_btn.hide()

        # Render Updates tab cards
        self._clear_box(self.updates_box)

        if os_upd and latest_rel:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("section-card")

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=latest_rel.get("name") or f"Fenestra OS {latest_rel['version']}")
            lbl.set_xalign(0)
            lbl.get_style_context().add_class("section-heading")
            badge = Gtk.Label(label=f"v{latest_rel['version']}")
            badge.get_style_context().add_class("badge-fenestra")
            top.pack_start(lbl, True, True, 0)
            top.pack_end(badge, False, False, 0)
            card.pack_start(top, False, False, 0)

            notes = (latest_rel.get("body") or "New Fenestra OS release available on GitHub.").strip()
            notes_lbl = Gtk.Label(label=notes)
            notes_lbl.set_xalign(0)
            notes_lbl.set_line_wrap(True)
            notes_lbl.set_selectable(True)
            card.pack_start(notes_lbl, False, False, 0)
            self.updates_box.pack_start(card, False, False, 0)

        if fen_pkgs:
            self.updates_box.pack_start(
                self._make_pkg_card("Fenestra OS Updates", fen_pkgs, badge_class="badge-fenestra"),
                False,
                False,
                0,
            )

        if sys_pkgs:
            self.updates_box.pack_start(
                self._make_pkg_card("Ubuntu Security & System Updates", sys_pkgs, badge_class="badge-ok"),
                False,
                False,
                0,
            )

        if not (os_upd or fen_pkgs or sys_pkgs):
            empty_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            empty_card.get_style_context().add_class("section-card")
            t = Gtk.Label(label="No pending updates")
            t.set_xalign(0)
            t.get_style_context().add_class("section-heading")
            s = Gtk.Label(
                label=(
                    f"Your PC is running Fenestra OS {os_info.get('version', '')} with all latest "
                    "Fenestra OS and Ubuntu security updates."
                )
            )
            s.set_xalign(0)
            s.set_line_wrap(True)
            s.get_style_context().add_class("muted-label")
            empty_card.pack_start(t, False, False, 0)
            empty_card.pack_start(s, False, False, 0)
            self.updates_box.pack_start(empty_card, False, False, 0)

        self.updates_box.show_all()

    def _make_pkg_card(self, title: str, pkgs: list[dict], badge_class: str) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("section-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=title)
        lbl.set_xalign(0)
        lbl.get_style_context().add_class("section-heading")
        badge = Gtk.Label(label=f"{len(pkgs)} available")
        badge.get_style_context().add_class(badge_class)
        top.pack_start(lbl, True, True, 0)
        top.pack_end(badge, False, False, 0)
        card.pack_start(top, False, False, 0)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        for pkg in pkgs[:40]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.set_margin_top(4)
            row.set_margin_bottom(4)
            name_lbl = Gtk.Label(label=pkg["name"])
            name_lbl.set_xalign(0)
            name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            ver_lbl = Gtk.Label(label=f"{pkg['current_version']}  →  {pkg['new_version']}")
            ver_lbl.set_xalign(1)
            ver_lbl.get_style_context().add_class("muted-label")
            row.pack_start(name_lbl, True, True, 0)
            row.pack_end(ver_lbl, False, False, 0)
            listbox.add(row)

        if len(pkgs) > 40:
            more = Gtk.Label(label=f"... and {len(pkgs) - 40} more packages")
            more.set_xalign(0)
            more.get_style_context().add_class("muted-label")
            listbox.add(more)

        card.pack_start(listbox, False, False, 0)
        return card

    def _refresh_history(self) -> None:
        self._clear_box(self.history_box)
        entries = core.load_history()
        if not entries:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class("section-card")
            lbl = Gtk.Label(label="No update history yet")
            lbl.set_xalign(0)
            lbl.get_style_context().add_class("section-heading")
            sub = Gtk.Label(label="Updates installed through Fenestra Update will appear here.")
            sub.set_xalign(0)
            sub.get_style_context().add_class("muted-label")
            card.pack_start(lbl, False, False, 0)
            card.pack_start(sub, False, False, 0)
            self.history_box.pack_start(card, False, False, 0)
        else:
            for item in entries:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                card.get_style_context().add_class("section-card")
                top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                title = Gtk.Label(label=item.get("summary", "System update"))
                title.set_xalign(0)
                title.get_style_context().add_class("section-heading")
                ok = item.get("status") == "succeeded"
                badge = Gtk.Label(label="Succeeded" if ok else "Failed")
                badge.get_style_context().add_class("badge-ok" if ok else "badge-warn")
                top.pack_start(title, True, True, 0)
                top.pack_end(badge, False, False, 0)
                card.pack_start(top, False, False, 0)

                meta = (
                    f"{_format_timestamp(item.get('timestamp', ''))}  •  "
                    f"Fenestra OS {item.get('from_version', '?')} → {item.get('to_version', '?')}"
                )
                sub = Gtk.Label(label=meta)
                sub.set_xalign(0)
                sub.get_style_context().add_class("muted-label")
                card.pack_start(sub, False, False, 0)
                self.history_box.pack_start(card, False, False, 0)
        self.history_box.show_all()

    def _run_helper(self, args: list[str], headline: str, detail: str, show_log: bool) -> None:
        if self.busy:
            return
        self._set_busy(True, headline=headline, detail=detail)
        if show_log:
            self.log_buf.set_text("")
            self.log_expander.show()
            self.log_expander.set_expanded(True)

        def worker() -> None:
            cmd = (
                [HELPER_BIN, *args]
                if os.geteuid() == 0
                else ["pkexec", HELPER_BIN, *args]
            )
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                GLib.idle_add(self._append_log, line.rstrip())
            rc = proc.wait()
            status = core.check_updates(refresh_apt=False)
            GLib.idle_add(self._on_helper_done, rc, status)

        threading.Thread(target=worker, daemon=True).start()

    def _on_helper_done(self, rc: int, status: dict) -> None:
        self._set_busy(False)
        self._render_status(status)
        self._refresh_history()
        if rc != 0 and rc != 126:  # 126 = user cancelled pkexec prompt
            self._append_log(f"Helper exited with status {rc}.")
            self.log_expander.show()

    def on_check_clicked(self, _btn: Optional[Gtk.Button], refresh_apt: bool = True) -> None:
        if self.busy:
            return
        if refresh_apt and Path(HELPER_BIN).exists():
            self._run_helper(
                ["refresh"],
                headline="Checking for updates...",
                detail="Refreshing APT repositories and checking GitHub Releases",
                show_log=False,
            )
            return

        self._set_busy(
            True,
            headline="Checking for updates...",
            detail="Querying GitHub Releases and local package state",
        )

        def worker() -> None:
            status = core.check_updates(refresh_apt=False)
            GLib.idle_add(self._on_check_done, status)

        threading.Thread(target=worker, daemon=True).start()

    def _on_check_done(self, status: dict) -> None:
        self._set_busy(False)
        self._render_status(status)
        self._refresh_history()

    def on_primary_clicked(self, _btn: Gtk.Button) -> None:
        if not self.status:
            self.on_check_clicked(None, refresh_apt=True)
            return

        if self.status.get("reboot_required") and not self.status.get("has_updates"):
            self._confirm_restart()
            return

        if self.status.get("has_updates"):
            self._run_helper(
                ["install-all"],
                headline="Downloading & installing updates...",
                detail="Please wait while Fenestra OS and system updates are installed",
                show_log=True,
            )
            return

        self.on_check_clicked(None, refresh_apt=True)

    def _confirm_restart(self) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text="Restart your computer now?",
        )
        dialog.format_secondary_text(
            "Save any open work before restarting to finish applying Fenestra OS updates."
        )
        resp = dialog.run()
        dialog.destroy()
        if resp == Gtk.ResponseType.YES:
            if shutil.which("xfce4-session-logout"):
                subprocess.Popen(["xfce4-session-logout", "--reboot"])
            else:
                subprocess.Popen(["systemctl", "reboot"])


class FenestraUpdateApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id="org.fenestraos.Update")

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = FenestraUpdateWindow(self)
        win.show_all()
        win.present()


def main() -> int:
    app = FenestraUpdateApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
