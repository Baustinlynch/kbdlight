#!/usr/bin/env bash
# Install kbdlight (app + service) and its Noctalia plugin for the current user.
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
bindir="$HOME/.local/bin"
unitdir="$HOME/.config/systemd/user"
appdir="$HOME/.local/share/applications"
docdir="$HOME/.local/share/doc/kbdlight"
plugindir="${XDG_DATA_HOME:-$HOME/.local/share}/noctalia/plugins/kbdlight"

install -d "$bindir" "$unitdir" "$appdir" "$docdir"

install -m 755 "$here/kbdlight.py" "$bindir/kbdlight"
install -m 644 "$here/kbdlight.service" "$unitdir/kbdlight.service"
install -m 644 "$here/kbdlight.desktop" "$appdir/kbdlight.desktop"
install -m 644 "$here/README.md" "$docdir/README.md"

# The systemd user session's PATH does not include ~/.local/bin on Fedora, so
# menu launches need the absolute path.
sed -i "s|^Exec=kbdlight\$|Exec=$bindir/kbdlight|" "$appdir/kbdlight.desktop"

# Noctalia plugin (bar widget + settings panel)
if [[ -d "$here/noctalia-plugin" ]]; then
    install -d "$plugindir"
    install -m 644 "$here/noctalia-plugin/plugin.toml" "$plugindir/plugin.toml"
    install -m 644 "$here/noctalia-plugin/widget.luau" "$plugindir/widget.luau"
    install -m 644 "$here/noctalia-plugin/panel.luau" "$plugindir/panel.luau"
    if command -v noctalia >/dev/null 2>&1 && noctalia msg config-get bar.default.start >/dev/null 2>&1; then
        noctalia msg plugins enable brenden/kbdlight >/dev/null 2>&1 || true
        echo "Noctalia plugin installed; enable the 'Keyboard Backlight' widget from the bar settings."
    else
        echo "Noctalia plugin installed to $plugindir (noctalia not running, skipped enabling)."
    fi
fi

systemctl --user daemon-reload
systemctl --user enable --now kbdlight.service

# Udev rules: fast sysfs writes for the LED, read access for the key reader.
if [[ ${1:-} != --no-udev ]]; then
    if sudo -n true 2>/dev/null; then
        sudo install -m 644 "$here/90-kbdlight.rules" /etc/udev/rules.d/90-kbdlight.rules
        sudo install -m 644 "$here/60-kbdlight-input.rules" /etc/udev/rules.d/60-kbdlight-input.rules
        sudo udevadm control --reload
        sudo udevadm trigger --subsystem-match=leds
        sudo udevadm trigger --subsystem-match=input
        echo "udev rules installed (direct LED writes + keyboard read access)."
        systemctl --user restart kbdlight.service
    else
        echo
        echo "Skipped the udev rules (sudo needs a password). Run these once for"
        echo "fast writes and the reactive effect:"
        echo "  sudo install -m 644 $here/90-kbdlight.rules /etc/udev/rules.d/"
        echo "  sudo install -m 644 $here/60-kbdlight-input.rules /etc/udev/rules.d/"
        echo "  sudo udevadm control --reload"
        echo "  sudo udevadm trigger --subsystem-match=leds"
        echo "  sudo udevadm trigger --subsystem-match=input"
        echo "  systemctl --user restart kbdlight"
    fi
fi

echo
echo "Installed. Launch the GUI from your app menu ('Keyboard Backlight') or run: $bindir/kbdlight"
