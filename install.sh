#!/usr/bin/env bash
# Install, update or remove the Claude Usage GNOME Shell extension for this user.
#
#   ./install.sh              copy the extension into ~/.local/share and enable it,
#                             and claude-switch into ~/.local/bin
#   ./install.sh --uninstall  disable it and remove it again
#   ./install.sh --no-helper  extension only (skip the Clawd BLE helper)
#
# Besides the extension this installs the clawd-link helper (a systemd user
# service, venv in ~/.local/share/clawd-link/venv) unless --no-helper is given.
#
# Nothing needs root. GNOME Shell only reads extension code when it starts, so
# after a first install or an update, restart the shell once:
#   X11:      Alt+F2, type r, Enter
#   Wayland:  log out and back in
# Logs: journalctl --user -b -g "Claude Usage"   (or /usr/bin/gnome-shell)
set -euo pipefail

uuid="claude-usage@localhost"
src_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$uuid"
ext_dir="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$uuid"
# The system tools, not a conda/venv copy that cannot see the desktop's settings.
gsettings=/usr/bin/gsettings
gnome_extensions=/usr/bin/gnome-extensions

helper_src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/clawd-link"
helper_dir="${XDG_DATA_HOME:-$HOME/.local/share}/clawd-link"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
system_python=/usr/bin/python3

install_helper() {
    mkdir -p "$helper_dir" "$unit_dir"
    if [[ ! -x "$helper_dir/venv/bin/python" ]]; then
        # --without-pip: Ubuntu's python3-venv (ensurepip) is often missing;
        # the system pip installs into the venv instead.
        "$system_python" -m venv --without-pip "$helper_dir/venv"
    fi
    "$system_python" -m pip --python "$helper_dir/venv/bin/python" install -q \
        -r "$helper_src/requirements.txt"
    rm -rf "$helper_dir/clawd_link"
    cp -r "$helper_src/clawd_link" "$helper_dir/clawd_link"
    find "$helper_dir/clawd_link" -name __pycache__ -prune -exec rm -rf {} +
    install -m 644 "$helper_src/clawd_gatt.json" "$helper_dir/clawd_gatt.json"
    install -m 644 "$helper_src/clawd-link.service" "$unit_dir/clawd-link.service"
    systemctl --user daemon-reload
    systemctl --user enable --now clawd-link
    systemctl --user restart clawd-link   # pick up updated code
    echo "Installed clawd-link: $(systemctl --user is-active clawd-link)"
}

uninstall_helper() {
    systemctl --user disable --now clawd-link 2>/dev/null || true
    rm -f "$unit_dir/clawd-link.service"
    systemctl --user daemon-reload 2>/dev/null || true
    rm -rf "$helper_dir"
    echo "Removed clawd-link."
}

enabled_list() { "$gsettings" get org.gnome.shell enabled-extensions; }

no_helper=0
for arg in "$@"; do [[ "$arg" == "--no-helper" ]] && no_helper=1; done

if [[ "${1:-}" == "--uninstall" ]]; then
    [[ $no_helper -eq 1 ]] || uninstall_helper
    "$gnome_extensions" disable "$uuid" 2>/dev/null || true
    rm -rf "$ext_dir"
    rm -f "$HOME/.local/bin/claude-switch"
    echo "Removed $uuid (it disappears from the top bar at the next shell restart if still shown)."
    exit 0
fi

mkdir -p "$ext_dir"
install -m 644 "$src_dir"/metadata.json "$src_dir"/extension.js "$src_dir"/usage.js "$src_dir"/clawd.js \
    "$src_dir"/stylesheet.css "$src_dir"/clawd.svg "$ext_dir/"
# The account switcher behind the card's Account menu; also usable from a terminal.
install -D -m 755 "$src_dir"/../claude-switch "$HOME/.local/bin/claude-switch"

if "$gnome_extensions" enable "$uuid" 2>/dev/null; then
    echo "Installed and enabled $uuid."
else
    # The running shell has not seen the extension yet: put it on the enabled
    # list so it loads at the next shell start.
    current="$(enabled_list)"
    if [[ "$current" != *"'$uuid'"* ]]; then
        if [[ "$current" == "@as []" ]]; then
            "$gsettings" set org.gnome.shell enabled-extensions "['$uuid']"
        else
            "$gsettings" set org.gnome.shell enabled-extensions "${current%]}, '$uuid']"
        fi
    fi
    echo "Installed $uuid; it loads at the next shell start."
fi
if [[ $no_helper -eq 0 ]]; then
    install_helper
fi
echo "Restart GNOME Shell to load new code: Alt+F2, r, Enter (X11) or log out and in (Wayland)."
