--!nonstrict
-- Keyboard backlight bar widget.
--
--   Left click:  open the settings panel
--   Right click: start/stop the animation service
--   Scroll:      nudge the animation ceiling by 5%
--
-- Reads and writes kbdlight's own config, so the GTK app, the service and this
-- widget always agree.

local CONFIG = noctalia.expandPath("~/.config/kbdlight/config.json")
local BIN = noctalia.expandPath("~/.local/bin/kbdlight")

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

local function render()
    local glyph = "keyboard"
    local text = cfg.max .. "%"
    if cfg.effect == "off" then
        glyph = "keyboard-off"
        text = "off"
    elseif cfg.effect == "reactive" then
        glyph = "keyboard-show"
        text = "keys"
    elseif not cfg.enabled then
        glyph = "keyboard-off"
        text = "hold"
    end
    barWidget.setGlyph(glyph)
    barWidget.setText(text)
    barWidget.setTooltip({
        { "Effect", cfg.effect },
        { "Speed", string.format("%.1fx", cfg.speed) },
        { "Fade", string.format("%.1fs", cfg.fade) },
        { "Hold", string.format("%.1fs", cfg.delay) },
        { "Ceiling", cfg.max .. "%  (floor " .. cfg.min .. "%)" },
        { "Service", cfg.enabled and "enabled" or "disabled" },
        { "Brightness keys", cfg.brightness_keys and "animation" or "ignored" },
    })
end

local function setEnabled(enabled)
    cfg.enabled = enabled
    persist()
    if enabled then
        noctalia.runAsync({ "systemctl", "--user", "enable", "--now", "kbdlight.service" })
    else
        noctalia.runAsync({ "systemctl", "--user", "disable", "--now", "kbdlight.service" })
    end
    render()
end

function update()
    load()
    render()
end

function onClick()
    noctalia.togglePanel("brenden/kbdlight:panel")
end

function onRightClick()
    setEnabled(not cfg.enabled)
end

function onScroll(axis, steps, startsGesture)
    if axis ~= "vertical" then
        return
    end
    cfg.max = math.max(10, math.min(100, cfg.max + (steps < 0 and 5 or -5)))
    persist()
    noctalia.runAsync({ "systemctl", "--user", "start", "kbdlight.service" })
    render()
    noctalia.osd.show("keyboard", cfg.max .. "%", { progress = cfg.max / 100 })
end

function onIpc(event)
    if event == "refresh" then
        load()
        render()
    elseif event == "play" then
        setEnabled(true)
    elseif event == "stop" then
        setEnabled(false)
    elseif event == "settings" then
        noctalia.togglePanel("brenden/kbdlight:panel")
    elseif event ~= nil and event ~= "" then
        -- allow `noctalia msg plugin brenden/kbdlight:widget all effect=pulse`
        local key, value = event:match("^([%a_]+)=(.+)$")
        if key ~= nil then
            noctalia.runAsync({ BIN, "--set", key .. "=" .. value })
            load()
            render()
        end
    end
end

update()
