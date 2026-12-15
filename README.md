# kbdlight

Backlight animation manager for Apple MacBooks running Linux: a GTK4 app, a
systemd user service, and a Noctalia bar plugin.

## The hardware limit

The backlight is one white LED strip behind the keys, exposed by `applesmc` as a
single dimmable channel:

```
/sys/class/leds/smc::kbd_backlight   # 0-255
```

There are no addressable per-key LEDs, so "waves" and per-key reactive effects
are physically impossible. Everything here animates the strip as a whole.
Per-key RGB needs an external USB board (OpenRGB or vendor software).

## Effects

| Effect   | What it does                                             |
| -------- | -------------------------------------------------------- |
| off      | Backlight off                                            |
| steady   | Fixed brightness at the ceiling                          |
| breathe  | Smooth sine fade between floor and ceiling               |
| pulse    | Double heartbeat thump                                   |
| swell    | Slow ramp up, sharp drop                                 |
| strobe   | Square wave on/off                                       |
| flicker  | Random candle-like flicker                               |
| reactive | Lights up on keypress, decays back to the floor          |

`reactive` reads key events from `/dev/input/event*` and needs read access to
the keyboard. `install.sh` installs a udev rule that grants the active session
user access (no group change, no re-login). Without it the effect just sits at
the floor.

**Speed** stretches the cyclic effects (breathe, pulse, swell, strobe, flicker).
**Reactive fade** (`fade`, 0.1–5 s) is how long the glow takes to fall back to
the floor once the hold expires, independent of Speed. **Reactive hold**
(`delay`, 0–5 s) is how long the glow stays at full brightness after the last
keypress before the fade starts. **Key sensitivity** (`gain`) is how hard one
keystroke drives the heat.

## Brightness keys

With **Brightness keys control animation** on, F5/F6 step the animation ceiling
by 5% instead of fighting the animation, and the new value is saved. Note that
`systemd-logind` still handles those keys on its own, so the raw LED blips for a
frame before the animation takes over again.

## Install

```bash
git clone https://github.com/Baustinlynch/kbdlight.git
cd kbdlight
./install.sh
```

Installs the app to `~/.local/bin`, the service to `~/.config/systemd/user`,
the Noctalia plugin to `~/.local/share/noctalia/plugins/kbdlight`, enables both,
and adds a desktop entry. The udev rules need sudo; if the password prompt is
unavailable it prints the exact commands instead.

## Use

- **GUI:** "Keyboard Backlight" in the app menu, or `~/.local/bin/kbdlight`.
- **Bar:** the *Keyboard Backlight* Noctalia widget.
  Left click opens the settings panel, right click starts/stops the service,
  scroll nudges the ceiling by 5%.
- **CLI:**
  ```bash
  kbdlight --effect reactive
  kbdlight --set speed=1.5 max=60
  kbdlight --get effect
  kbdlight --json
  kbdlight --status
  ```

Settings live in `~/.config/kbdlight/config.json`. The service watches the file
and applies changes within half a second, which is what lets the panel, the GUI
and the CLI all edit the same state.

## Noctalia plugin

`noctalia-plugin/` is plugin `brenden/kbdlight` with two entries:

- `brenden/kbdlight:widget` — bar widget (glyph + ceiling, tooltip with state)
- `brenden/kbdlight:panel` — settings panel (effect, speed, ceiling, floor,
  sensitivity, fade, hold, brightness keys, service toggle, key-access warning)

Remote control:

```bash
noctalia msg panel-toggle brenden/kbdlight:panel
noctalia msg plugin brenden/kbdlight:widget all effect=pulse
noctalia msg plugin brenden/kbdlight:widget all play
noctalia msg plugin brenden/kbdlight:panel all speed=1.7
```

Lint the plugin offline with `noctalia plugins lint noctalia-plugin`.

## Files

```
~/.local/bin/kbdlight                        app + daemon
~/.config/systemd/user/kbdlight.service      background service
~/.local/share/applications/kbdlight.desktop menu entry
~/.local/share/noctalia/plugins/kbdlight/    Noctalia plugin
~/.config/kbdlight/config.json               settings
/etc/udev/rules.d/90-kbdlight.rules          optional, fast LED writes
/etc/udev/rules.d/60-kbdlight-input.rules    optional, key reader access
```

## Uninstall

```bash
systemctl --user disable --now kbdlight
rm -f ~/.local/bin/kbdlight ~/.config/systemd/user/kbdlight.service \
      ~/.local/share/applications/kbdlight.desktop
rm -rf ~/.config/kbdlight ~/.local/share/doc/kbdlight \
       ~/.local/share/noctalia/plugins/kbdlight
noctalia msg plugins disable brenden/kbdlight
sudo rm -f /etc/udev/rules.d/90-kbdlight*.rules
```

Then remove `"kbdlight"` from `bar.default.start` and the `[widget.kbdlight]`
block in Noctalia's `settings.toml`.
