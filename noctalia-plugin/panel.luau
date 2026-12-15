--!nonstrict
-- Keyboard backlight settings panel. Writes kbdlight's config.json directly;
-- the systemd service hot-reloads it, so changes show up within half a second.

local CONFIG = noctalia.expandPath("~/.config/kbdlight/config.json")
local BIN = noctalia.expandPath("~/.local/bin/kbdlight")

local EFFECTS = { "off", "steady", "breathe", "pulse", "swell", "strobe", "flicker", "reactive" }
local LABELS = { "Off", "Steady", "Breathe", "Pulse", "Swell", "Strobe", "Flicker", "Reactive" }

local cfg = {
    effect = "breathe",
    speed = 1.0,
    max = 80,
    min = 5,
    gain = 1.0,
    fade = 1.0,
    delay = 0.0,
    brightness_keys = true,
    enabled = true,
}

local keyNote = nil -- nil = still checking, true = ready, false = no access

local function readNumber(raw, key, fallback)
    local value = raw:match('"' .. key .. '"%s*:%s*([%-%d%.]+)')
    return tonumber(value) or fallback
end

local function readString(raw, key, fallback)
    return raw:match('"' .. key .. '"%s*:%s*"([^"]*)"') or fallback
end

local function readBool(raw, key, fallback)
    local value = raw:match('"' .. key .. '"%s*:%s*(%a+)')
    if value == nil then
        return fallback
    end
    return value == "true"
end

local function load()
    local raw = noctalia.readFile(CONFIG)
    if raw == nil then
        return
    end
    cfg.effect = readString(raw, "effect", cfg.effect)
    cfg.speed = readNumber(raw, "speed", cfg.speed)
    cfg.max = math.floor(readNumber(raw, "max", cfg.max))
    cfg.min = math.floor(readNumber(raw, "min", cfg.min))
    cfg.gain = readNumber(raw, "gain", cfg.gain)
    cfg.fade = readNumber(raw, "fade", cfg.fade)
    cfg.delay = readNumber(raw, "delay", cfg.delay)
    cfg.brightness_keys = readBool(raw, "brightness_keys", cfg.brightness_keys)
    cfg.enabled = readBool(raw, "enabled", cfg.enabled)
end

local function persist()
    local body = string.format(
        '{\n  "effect": "%s",\n  "speed": %.2f,\n  "max": %d,\n  "min": %d,\n  "gain": %.2f,\n  "fade": %.2f,\n  "delay": %.2f,\n  "brightness_keys": %s,\n  "enabled": %s\n}\n',
        cfg.effect, cfg.speed, cfg.max, cfg.min, cfg.gain, cfg.fade, cfg.delay,
        tostring(cfg.brightness_keys), tostring(cfg.enabled)
    )
    noctalia.writeFile(CONFIG, body)
end

local function effectIndex()
    for index, name in ipairs(EFFECTS) do
        if name == cfg.effect then
            return index - 1
        end
    end
    return 2
end

local function section(title, control)
    return ui.column({ gap = 6 }, {
        ui.label({ text = title, fontSize = 11, color = "on_surface_variant" }),
        control,
    })
end

local function render()
    local rows = {
        ui.row({ align = "center", justify = "space_between", gap = 8 }, {
            ui.label({ text = "Keyboard backlight", fontSize = 16, fontWeight = "bold", color = "primary", flexGrow = 1 }),
            ui.button({ text = "Close", variant = "ghost", controlSize = "sm", onClick = "onCloseClicked" }),
        }),
    }

    table.insert(rows, section("Effect", ui.select({
        options = LABELS,
        selectedIndex = effectIndex(),
        onChange = "onEffect",
    })))

    table.insert(rows, section(string.format("Speed  %.1fx", cfg.speed), ui.slider({
        min = 0.2, max = 3.0, step = 0.1, value = cfg.speed, onChange = "onSpeed",
    })))

    table.insert(rows, section("Ceiling  " .. cfg.max .. "%", ui.slider({
        min = 10, max = 100, step = 1, value = cfg.max, onChange = "onMax",
    })))

    table.insert(rows, section("Floor  " .. cfg.min .. "%", ui.slider({
        min = 0, max = 100, step = 1, value = cfg.min, onChange = "onMin",
    })))

    table.insert(rows, section(string.format("Key sensitivity  %.1fx", cfg.gain), ui.slider({
        min = 0.2, max = 3.0, step = 0.1, value = cfg.gain, onChange = "onGain",
    })))

    table.insert(rows, section(string.format("Reactive fade  %.1fs", cfg.fade), ui.slider({
        min = 0.1, max = 5.0, step = 0.1, value = cfg.fade, onChange = "onFade",
    })))

    table.insert(rows, section(string.format("Reactive hold  %.1fs", cfg.delay), ui.slider({
        min = 0.0, max = 5.0, step = 0.1, value = cfg.delay, onChange = "onDelay",
    })))

    table.insert(rows, ui.row({ align = "center", justify = "space_between", gap = 12 }, {
        ui.column({ gap = 2, flexGrow = 1 }, {
            ui.label({ text = "Brightness keys drive the animation" }),
            ui.label({ text = "F5 / F6 step the ceiling instead of the raw LED", fontSize = 11, color = "on_surface_variant" }),
        }),
        ui.toggle({ checked = cfg.brightness_keys, onChange = "onKeys" }),
    }))

    table.insert(rows, ui.row({ align = "center", justify = "space_between", gap = 12 }, {
        ui.column({ gap = 2, flexGrow = 1 }, {
            ui.label({ text = "Animation service" }),
            ui.label({ text = "Runs kbdlight.service at login", fontSize = 11, color = "on_surface_variant" }),
        }),
        ui.toggle({ checked = cfg.enabled, onChange = "onService" }),
    }))

    if cfg.effect == "reactive" and keyNote == false then
        table.insert(rows, ui.row({ gap = 8, align = "center", fill = "error/0.15", radius = 8, padding = 8 }, {
            ui.glyph({ name = "alert-triangle", size = 14, color = "error" }),
            ui.label({
                text = "No access to /dev/input - run install.sh with sudo to enable the reactive effect.",
                fontSize = 11,
                color = "error",
                flexGrow = 1,
                maxLines = 2,
            }),
        }))
    end

    table.insert(rows, ui.separator({ spacing = 4 }))

    table.insert(rows, ui.row({ gap = 8 }, {
        ui.button({ text = "Open app", glyph = "app-window", variant = "secondary", onClick = "onOpenApp" }),
        ui.button({ text = "Restart", glyph = "rotate", variant = "ghost", onClick = "onRestart" }),
        ui.button({ text = "Reload", glyph = "refresh", variant = "ghost", onClick = "onReload" }),
    }))

    panel.render(ui.column({ gap = 14, padding = 18, fill = "surface", radius = 12 }, rows))
end

local function commit()
    persist()
    render()
end

function onOpen()
    load()
    render()
    noctalia.runAsync({ BIN, "--status" }, function(result)
        keyNote = result.stdout:find("keys:%s+no access") == nil
        render()
    end)
end

function onReload()
    load()
    render()
end

function onCloseClicked()
    panel.close()
end

function onEffect(index)
    cfg.effect = EFFECTS[(tonumber(index) or 0) + 1] or cfg.effect
    commit()
    noctalia.runAsync({ "systemctl", "--user", "start", "kbdlight.service" })
end

function onSpeed(value)
    cfg.speed = tonumber(value) or cfg.speed
    commit()
end

function onMax(value)
    cfg.max = math.floor(tonumber(value) or cfg.max)
    commit()
end

function onMin(value)
    cfg.min = math.floor(tonumber(value) or cfg.min)
    commit()
end

function onGain(value)
    cfg.gain = tonumber(value) or cfg.gain
    commit()
end

function onFade(value)
    cfg.fade = tonumber(value) or cfg.fade
    commit()
end

function onDelay(value)
    cfg.delay = tonumber(value) or cfg.delay
    commit()
end

function onKeys(value)
    cfg.brightness_keys = value == "true"
    commit()
end

function onService(value)
    cfg.enabled = value == "true"
    persist()
    if cfg.enabled then
        noctalia.runAsync({ "systemctl", "--user", "enable", "--now", "kbdlight.service" })
    else
        noctalia.runAsync({ "systemctl", "--user", "disable", "--now", "kbdlight.service" })
    end
    render()
end

function onOpenApp()
    noctalia.runAsync({ BIN })
end

function onRestart()
    noctalia.runAsync({ "systemctl", "--user", "restart", "kbdlight.service" })
    noctalia.notify("Keyboard backlight", "Service restarted")
end

-- Remote control while the panel is open:
--   noctalia msg plugin brenden/kbdlight:panel all speed=1.7
function onIpc(event)
    local key, value = (event or ""):match("^([%a_]+)=(.+)$")
    if key == nil then
        return
    end
    local num = tonumber(value)
    if key == "effect" then
        cfg.effect = value
    elseif key == "speed" and num ~= nil then
        cfg.speed = num
    elseif key == "max" and num ~= nil then
        cfg.max = math.floor(num)
    elseif key == "min" and num ~= nil then
        cfg.min = math.floor(num)
    elseif key == "gain" and num ~= nil then
        cfg.gain = num
    elseif key == "fade" and num ~= nil then
        cfg.fade = num
    elseif key == "delay" and num ~= nil then
        cfg.delay = num
    elseif key == "brightness_keys" then
        cfg.brightness_keys = value == "true"
    elseif key == "service" then
        cfg.enabled = value == "true"
    end
    commit()
end
