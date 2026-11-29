-- SplaReplay independent OBS-side watchdog. No video processing or network I/O.
-- The heartbeat is data, never Lua code. This script does not start streaming.
local obs = obslua
local cfg = {path = "", live = "", replay = "", media = "", overlay = "SplaReplay 墨汁转场",
    audio = {}, audio_text = "", timeout = 3, hard_limit = 600}
local current = nil
local state, reason, last_session, last_generation = "idle", "等待回放助手", "", 0
local last_state_revision = 0
local cancelled = {}
local cancelled_order = {}
local latest = {}
local revisions = {}
local retired = {}
local accepted_session = nil
local api_ok = false
local hotkey_id = nil
local loaded = false
local internal_switch = false
local MAX_BYTES, MAX_AUDIO, ARM_SECONDS, MEDIA_GRACE, TRANSITION_LIMIT = 16384, 16, 2, 3, 3
local managed_error, managed_payload, managed_revision = "", nil, ""
local managed_next_poll = 0

-- OBS's UTF-8 file API preserves Chinese user and capture paths on Windows.
local fs = {remove = os.remove}
function fs.normalized(path)
    if jit and jit.os == "Windows" and type(path) == "string" then
        return (path:gsub("\\", "/"))
    end
    return path
end
function fs.absolute(path)
    return type(path) == "string" and (path:sub(1, 1) == "/" or path:match("^%a:/") ~= nil)
end
function fs.read(path, limit)
    local file = io.open(path, "rb")
    if not file then return nil end
    local value = file:read(limit + 1)
    file:close()
    return value
end
function fs.write(path, value)
    local file = io.open(path .. ".tmp", "wb")
    if not file then return end
    local ok = file:write(value)
    if file:close() and ok then os.rename(path .. ".tmp", path) end
end
function fs.size(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local size = file:seek("end")
    file:close()
    return size
end
if jit and jit.os == "Windows" then
    local ffi = require("ffi")
    ffi.cdef[[
        void *os_fopen(const char *, const char *);
        int64_t os_get_file_size(const char *);
        bool os_quick_write_utf8_file_safe(const char *, const char *, size_t, bool, const char *, const char *);
        int os_unlink(const char *);
        size_t fread(void *, size_t, size_t, void *);
        int fclose(void *);
    ]]
    local lib, crt = ffi.load("obs"), ffi.load("ucrtbase")
    function fs.read(path, limit)
        local file = lib.os_fopen(path, "rb")
        if file == nil then return nil end
        local buffer = ffi.new("uint8_t[?]", limit + 1)
        local size = crt.fread(buffer, 1, limit + 1, file)
        crt.fclose(file)
        return ffi.string(buffer, size)
    end
    function fs.write(path, value)
        lib.os_quick_write_utf8_file_safe(path, value, #value, false, "tmp", nil)
    end
    function fs.size(path) return tonumber(lib.os_get_file_size(path)) end
    function fs.remove(path) lib.os_unlink(path) end
end

local function managed()
    return type(splatreplay_managed_config_path) == "function"
end

local function mono()
    return tonumber(obs.os_gettime_ns()) / 1000000000
end

local function bounded_string(value, limit)
    return type(value) == "string" and #value > 0 and #value <= limit and not value:find("%z")
end

local function finite(value)
    return type(value) == "number" and value == value and value > -math.huge and value < math.huge
end

local function key(h)
    return h.session .. ":" .. tostring(h.generation)
end

local function remember(h)
    local k = key(h)
    if not cancelled[k] then
        cancelled[k] = true
        table.insert(cancelled_order, k)
        if #cancelled_order > 128 then cancelled[table.remove(cancelled_order, 1)] = nil end
    end
end

local function scene_name()
    local source = obs.obs_frontend_get_current_scene()
    if source == nil then return "" end
    local name = obs.obs_source_get_name(source)
    obs.obs_source_release(source)
    return name
end

local function exists(name, scene)
    local source = obs.obs_get_source_by_name(name)
    if source == nil then return false end
    local valid = not scene or obs.obs_scene_from_source(source) ~= nil
    obs.obs_source_release(source)
    return valid
end

-- Native scene transitions are private libobs Stingers. They never alter the
-- user's transition registry or scene overrides. The saved output transition
-- is restored after its real transition_stop signal, or immediately on abort.
local native_required = {"obs_source_create_private", "obs_get_output_source", "obs_set_output_source",
    "obs_transition_swap_begin", "obs_transition_swap_end", "obs_transition_start", "obs_transition_set",
    "obs_transition_force_stop",
    "obs_transition_get_time", "obs_source_get_signal_handler", "signal_handler_connect",
    "signal_handler_disconnect", "obs_source_media_play_pause", "obs_source_get_private_settings",
    "obs_frontend_get_transitions", "source_list_release", "obs_source_inc_showing", "obs_source_dec_showing"}
local function native_available()
    for _, name in ipairs(native_required) do
        if type(obs[name]) ~= "function" then return false end
    end
    return obs.OBS_TRANSITION_MODE_AUTO ~= nil
end
local native = {id = "", status = "idle", reason = "", prepared = nil, active = nil, cut = false}
local native_cancel
local function native_ack()
    if cfg.path == "" then return end
    local data = obs.obs_data_create()
    obs.obs_data_set_int(data, "schema", 1)
    obs.obs_data_set_string(data, "id", native.id)
    obs.obs_data_set_string(data, "session", native.session or "")
    obs.obs_data_set_int(data, "generation", native.generation or 0)
    obs.obs_data_set_string(data, "status", native.status)
    obs.obs_data_set_string(data, "reason", native.reason)
    obs.obs_data_set_string(data, "target_scene", native.target or "")
    obs.obs_data_set_bool(data, "cut", native.cut)
    local a = native.active
    if a then
        obs.obs_data_set_double(data, "progress", a.position or 0)
        obs.obs_data_set_double(data, "elapsed_ms", math.max(0, mono()-a.started)*1000)
        obs.obs_data_set_bool(data, "stopped", a.stopped)
        obs.obs_data_set_bool(data, "video_stopped", a.video_stopped)
        obs.obs_data_set_bool(data, "progressed", a.progressed)
        obs.obs_data_set_double(data, "remaining_ms", math.max(0, a.deadline-mono())*1000)
    end
    obs.obs_data_set_double(data, "updated_at", os.time())
    fs.write(cfg.path .. ".native.ack", obs.obs_data_get_json(data))
    obs.obs_data_release(data)
end
local function native_output_is(source)
    local output = obs.obs_get_output_source(0)
    -- SWIG may wrap the same C pointer in distinct Lua userdata objects.
    local same = false
    if output then
        if type(obs.obs_source_get_uuid) == "function" then
            same = obs.obs_source_get_uuid(output) == obs.obs_source_get_uuid(source)
        else same = obs.obs_source_get_name(output) == obs.obs_source_get_name(source) end
    end
    if output then obs.obs_source_release(output) end
    return same
end
local function native_release_media(p)
    if p and p.media then
        -- AUX showing only: this lets a hidden ffmpeg input decode/restart
        -- without putting it into the program's audio mix or scene graph.
        obs.obs_source_dec_showing(p.media)
        obs.obs_source_release(p.media)
        p.media = nil
    end
end
local function native_release_prepared()
    local p = native.prepared
    native.prepared = nil
    if p then
        native_release_media(p)
        obs.signal_handler_disconnect(p.handler, "transition_stop", p.callback)
        obs.signal_handler_disconnect(p.handler, "transition_video_stop", p.video_callback)
        obs.obs_source_release(p.source)
    end
end
local function native_restore_output(target)
    local a = native.active
    if not a then return end
    -- set() resets the A/B state but does not invoke the plugin's stop hook;
    -- force_stop() stops its private movie/audio before releasing output.
    if not a.stopped then obs.obs_transition_force_stop(a.source) end
    -- If a user/another controller already changed output 0, never take it back.
    if native_output_is(a.source) then
        if target then
            local source = obs.obs_get_source_by_name(target)
            if source then
                obs.obs_transition_set(a.source, source)
                obs.obs_source_release(source)
            end
        end
        obs.obs_transition_swap_begin(a.previous, a.source)
        obs.obs_set_output_source(0, a.previous)
        obs.obs_transition_swap_end(a.previous, a.source)
    end
    obs.obs_source_release(a.previous)
    native.active = nil
end
native_cancel = function(why, return_live)
    local a = native.active
    local prepared = native.prepared
    local frontend = scene_name()
    local ours = frontend == cfg.live or frontend == cfg.replay
    native_restore_output(return_live and ours and cfg.live or frontend)
    native_release_prepared()
    if a or prepared then native.status, native.reason = "cancelled", why or "已取消原生转场" end
    native_ack()
end

local function ready()
    return api_ok and managed_error == "" and fs.absolute(cfg.path)
        and bounded_string(cfg.live, 256) and bounded_string(cfg.replay, 256)
        and bounded_string(cfg.media, 256) and cfg.live ~= cfg.replay
        and exists(cfg.live, true) and exists(cfg.replay, true) and exists(cfg.media, false)
end

local function overlay_owned(source)
    if not source then return false end
    local settings = obs.obs_source_get_settings(source)
    local kind = obs.obs_source_get_unversioned_id(source)
    local owned = settings and obs.obs_data_get_bool(settings, "splatreplay_owned")
        and (kind == "ffmpeg_source" or kind == "browser_source")
    if settings then obs.obs_data_release(settings) end
    return owned
end

local function caption_owned(source)
    if not source or obs.obs_source_get_unversioned_id(source) ~= "image_source" then return false end
    local settings = obs.obs_source_get_settings(source)
    local owned = settings and obs.obs_data_get_bool(settings, "splatreplay_owned")
        and obs.obs_data_get_string(settings, "splatreplay_component") == "transition_caption_v1"
        and obs.obs_data_get_string(settings, "splatreplay_parent") == cfg.overlay
    if settings then obs.obs_data_release(settings) end
    return owned
end

local function waiting_entry_owned(source)
    if not source or obs.obs_source_get_unversioned_id(source) ~= "ffmpeg_source" then return false end
    local settings = obs.obs_source_get_settings(source)
    local owned = settings and obs.obs_data_get_bool(settings, "splatreplay_owned")
        and obs.obs_data_get_string(settings, "splatreplay_component") == "waiting_entrance_v1"
        and obs.obs_data_get_string(settings, "splatreplay_parent") == cfg.overlay
    if settings then obs.obs_data_release(settings) end
    return owned
end

local function auxiliary_audio_owned(source)
    if not source or obs.obs_source_get_unversioned_id(source) ~= "ffmpeg_source" then return false end
    local settings = obs.obs_source_get_settings(source)
    local owned = settings and obs.obs_data_get_bool(settings, "splatreplay_owned")
        and (obs.obs_data_get_string(settings, "splatreplay_component") == "transition_voice_v1"
            or obs.obs_data_get_string(settings, "splatreplay_component") == "waiting_audio_v1")
        and obs.obs_data_get_string(settings, "splatreplay_parent") == cfg.overlay
    if settings then obs.obs_data_release(settings) end
    return owned
end

-- Scene groups are created by libobs; websocket 5.x can operate on their
-- children but cannot create a group or put a newly created input inside one.
local function group_api()
    for _, name in ipairs({"obs_scene_add_group2", "obs_sceneitem_is_group", "obs_sceneitem_group_get_scene",
            "obs_sceneitem_group_add_item", "obs_sceneitem_group_ungroup2", "obs_sceneitem_get_private_settings",
            "obs_sceneitem_get_id", "obs_sceneitem_set_id", "obs_sceneitem_set_locked", "obs_sceneitem_remove",
            "obs_get_latest_input_type_id", "obs_source_get_uuid", "obs_frontend_streaming_active",
            "obs_frontend_recording_active"}) do
        if type(obs[name]) ~= "function" then return false end
    end
    return true
end

local function item_tag(item, set)
    local data = obs.obs_sceneitem_get_private_settings(item)
    if set then
        obs.obs_data_set_string(data, "splareplay_layout", set)
        if set == cfg.path then obs.obs_data_set_bool(data, "collapsed", true) end
    end
    local tag = obs.obs_data_get_string(data, "splareplay_layout")
    obs.obs_data_release(data)
    return tag
end

local function our_group(item)
    return type(obs.obs_sceneitem_is_group) == "function" and obs.obs_sceneitem_is_group(item)
        and type(obs.obs_sceneitem_get_private_settings) == "function" and item_tag(item) == cfg.path
end

local function groupable(input)
    if not input then return false end
    local name = obs.obs_source_get_name(input)
    if name == cfg.media or cfg.audio[name] then return false end
    if name == cfg.overlay then return overlay_owned(input) end
    if caption_owned(input) or waiting_entry_owned(input) or auxiliary_audio_owned(input) then return true end
    if obs.obs_source_get_unversioned_id(input) ~= "image_source" then return false end
    local data = obs.obs_source_get_settings(input)
    local component = obs.obs_data_get_string(data, "splatreplay_component")
    local ok = obs.obs_data_get_bool(data, "splatreplay_owned") and
        ((component == "replay_badge_v1" and name == cfg.overlay .. " · 回放角标")
        or (component == "replay_hold_frame_v1" and name == cfg.overlay .. " · 复盘定格")
        or ((component == "replay_badge_v1" or component == "replay_hold_frame_v1")
            and obs.obs_data_get_string(data, "splatreplay_parent") == cfg.overlay))
    obs.obs_data_release(data)
    return ok
end

local function scan_items(scene, visitor)
    local items = obs.obs_scene_enum_items(scene)
    if items then
        local ok, why = pcall(function()
            for _, item in ipairs(items) do visitor(item, obs.obs_sceneitem_get_source(item)) end
        end)
        obs.sceneitem_list_release(items)
        if not ok then error(why) end
    end
end

local function visit_layers(scene, visitor)
    scan_items(scene, function(item, input)
        if our_group(item) then
            local showing = obs.obs_sceneitem_visible(item)
            scan_items(obs.obs_sceneitem_group_get_scene(item),
                function(child, source) visitor(child, source, showing) end)
        else visitor(item, input, true) end
    end)
end

local function make_group(scene, title)
    local group = obs.obs_scene_add_group2(scene, title, true)
    if not group then error("OBS 无法创建转场分组") end
    item_tag(group, cfg.path)
    -- A transparent origin keeps auto-sized groups from translating smaller
    -- images (notably the corner bug) as sources load and unload.
    local data = obs.obs_data_create()
    obs.obs_data_set_int(data, "color", 0)
    obs.obs_data_set_int(data, "width", 2)
    obs.obs_data_set_int(data, "height", 2)
    local source = obs.obs_source_create(obs.obs_get_latest_input_type_id("color_source"), title .. " · 定位", data, nil)
    obs.obs_data_release(data)
    local anchor = source and obs.obs_scene_add(obs.obs_sceneitem_group_get_scene(group), source)
    if source then obs.obs_source_release(source) end
    if not anchor then
        obs.obs_sceneitem_remove(group)
        error("OBS 无法创建透明定位源")
    end
    item_tag(anchor, cfg.path .. "/anchor")
    obs.obs_sceneitem_set_locked(anchor, true)
    obs.obs_sceneitem_set_locked(group, true)
    return group
end

local function move_into(group, item)
    local inner = obs.obs_sceneitem_group_get_scene(group)
    local id = obs.obs_sceneitem_get_id(item)
    local highest, collision = id, false
    scan_items(inner, function(i)
        local other = obs.obs_sceneitem_get_id(i)
        highest, collision = math.max(highest, other), collision or other == id
    end)
    obs.obs_sceneitem_group_add_item(group, item)
    local moved = false
    scan_items(inner, function(child)
        -- The scripting bindings may wrap the same native pointer with a new
        -- userdata. Source UUID + original item id survives the move.
        if obs.obs_sceneitem_get_id(child) == id and
                obs.obs_source_get_uuid(obs.obs_sceneitem_get_source(child)) ==
                obs.obs_source_get_uuid(obs.obs_sceneitem_get_source(item)) then moved = true end
    end)
    if not moved then error("OBS 未将组件加入转场分组") end
    if collision then obs.obs_sceneitem_set_id(item, highest + 1) end
    return obs.obs_sceneitem_get_id(item)
end

local function layout_scene(scene, title, request, reply, field)
    local group = nil
    scan_items(scene, function(item) if our_group(item) then group = item end end)
    local action = obs.obs_data_get_string(request, "action")
    local idle = not current and not obs.obs_frontend_streaming_active() and not obs.obs_frontend_recording_active()
    if action == "prepare" and idle then
        local enabled = obs.obs_data_get_bool(request, "enabled")
        if enabled then
            scan_items(scene, function(item, input)
                if groupable(input) and obs.obs_sceneitem_visible(item) then
                    error("有转场组件仍在显示，收起后可整理分组")
                end
            end)
        end
        if enabled and not group then group = make_group(scene, title) end
        if group then
            local anchor, foreign = nil, false
            scan_items(obs.obs_sceneitem_group_get_scene(group), function(item, input)
                if item_tag(item) == cfg.path .. "/anchor" then anchor = item
                elseif not groupable(input) then foreign = true end
            end)
            if foreign then error("转场分组内有其他来源，请将自己的来源移出后再整理") end
            if not enabled then
                if anchor then obs.obs_sceneitem_remove(anchor) end
                obs.obs_sceneitem_group_ungroup2(group, true)
                group = nil
            else
                scan_items(scene, function(item, input)
                    if groupable(input) and not obs.obs_sceneitem_visible(item) then move_into(group, item) end
                end)
                -- A repeated wizard run may have brought the replay player to
                -- the front. Its picture must stay underneath the package.
                local top
                scan_items(scene, function(item) top = obs.obs_sceneitem_get_id(item) end)
                if top ~= obs.obs_sceneitem_get_id(group) then
                    obs.obs_sceneitem_set_order(group, obs.OBS_ORDER_MOVE_TOP)
                end
            end
        end
    elseif action == "add" then
        if not group or obs.obs_data_get_string(request, "group") ~= obs.obs_source_get_name(obs.obs_sceneitem_get_source(group))
            then error("转场分组已改变") end
        local id = obs.obs_data_get_int(request, "item")
        local source = obs.obs_data_get_string(request, "source")
        local moved = nil
        scan_items(scene, function(item, input)
            if obs.obs_sceneitem_get_id(item) == id and obs.obs_source_get_name(input) == source
                    and groupable(input) and not obs.obs_sceneitem_visible(item) then moved = move_into(group, item) end
        end)
        if not moved then error("只能收纳回放助手创建且已隐藏的转场组件") end
        obs.obs_data_set_int(reply, "item", moved)
    end
    if group then
        local source = obs.obs_sceneitem_get_source(group)
        obs.obs_data_set_string(reply, field, obs.obs_source_get_name(source))
        obs.obs_data_set_string(reply, field .. "_uuid", obs.obs_source_get_uuid(source))
    end
end

local last_layout_id = ""
local function layout_tick()
    if cfg.path == "" or not group_api() then return end
    local path = cfg.path .. ".layout"
    local raw = fs.read(path, 4096)
    if not raw or #raw > 4096 then return end
    local d = obs.obs_data_create_from_json(raw)
    if not d then return end
    local id, action = obs.obs_data_get_string(d, "id"), obs.obs_data_get_string(d, "action")
    if id == last_layout_id or #id ~= 32 or id:find("[^a-f0-9]") or math.abs(os.time()-obs.obs_data_get_double(d,"time")) > 2
        or obs.obs_data_get_string(d,"live") ~= cfg.live or obs.obs_data_get_string(d,"replay") ~= cfg.replay
        or obs.obs_data_get_string(d,"media") ~= cfg.media or obs.obs_data_get_string(d,"overlay") ~= cfg.overlay
        or (action ~= "add" and action ~= "prepare") then obs.obs_data_release(d); return end
    last_layout_id = id
    local reply = obs.obs_data_create()
    obs.obs_data_set_string(reply, "id", id)
    local parent = obs.obs_data_get_string(d, "parent")
    for _, spec in ipairs({{cfg.live, "SplaReplay · 游戏包装", "live_group"}, {cfg.replay, "SplaReplay · 回放包装", "replay_group"}}) do
        if action == "prepare" or parent == spec[1] then
            local source = obs.obs_get_source_by_name(spec[1])
            local scene = source and obs.obs_scene_from_source(source)
            local ok, why = pcall(function()
                if not scene then error("场景已不存在") end
                layout_scene(scene, spec[2], d, reply, spec[3])
            end)
            if source then obs.obs_source_release(source) end
            if not ok then obs.obs_data_set_string(reply, "error", tostring(why)); break end
        end
    end
    obs.obs_data_release(d)
    fs.write(path .. ".ack", obs.obs_data_get_json(reply))
    obs.obs_data_release(reply)
end

local function overlay_items(hide)
    local found = 0
    for _, name in ipairs({cfg.live, cfg.replay}) do
        local source = obs.obs_get_source_by_name(name)
        local scene = source and obs.obs_scene_from_source(source)
        local present = false
        if scene then
            visit_layers(scene, function(item, input)
                    if hide and caption_owned(input) then obs.obs_sceneitem_set_visible(item, false) end
                    if hide and (waiting_entry_owned(input) or auxiliary_audio_owned(input)) then
                        obs.obs_sceneitem_set_visible(item, false)
                        obs.obs_source_set_muted(input, true)
                        obs.obs_source_media_stop(input)
                    end
                    if input and obs.obs_source_get_name(input) == cfg.overlay and overlay_owned(input) then
                        present = true
                        if hide then obs.obs_sceneitem_set_visible(item, false) end
                    end
            end)
        end
        if source then obs.obs_source_release(source) end
        if present then found = found + 1 end
    end
    return bounded_string(cfg.overlay, 256) and cfg.overlay ~= cfg.media
        and cfg.overlay ~= cfg.live and cfg.overlay ~= cfg.replay and found == 2
end

local function cleanup_overlay()
    overlay_items(true)
    local source = obs.obs_get_source_by_name(cfg.overlay)
    if source then
        -- These audio changes are restricted to the project's marked source.
        -- Browser audio is routed through OBS; hiding alone does not silence it.
        if overlay_owned(source) then
            obs.obs_source_set_muted(source, true)
            if obs.obs_source_get_unversioned_id(source) == "ffmpeg_source" then
                obs.obs_source_media_stop(source)
            end
        end
        obs.obs_source_release(source)
    end
end

local function waiting_overlay_ready()
    local waiting_scene = current and current.waiting_live_audio and cfg.live or cfg.replay
    if scene_name() ~= waiting_scene then return false end
    local scene_source = obs.obs_get_source_by_name(waiting_scene)
    local scene = scene_source and obs.obs_scene_from_source(scene_source)
    local visible = false
    if scene then
        visit_layers(scene, function(item, input, parent_visible)
            if parent_visible and input and obs.obs_source_get_name(input) == cfg.overlay and overlay_owned(input)
                    and obs.obs_sceneitem_visible(item) then visible = true end
        end)
    end
    if scene_source then obs.obs_source_release(scene_source) end
    if not visible then return false end
    local source = obs.obs_get_source_by_name(cfg.overlay)
    if not source then return false end
    local kind = obs.obs_source_get_unversioned_id(source)
    local valid = kind == "browser_source"
    if kind == "ffmpeg_source" then
        local settings = obs.obs_source_get_settings(source)
        valid = obs.obs_source_media_get_state(source) == obs.OBS_MEDIA_STATE_PLAYING
            and settings and obs.obs_data_get_bool(settings, "looping")
        if settings then obs.obs_data_release(settings) end
    end
    obs.obs_source_release(source)
    return valid
end

local function scene_array()
    local array = obs.obs_data_array_create()
    for _, name in ipairs({cfg.live, cfg.replay}) do
        local item = obs.obs_data_create()
        obs.obs_data_set_string(item, "name", name)
        obs.obs_data_array_push_back(array, item)
        obs.obs_data_release(item)
    end
    return array
end

local function write_ack()
    if not api_ok or cfg.path == "" then return end
    local data = obs.obs_data_create()
    obs.obs_data_set_int(data, "schema", 3)
    obs.obs_data_set_int(data, "protocol", 3)
    local capabilities = obs.obs_data_create()
    for _, name in ipairs({"session_limit", "overlay_cleanup", "bounded_transition", "bounded_returning",
            "manual_review", "waiting_overlay", "transport_controls", "caption_cleanup", "waiting_entry_cleanup",
            "waiting_live_audio", "voice_cleanup"}) do
        obs.obs_data_set_bool(capabilities, name, true)
    end
    obs.obs_data_set_bool(capabilities, "native_scene_transition", native_available())
    obs.obs_data_set_bool(capabilities, "source_groups", group_api())
    obs.obs_data_set_bool(capabilities, "scene_loading", true)
    obs.obs_data_set_obj(data, "capabilities", capabilities)
    obs.obs_data_release(capabilities)
    obs.obs_data_set_double(data, "updated_at", os.time())
    obs.obs_data_set_bool(data, "ready", ready())
    obs.obs_data_set_string(data, "session", last_session)
    obs.obs_data_set_int(data, "generation", last_generation)
    obs.obs_data_set_int(data, "state_revision", last_state_revision)
    obs.obs_data_set_string(data, "state", state)
    obs.obs_data_set_string(data, "playback_state", current and current.playback_state or "idle")
    obs.obs_data_set_bool(data, "waiting_confirmed", current and current.playback_state == "review_waiting"
        and current.waiting_confirmed == true or false)
    obs.obs_data_set_string(data, "reason", reason)
    obs.obs_data_set_string(data, "live_scene", cfg.live)
    obs.obs_data_set_string(data, "replay_scene", cfg.replay)
    obs.obs_data_set_string(data, "media_input", cfg.media)
    obs.obs_data_set_string(data, "overlay_input", cfg.overlay)
    obs.obs_data_set_bool(data, "overlay_ready", overlay_items(false))
    local scenes = scene_array()
    obs.obs_data_set_array(data, "overlay_scenes", scenes)
    obs.obs_data_array_release(scenes)
    obs.obs_data_set_string(data, "audio_sources", cfg.audio_text)
    obs.obs_data_set_double(data, "heartbeat_timeout", cfg.timeout)
    obs.obs_data_set_double(data, "hard_limit", cfg.hard_limit)
    obs.obs_data_set_bool(data, "managed_config", managed())
    obs.obs_data_set_string(data, "managed_revision", managed_revision)
    obs.obs_data_set_string(data, "managed_error", managed_error)
    local payload = obs.obs_data_get_json(data)
    local path = cfg.path .. ".ack"
    fs.write(path, payload)
    obs.obs_data_release(data)
end

local function restore_audio(h)
    for _, audio in ipairs(h.audio) do
        local source = obs.obs_get_source_by_name(audio.name)
        if source then
            obs.obs_source_set_volume(source, audio.volume)
            obs.obs_source_set_muted(source, audio.mute)
            obs.obs_source_release(source)
        end
    end
end

local function release_media_reference()
    local source = obs.obs_get_source_by_name(cfg.media)
    if not source then return end
    local data = obs.obs_source_get_settings(source)
    local loaded = data and obs.obs_data_get_string(data, "splatreplay_loaded_path")
    if loaded and loaded ~= "" and obs.obs_data_get_string(data, "local_file") == loaded then
        local patch = obs.obs_data_create()
        obs.obs_data_set_string(patch, "local_file", "")
        obs.obs_data_set_string(patch, "splatreplay_loaded_path", "")
        obs.obs_source_update(source, patch)
        obs.obs_data_release(patch)
    end
    if data then obs.obs_data_release(data) end
    obs.obs_source_release(source)
end

local function finish(new_state, why, change_scene)
    local h = current
    if h == nil then return end
    -- Revoke the generation before any OBS callbacks can re-enter this script.
    current = nil
    remember(h)
    last_session, last_generation = h.session, h.generation
    last_state_revision = h.state_revision
    state, reason = new_state, why
    local was_native = native.active ~= nil
    native_cancel(why, change_scene)
    cleanup_overlay()
    local scene = scene_name()
    local still_ours = scene == cfg.replay
    local returning_live = scene == cfg.live and (h.playback_state == "returning"
        or h.waiting_live_audio and (h.playback_state == "review_waiting" or h.playback_state == "review_seeking"))
    local loading_live = scene == cfg.live and (was_native or h.playback_state == "scene_loading")
    if change_scene and (still_ours or returning_live or loading_live) then
        local media = obs.obs_get_source_by_name(cfg.media)
        if media then obs.obs_source_media_stop(media); obs.obs_source_release(media) end
    end
    if change_scene and still_ours then
        local live = obs.obs_get_source_by_name(cfg.live)
        if live then
            internal_switch = true
            obs.obs_frontend_set_current_scene(live)
            internal_switch = false
            obs.obs_source_release(live)
        end
    end
    -- Only values explicitly saved for this generation are restored.
    release_media_reference()
    restore_audio(h)
    write_ack()
end

local function read_heartbeat()
    local payload = fs.read(cfg.path, MAX_BYTES)
    if not payload then return nil, "心跳文件不可读" end
    if payload == nil or #payload > MAX_BYTES then return nil, "心跳文件超限或为空" end
    local data = obs.obs_data_create_from_json(payload)
    if data == nil then return nil, "心跳 JSON 无效" end
    local h = {
        schema = obs.obs_data_get_int(data, "schema"),
        session = obs.obs_data_get_string(data, "session"),
        generation = obs.obs_data_get_double(data, "generation"),
        state_revision = obs.obs_data_get_double(data, "state_revision"),
        active = obs.obs_data_get_bool(data, "active"),
        updated = obs.obs_data_get_double(data, "updated_at"),
        started = obs.obs_data_get_double(data, "started_at"),
        live = obs.obs_data_get_string(data, "live_scene"),
        replay = obs.obs_data_get_string(data, "replay_scene"),
        media = obs.obs_data_get_string(data, "media_input"),
        overlay = obs.obs_data_get_string(data, "overlay_input"),
        overlay_enabled = obs.obs_data_get_bool(data, "overlay_enabled"),
        review_enabled = obs.obs_data_get_bool(data, "review_enabled"),
        waiting_live_audio = obs.obs_data_get_bool(data, "waiting_live_audio"),
        limit = obs.obs_data_get_double(data, "replay_session_seconds"),
        playback_state = obs.obs_data_get_string(data, "playback_state"),
        transition_started = obs.obs_data_get_double(data, "transition_started_at"),
        transition_deadline = obs.obs_data_get_double(data, "transition_deadline"),
        loading_started = obs.obs_data_get_double(data, "loading_started_at"),
        loading_deadline = obs.obs_data_get_double(data, "loading_deadline"),
        waiting_started = obs.obs_data_get_double(data, "waiting_started_at"),
        waiting_deadline = obs.obs_data_get_double(data, "waiting_deadline"),
        audio = {},
    }
    local bounded = h.playback_state == "transition" or h.playback_state == "returning"
        or h.playback_state == "review_seeking"
    local review_state = h.playback_state == "arming" or h.playback_state == "review_waiting"
        or h.playback_state == "review_playing" or h.playback_state == "review_paused"
        or h.playback_state == "review_seeking"
    local valid = h.schema == 3 and bounded_string(h.session, 128)
        and not h.session:find("[^%w_%-]")
        and finite(h.generation) and h.generation >= 0 and h.generation <= 2147483647
        and h.generation == math.floor(h.generation)
        and obs.obs_data_has_user_value(data, "state_revision") and finite(h.state_revision)
        and h.state_revision >= 0 and h.state_revision <= 2147483647
        and h.state_revision == math.floor(h.state_revision)
        and (not h.active or h.state_revision >= 1)
        and finite(h.updated) and finite(h.started)
        and h.live == cfg.live and h.replay == cfg.replay and h.media == cfg.media
        and h.overlay == cfg.overlay and bounded_string(h.overlay, 256)
        and h.overlay ~= h.media and h.overlay ~= h.live and h.overlay ~= h.replay
        and obs.obs_data_has_user_value(data, "overlay_enabled")
        and obs.obs_data_has_user_value(data, "review_enabled")
        and obs.obs_data_has_user_value(data, "waiting_live_audio")
        and (not h.overlay_enabled or overlay_items(false))
        and (not h.review_enabled or h.overlay_enabled)
        and finite(h.limit) and h.limit >= 1 and h.limit <= 1800
        and (not h.active or h.limit <= cfg.hard_limit)
        and obs.obs_data_has_user_value(data, "active")
        and finite(h.transition_started) and finite(h.transition_deadline)
        and finite(h.waiting_started) and finite(h.waiting_deadline)
        and ((not h.active and h.playback_state == "idle") or h.playback_state == "playing"
            or bounded or (h.active and h.playback_state == "scene_loading")
            or (h.active and h.review_enabled and review_state))
        and (not review_state or h.review_enabled)
    if bounded then
        valid = valid and h.active and h.transition_started >= h.started
            and h.transition_started > 0 and h.transition_started <= h.updated
            and h.transition_deadline > h.transition_started
            and h.transition_deadline - h.transition_started <= TRANSITION_LIMIT
    else
        valid = valid and h.transition_started == 0 and h.transition_deadline == 0
    end
    if h.playback_state == "scene_loading" then
        valid = valid and finite(h.loading_started) and finite(h.loading_deadline)
            and h.loading_started >= h.started and h.loading_started > 0 and h.loading_started <= h.updated
            and h.loading_deadline > h.loading_started and h.loading_deadline - h.loading_started <= TRANSITION_LIMIT
    else
        valid = valid and h.loading_started == 0 and h.loading_deadline == 0
    end
    if h.playback_state == "review_waiting" then
        valid = valid and h.waiting_started >= h.started and h.waiting_started > 0
            and h.waiting_started <= h.updated and h.waiting_deadline > h.waiting_started
            and h.waiting_deadline - h.waiting_started <= TRANSITION_LIMIT
    else
        valid = valid and h.waiting_started == 0 and h.waiting_deadline == 0
    end
    local scenes = obs.obs_data_get_array(data, "overlay_scenes")
    if scenes and obs.obs_data_array_count(scenes) == 2 then
        for i, name in ipairs({cfg.live, cfg.replay}) do
            local item = obs.obs_data_array_item(scenes, i - 1)
            valid = valid and obs.obs_data_get_string(item, "name") == name
            obs.obs_data_release(item)
        end
    else valid = false end
    if scenes then obs.obs_data_array_release(scenes) end
    local audio = obs.obs_data_get_array(data, "audio")
    local seen = {}
    if audio then
        local count = obs.obs_data_array_count(audio)
        if count > MAX_AUDIO then valid = false else
            for i = 0, count - 1 do
                local item = obs.obs_data_array_item(audio, i)
                local a = {name = obs.obs_data_get_string(item, "name"),
                    volume = obs.obs_data_get_double(item, "volume"),
                    mute = obs.obs_data_get_bool(item, "mute")}
                if not cfg.audio[a.name] or a.name == cfg.overlay or seen[a.name]
                    or not exists(a.name, false) or not finite(a.volume)
                    or a.volume < 0 or a.volume > 20
                    or not obs.obs_data_has_user_value(item, "volume")
                    or not obs.obs_data_has_user_value(item, "mute") then valid = false end
                seen[a.name] = true
                table.insert(h.audio, a)
                obs.obs_data_release(item)
            end
        end
        obs.obs_data_array_release(audio)
    else valid = false end
    obs.obs_data_release(data)
    if not valid then return nil, "心跳字段、场景映射或音源白名单不匹配" end
    if h.updated > os.time() + 2 or os.time() - h.updated > cfg.timeout then
        return nil, "心跳时间已过期或位于未来"
    end
    if h.active and (h.started > h.updated + 1 or h.started <= 0) then
        return nil, "回放开始时间无效"
    end
    return h, ""
end

local function same_snapshot(a, b)
    if a.started ~= b.started or a.limit ~= b.limit or a.overlay_enabled ~= b.overlay_enabled
        or a.review_enabled ~= b.review_enabled
        or a.waiting_live_audio ~= b.waiting_live_audio
        or #a.audio ~= #b.audio then return false end
    for i, value in ipairs(a.audio) do
        local other = b.audio[i]
        if value.name ~= other.name or value.volume ~= other.volume or value.mute ~= other.mute then return false end
    end
    return true
end

local function media_state()
    local media = obs.obs_get_source_by_name(cfg.media)
    local value = media and obs.obs_source_media_get_state(media) or obs.OBS_MEDIA_STATE_ERROR
    if media then obs.obs_source_release(media) end
    return value
end

local function transport_confirmed(h)
    if scene_name() ~= cfg.replay then return false end
    local value = media_state()
    return ((h.playback_state == "playing" or h.playback_state == "review_playing")
            and value == obs.OBS_MEDIA_STATE_PLAYING)
        or (h.playback_state == "review_paused"
            and (value == obs.OBS_MEDIA_STATE_PAUSED or value == obs.OBS_MEDIA_STATE_ENDED))
end

local function update_playback(h, now)
    if current.loading_until and (now >= current.loading_until or os.time() >= current.loading_deadline) then
        finish("recovered", "原生转场媒体预加载超过三秒上限", true)
        return
    end
    if h.playback_state == "scene_loading" then
        local completed = native.completed
        if current.transition_until and completed and native.status == "finished"
            and completed.session == current.session and completed.generation == current.generation
            and completed.revision == current.state_revision and scene_name() == completed.target then
            local value = media_state()
            if value == obs.OBS_MEDIA_STATE_PLAYING or value == obs.OBS_MEDIA_STATE_PAUSED
                    or value == obs.OBS_MEDIA_STATE_ENDED then
                -- A short clip can enter its next preparation before the
                -- 250 ms watchdog sees the intervening playing heartbeat.
                -- The real native stop/target confirmation closes only that
                -- exact completed budget; it cannot renew an active wipe.
                current.transition_until = nil
                current.transition_started, current.transition_deadline = 0, 0
                native.completed = nil
            end
        end
        if current.loading_until then
            if h.loading_started ~= current.loading_started or h.loading_deadline ~= current.loading_deadline then
                finish("recovered", "同一次预加载不得延长截止时间", true)
                return
            end
        else
            current.loading_started, current.loading_deadline = h.loading_started, h.loading_deadline
            current.loading_until = now + math.min(TRANSITION_LIMIT, h.loading_deadline - math.max(h.updated, os.time()))
            current.loading_scene = scene_name()
        end
    elseif current.loading_until then
        local value = media_state()
        if h.playback_state == "returning" or ((h.playback_state == "transition" or h.playback_state == "review_seeking")
                and (value == obs.OBS_MEDIA_STATE_PLAYING or value == obs.OBS_MEDIA_STATE_PAUSED)) then
            current.loading_until = nil
            current.loading_started, current.loading_deadline = 0, 0
        else
            finish("recovered", "预加载未确认媒体就绪", true)
            return
        end
    end
    if current.transition_until and (now >= current.transition_until
            or os.time() >= current.transition_deadline) then
        finish("recovered", "换片转场超过三秒独立上限", true)
        return
    end
    if h.playback_state == "transition" or h.playback_state == "returning"
            or h.playback_state == "review_seeking" then
        if current.transition_until then
            if h.transition_started ~= current.transition_started
                or h.transition_deadline ~= current.transition_deadline then
                finish("recovered", "同一转场不得延长截止时间", true)
                return
            end
        else
            current.transition_started, current.transition_deadline = h.transition_started, h.transition_deadline
            current.transition_until = now + math.min(TRANSITION_LIMIT,
                h.transition_deadline - math.max(h.updated, os.time()))
        end
    elseif current.transition_until and transport_confirmed(h) then
        -- A claimed playing heartbeat cannot reopen transition grace while the
        -- actual media is stopped. Require independent OBS playback evidence.
        current.transition_until = nil
        current.transition_started, current.transition_deadline = 0, 0
        current.media_bad_at = nil
    end
    if current.waiting_until and not current.waiting_confirmed
            and (now >= current.waiting_until or os.time() >= current.waiting_deadline) then
        finish("recovered", "等待页未在三秒内显示并进入回放场景", true)
        return
    end
    if h.playback_state == "review_waiting" then
        if current.waiting_until then
            if h.waiting_started ~= current.waiting_started or h.waiting_deadline ~= current.waiting_deadline then
                finish("recovered", "同一次等待页加载不得延长截止时间", true)
                return
            end
        else
            current.waiting_started, current.waiting_deadline = h.waiting_started, h.waiting_deadline
            current.waiting_until = now + math.min(TRANSITION_LIMIT,
                h.waiting_deadline - math.max(h.updated, os.time()))
            current.waiting_confirmed = false
        end
    elseif current.waiting_confirmed or transport_confirmed(h) then
        current.waiting_until, current.waiting_confirmed = nil, false
        current.waiting_started, current.waiting_deadline = 0, 0
    end
    if current then current.playback_state = h.playback_state end
end

local function check_scene()
    if current == nil or internal_switch then return end
    local name = scene_name()
    if name == cfg.live and current.playback_state == "scene_loading" and current.loading_until
            and current.loading_scene == cfg.live then
        state, reason = "transition", "正在有限预加载回放媒体"
    elseif name == cfg.live and current.playback_state == "transition" and current.transition_until
            and native.prepared and not native.prepared.started and native.prepared.kind == "intro"
            and native.prepared.session == current.session and native.prepared.generation == current.generation then
        -- The watchdog can accept the new transition heartbeat before the
        -- 50 ms bridge timer receives its start command. A previously confirmed
        -- live waiting page has seen_replay=true, so this narrow prepared window
        -- must remain ours without treating arbitrary returns to Live as owned.
        state, reason = "transition", "等待已准备的 OBS 原生转场启动"
    elseif name == cfg.live and native.active then
        state, reason = "transition", "OBS 原生转场进行中"
    elseif name == cfg.replay then
        current.seen_replay = true
        state, reason = "playing", "独立回退已接管监测"
    elseif name == cfg.live and current.playback_state == "returning" and current.transition_until then
        state, reason = "returning", "等待有限返场动画结束"
    elseif name == cfg.live and current.waiting_live_audio and current.playback_state == "review_waiting" then
        current.seen_replay = true
        state, reason = "playing", "等待选片并保留实时声音"
    elseif name == cfg.live and current.waiting_live_audio and current.playback_state == "review_seeking"
            and current.transition_until then
        state, reason = "transition", "等待有限选片投放转场"
    elseif current.seen_replay or (name ~= cfg.live and name ~= "") then
        finish("takeover", "场景已由用户或其他控制器切换", false)
    end
end

-- The generated copy reads only a bounded JSON sidecar beside itself. OBS's
-- script_path() follows the installed script on this computer; no user's home
-- folder is embedded. Changes apply only while no playback is being guarded.
local function refresh_managed(force)
    if not managed() or current then return end
    local now = mono()
    if not force and now < managed_next_poll then return end
    managed_next_poll = now + 0.5
    local path = splatreplay_managed_config_path()
    path = fs.normalized(path)
    if not fs.absolute(path) then
        managed_error = "自动配置路径不可用，请重新添加向导给出的脚本"
        return
    end
    local raw = fs.read(path, MAX_BYTES)
    if not raw then
        managed_error = "自动配置文件缺失，请在回放助手重新检查或自动准备"
        return
    end
    if not raw or #raw > MAX_BYTES then
        managed_error = "自动配置文件无效，请在回放助手重新检查"
        return
    end
    if raw == managed_payload then managed_error = ""; return end
    local data = obs.obs_data_create_from_json(raw)
    if not data then
        managed_error = "自动配置文件无法读取，请在回放助手重新检查"
        return
    end
    local values = {
        live = obs.obs_data_get_string(data, "live_scene"),
        replay = obs.obs_data_get_string(data, "replay_scene"),
        media = obs.obs_data_get_string(data, "media_input"),
        overlay = obs.obs_data_get_string(data, "overlay_input"),
        audio_text = obs.obs_data_get_string(data, "audio_sources"),
        hard_limit = obs.obs_data_get_double(data, "hard_limit"),
        timeout = obs.obs_data_get_double(data, "heartbeat_timeout"),
        revision = obs.obs_data_get_string(data, "revision"),
        heartbeat = obs.obs_data_get_string(data, "heartbeat_relative"),
        version = obs.obs_data_get_int(data, "version"),
    }
    obs.obs_data_release(data)
    local valid = values.version == 1 and values.heartbeat == "../heartbeat.json"
        and bounded_string(values.live, 256) and bounded_string(values.replay, 256)
        and bounded_string(values.media, 256) and bounded_string(values.overlay, 256)
        and values.live ~= values.replay and bounded_string(values.revision, 64)
        and finite(values.hard_limit) and values.hard_limit >= 10 and values.hard_limit <= 1800
        and finite(values.timeout) and values.timeout >= 1 and values.timeout <= 15
    local audio, count = {}, 0
    for name in values.audio_text:gmatch("[^\r\n]+") do
        count = count + 1
        if not bounded_string(name, 256) then valid = false end
        audio[name] = true
    end
    if not valid or count > MAX_AUDIO or not audio[values.media] then
        managed_error = "自动配置字段无效，请在回放助手重新检查"
        return
    end
    cfg.path = path:match("^(.*)/[^/]+$") .. "/../heartbeat.json"
    cfg.live, cfg.replay, cfg.media, cfg.overlay = values.live, values.replay, values.media, values.overlay
    cfg.audio, cfg.audio_text = audio, values.audio_text
    cfg.timeout, cfg.hard_limit = values.timeout, values.hard_limit
    managed_payload, managed_revision, managed_error = raw, values.revision, ""
end

local function native_command()
    local raw = fs.read(cfg.path .. ".native.json", 8192)
    if not raw or #raw > 8192 then return nil end
    local d = obs.obs_data_create_from_json(raw)
    if not d then return nil end
    local q = {schema = obs.obs_data_get_int(d, "schema"), id = obs.obs_data_get_string(d, "id"),
        operation = obs.obs_data_get_string(d, "operation"), session = obs.obs_data_get_string(d, "session"),
        generation = obs.obs_data_get_double(d, "generation"), revision = obs.obs_data_get_double(d, "state_revision"),
        updated = obs.obs_data_get_double(d, "updated_at"), path = obs.obs_data_get_string(d, "asset_path"),
        kind = obs.obs_data_get_string(d, "kind"), point = obs.obs_data_get_double(d, "transition_point_ms"),
        duration = obs.obs_data_get_double(d, "duration_ms"), monitor = obs.obs_data_get_bool(d, "monitor")}
    obs.obs_data_release(d)
    if q.schema ~= 1 or not bounded_string(q.id, 96) or q.id:find("[^%w_%-]")
        or not bounded_string(q.session, 128) or q.session:find("[^%w_%-]")
        or not finite(q.generation) or q.generation < 0 or q.generation ~= math.floor(q.generation)
        or not finite(q.revision) or q.revision < 0 or q.revision ~= math.floor(q.revision)
        or not finite(q.updated) then return nil end
    return q
end
local function native_path_valid(path)
    if not bounded_string(path, 4096) then return false end
    local components = {}
    for part in cfg.path:gmatch("[^/]+") do
        if part == ".." then table.remove(components)
        elseif part ~= "." then table.insert(components, part) end
    end
    table.remove(components)
    path = fs.normalized(path)
    local prefix = cfg.path:sub(1, 2) == "//" and "//" or (cfg.path:sub(1, 1) == "/" and "/" or "")
    local directory = prefix .. table.concat(components, "/") .. "/native-stingers/"
    if path:sub(1, #directory) ~= directory then return false end
    local filename = path:sub(#directory + 1)
    return #filename == 68 and filename:match("^[a-f0-9]+%.mov$") ~= nil
end
local function native_set_result(q, status, detail)
    native.id, native.session, native.generation = q.id, q.session, q.generation
    native.status, native.reason = status, detail or ""
    native_ack()
end
local function native_scene_overrides(require_cut)
    local values = {}
    for _, name in ipairs({cfg.live, cfg.replay}) do
        local source = obs.obs_get_source_by_name(name)
        local settings = source and obs.obs_source_get_private_settings(source)
        if not settings then
            if source then obs.obs_source_release(source) end
            return nil
        end
        values[name] = {name = obs.obs_data_get_string(settings, "transition"),
            duration = obs.obs_data_get_int(settings, "transition_duration")}
        obs.obs_data_release(settings)
        obs.obs_source_release(source)
    end
    if require_cut then
        local cuts = {}
        local transitions = obs.obs_frontend_get_transitions()
        if not transitions then return nil end
        for _, source in ipairs(transitions) do
            if obs.obs_source_get_unversioned_id(source) == "cut_transition" then
                cuts[obs.obs_source_get_name(source)] = true
            end
        end
        obs.source_list_release(transitions)
        for _, value in pairs(values) do if not cuts[value.name] then return nil end end
    end
    return values
end
local function native_overrides_unchanged(expected)
    local actual = native_scene_overrides(false)
    if not actual then return false end
    for name, value in pairs(expected) do
        if actual[name].name ~= value.name or actual[name].duration ~= value.duration then return false end
    end
    return true
end
local function native_prepare(q)
    if native.active then native_set_result(q, "error", "已有原生转场正在播放"); return end
    if q.kind == "intro" and (not current or current.playback_state ~= "scene_loading"
        or not current.loading_until or mono() >= current.loading_until) then
        native_set_result(q, "error", "回放媒体预加载必须处于已确认的三秒准备期限内")
        return
    end
    if not native_path_valid(q.path) or (q.kind ~= "intro" and q.kind ~= "return")
        or not finite(q.duration) or q.duration < 400 or q.duration > 2400
        or not finite(q.point) or q.point < 150 or q.point >= q.duration - 150 then
        native_set_result(q, "error", "原生转场素材路径或时长不在允许范围"); return
    end
    local size = fs.size(q.path)
    if not size or size <= 0 or size > 128*1024*1024 then
        native_set_result(q, "error", "原生转场素材不可读或超过大小限制"); return
    end
    native_release_prepared()
    local media = nil
    if q.kind == "intro" then
        media = obs.obs_get_source_by_name(cfg.media)
        if not media or obs.obs_source_get_unversioned_id(media) ~= "ffmpeg_source" then
            if media then obs.obs_source_release(media) end
            native_set_result(q, "error", "指定回放媒体源不可用于原生转场预加载")
            return
        end
    end
    local settings = obs.obs_data_create()
    obs.obs_data_set_string(settings, "path", q.path)
    obs.obs_data_set_int(settings, "transition_point", math.floor(q.point))
    obs.obs_data_set_int(settings, "tp_type", 0)
    obs.obs_data_set_bool(settings, "preload", true)
    obs.obs_data_set_int(settings, "audio_monitoring", q.monitor and 2 or 0)
    -- OBS 33 uses enable_monitoring; 32 uses the enum above.
    obs.obs_data_set_bool(settings, "enable_monitoring", q.monitor)
    obs.obs_data_set_int(settings, "audio_fade_style", 1)
    local source = obs.obs_source_create_private("obs_stinger_transition", "SplaReplay Native Ink " .. q.id, settings)
    obs.obs_data_release(settings)
    if not source then
        if media then obs.obs_source_release(media) end
        native_set_result(q, "error", "OBS 无法创建原生插入视频转场"); return
    end
    local handler = obs.obs_source_get_signal_handler(source)
    local callback = function(_)
        if native.active and native.active.source == source then native.active.stopped = true end
    end
    local video_callback = function(_)
        if native.active and native.active.source == source then native.active.video_stopped = true end
    end
    obs.signal_handler_connect(handler, "transition_stop", callback)
    obs.signal_handler_connect(handler, "transition_video_stop", video_callback)
    if media then obs.obs_source_inc_showing(media) end
    native.prepared = {source = source, handler = handler, callback = callback, video_callback = video_callback,
        path = q.path, kind = q.kind, duration = q.duration, point = q.point,
        session = q.session, generation = q.generation, media = media}
    -- Keep ownership separate from the last command's result: a rejected late
    -- start must not hide that this exact run has already been safely cleaned.
    native.owned_session, native.owned_generation = q.session, q.generation
    native.target, native.cut = q.kind == "intro" and cfg.replay or cfg.live, false
    native_set_result(q, "ready", "原生转场已准备，尚未切换输出")
end
local function native_start(q)
    local p = native.prepared
    local target = q.kind == "intro" and cfg.replay or cfg.live
    local from = q.kind == "intro" and cfg.live or cfg.replay
    local state_ok = current and ((q.kind == "intro" and
        (current.playback_state == "transition" or current.playback_state == "review_seeking"))
        or (q.kind == "return" and current.playback_state == "returning"))
    if native.active or not p or p.path ~= q.path or p.kind ~= q.kind
        or p.session ~= q.session or p.generation ~= q.generation
        or p.duration ~= q.duration or p.point ~= q.point
        or not current or key(current) ~= q.session .. ":" .. tostring(q.generation)
        or current.state_revision ~= q.revision or not state_ok or not current.transition_until
        or current.transition_until - mono() < (q.duration + 350)/1000
        or scene_name() ~= from then
        native_set_result(q, "error", "原生转场的会话、场景或准备状态已变化"); return
    end
    if q.kind == "intro" then
        local value = media_state()
        if value ~= obs.OBS_MEDIA_STATE_PAUSED and value ~= obs.OBS_MEDIA_STATE_PLAYING then
            native_set_result(q, "error", "回放媒体尚未预加载到可播放状态"); return
        end
    end
    local overrides = native_scene_overrides(true)
    if not overrides then
        native_set_result(q, "error", "场景转场覆盖已由用户更改，原生转场已取消")
        finish("takeover", "场景转场覆盖已由用户更改", false)
        return
    end
    local previous = obs.obs_get_output_source(0)
    local source = obs.obs_get_source_by_name(target)
    if not previous or not source then
        if previous then obs.obs_source_release(previous) end
        if source then obs.obs_source_release(source) end
        native_set_result(q, "error", "OBS 节目输出或目标场景不可用"); return
    end
    p.started = true
    native.active = {source = p.source, previous = previous, from = from, target = target,
        started = mono(), deadline = math.min(current.transition_until, mono()+3),
        duration = p.duration, point = p.point, kind = p.kind, stopped = false, video_stopped = false, progressed = false,
        session = q.session, generation = q.generation, revision = q.revision, overrides = overrides}
    native.completed = nil
    native.target, native.cut = target, false
    obs.obs_transition_swap_begin(p.source, previous)
    obs.obs_set_output_source(0, p.source)
    obs.obs_transition_swap_end(p.source, previous)
    local ok = obs.obs_transition_start(p.source, obs.OBS_TRANSITION_MODE_AUTO, math.floor(p.duration+250), source)
    obs.obs_source_release(source)
    if not ok then
        native_cancel("OBS 拒绝启动原生转场", true)
        native_set_result(q, "error", "OBS 拒绝启动原生转场")
        return
    end
    native_set_result(q, "playing", "OBS 原生转场正在播放")
end
local native_seen, native_order = {}, {}
function native_tick()
    if not api_ok or not native_available() or cfg.path == "" then return end
    local a = native.active
    if a then
        local frontend = scene_name()
        if not current or current.session ~= a.session or current.generation ~= a.generation
            or mono() >= a.deadline or mono()-current.last_seen >= cfg.timeout then
            native_cancel("原生转场超时或控制会话已结束", true)
            if current then finish("recovered", "原生转场超时或心跳中断", true) end
        elseif frontend ~= a.from or not native_output_is(a.source) or not native_overrides_unchanged(a.overrides) then
            native_cancel("用户或其他控制器已改变节目输出", false)
            if current then finish("takeover", "用户或其他控制器已改变节目输出", false) end
        else
            local position = obs.obs_transition_get_time(a.source)
            a.position = position
            if finite(position) and position > 0 and position < 1 then a.progressed = true end
            if not native.cut and a.progressed and position >= a.point/(a.duration+250) then
                -- The preloaded frame stays paused through the reveal. The
                -- controller starts transport after finished, preserving even
                -- very short I/O ranges instead of consuming them under ink.
                native.cut = true
            end
            if (a.stopped or a.video_stopped) and mono()-a.started < a.duration/1000 - .1 then
                native_cancel("原生转场过早结束，素材可能未正常解码", true)
                if current then finish("recovered", "原生转场素材未正常解码", true) end
                return
            end
            if a.video_stopped and a.progressed and native.cut and not a.stopped then
                -- A paused destination has no advancing audio timestamp; OBS
                -- may never finish the audio half of its transition. The real
                -- video_stop signal proves the reveal ended. Stop the native
                -- audio tail explicitly, then require its actual stop callback.
                obs.obs_transition_force_stop(a.source)
            end
            if a.stopped and a.progressed and native.cut then
                local target = a.target
                native_restore_output(target)
                native_release_media(native.prepared)
                local scene = obs.obs_get_source_by_name(target)
                if scene then
                    internal_switch = true
                    obs.obs_frontend_set_current_scene(scene)
                    internal_switch = false
                    obs.obs_source_release(scene)
                end
                if scene_name() == target then
                    native.completed = {session = a.session, generation = a.generation,
                        revision = a.revision, target = target}
                    native.status, native.reason = "finished", "原生转场完成，已恢复 OBS 原有转场"
                else
                    native.status, native.reason = "error", "原生转场后未确认目标场景"
                end
            end
            native_ack()
        end
    elseif native.status == "ready" and native.prepared and current
        and current.session == native.prepared.session and current.generation == native.prepared.generation
        and current.playback_state == "scene_loading" then
        -- Media seek may consume most of the separate loading budget. Keep a
        -- real prepared instance's acknowledgement fresh while that bound holds.
        native_ack()
    end
    local q = native_command()
    if not q then return end
    if q.id == native.id or native_seen[q.id] then return end
    local owned_cancel = native.active and native.active.session == q.session and native.active.generation == q.generation
        or native.prepared and native.prepared.session == q.session and native.prepared.generation == q.generation
        or not native.active and not native.prepared
            and native.owned_session == q.session and native.owned_generation == q.generation
    -- Let the 250 ms watchdog accept a just-published heartbeat first.
    -- An exact owned cancellation only releases resources, so it must not wait
    -- for a newer revision which the watchdog may already have rejected.
    if q.session == last_session and q.generation == last_generation and q.revision > last_state_revision
        and os.time()-q.updated <= 2 and not (q.operation == "cancel" and owned_cancel) then return end
    native_seen[q.id] = true; table.insert(native_order, q.id)
    if #native_order > 256 then native_seen[table.remove(native_order, 1)] = nil end
    -- Cancellation may arrive after Python already revoked the generation.
    -- It can only release the exact previous native run, never start a new one.
    if q.operation == "cancel" and owned_cancel and q.updated <= os.time()+2 and os.time()-q.updated <= 2 then
        native_cancel("回放助手已取消原生转场", true)
        native_set_result(q, "cancelled", "原生转场已取消")
        return
    end
    local h = read_heartbeat()
    if not h or h.session ~= q.session or h.generation ~= q.generation or h.state_revision ~= q.revision
        or q.session ~= last_session or q.generation ~= last_generation or q.revision ~= last_state_revision
        or q.updated > os.time()+2 or os.time()-q.updated > 2 or cancelled[q.session .. ":" .. tostring(q.generation)] then
        native_set_result(q, "error", "原生转场命令已过期或不属于当前控制会话"); return
    end
    if q.operation == "prepare" then native_prepare(q)
    elseif q.operation == "start" then native_start(q)
    elseif q.operation == "cancel" then
        native_cancel("回放助手已取消原生转场", true)
        native_set_result(q, "cancelled", "原生转场已取消")
    else native_set_result(q, "error", "未知原生转场操作") end
end

function guard_tick()
    if not api_ok then return end
    refresh_managed(false)
    layout_tick()
    if not ready() then
        if current then finish("recovered", "OBS 场景或源已不可用", true) end
        state, reason = "rejected", managed_error ~= "" and managed_error or "请检查脚本路径、场景和媒体源设置"
        write_ack()
        return
    end
    local now = mono()
    -- Judge any scene change against the last acknowledged permission before
    -- accepting a new heartbeat. A later returning request cannot retroactively
    -- authorize a switch the user already made.
    check_scene()
    local h, error_reason = read_heartbeat()
    if h and (retired[h.session] or (latest[h.session] and h.generation < latest[h.session])
            or (revisions[h.session] and h.state_revision < revisions[h.session])) then
        h, error_reason = nil, "忽略旧会话或旧播放代次"
    end
    if h then
        if accepted_session and accepted_session ~= h.session then retired[accepted_session] = true end
        accepted_session = h.session
        latest[h.session] = h.generation
        if current and key(h) ~= key(current) then
            finish("recovered", "回放助手已切换会话或播放代次", true)
        end
        if not h.active then
            if current then finish("idle", "回放助手已解除回放控制", true) end
            last_session, last_generation = h.session, h.generation
            last_state_revision = h.state_revision
            revisions[h.session] = h.state_revision
            state, reason = "idle", "独立回退就绪"
        elseif cancelled[key(h)] then
            -- Keep takeover/recovered acknowledgement; repeated writes cannot re-arm it.
        elseif current then
            if h.state_revision == current.state_revision and h.playback_state ~= current.playback_state then
                finish("recovered", "播放状态变化未增加确认版本", true)
            elseif not same_snapshot(current, h) then
                finish("recovered", "同一播放代次修改了音频快照或时限", true)
            elseif h.updated >= current.updated then
                if h.updated > current.updated then current.last_seen = now end
                current.updated = h.updated
                update_playback(h, now)
                if current then
                    current.state_revision = h.state_revision
                    last_state_revision = h.state_revision
                    revisions[h.session] = h.state_revision
                end
            end
        elseif now >= 0 then
            h.armed_at, h.last_seen, h.seen_replay = now, now, false
            current = h
            update_playback(h, now)
            last_session, last_generation = h.session, h.generation
            last_state_revision = h.state_revision
            revisions[h.session] = h.state_revision
            state, reason = "armed", "等待进入指定回放场景"
        end
    elseif not current and state ~= "takeover" and state ~= "recovered" then
        state, reason = "rejected", error_reason
    end
    check_scene()
    if current then
        if now - current.last_seen >= cfg.timeout then
            finish("recovered", "回放助手心跳超时", true)
        elseif now - current.armed_at >= current.limit or os.time() - current.started >= current.limit then
            finish("recovered", "本轮回放达到最长播出时限", true)
        elseif current.loading_until and (now >= current.loading_until or os.time() >= current.loading_deadline) then
            finish("recovered", "原生转场媒体预加载超过三秒上限", true)
        elseif current.transition_until and (now >= current.transition_until
                or os.time() >= current.transition_deadline) then
            finish("recovered", "换片转场超过三秒独立上限", true)
        elseif current.waiting_until and not current.waiting_confirmed
                and (now >= current.waiting_until or os.time() >= current.waiting_deadline) then
            finish("recovered", "等待页未在三秒内显示并进入回放场景", true)
        elseif not current.seen_replay and now - current.armed_at >= ARM_SECONDS
                and not current.transition_until and not current.waiting_until and not current.loading_until then
            finish("recovered", "回放场景未按时进入", false)
        elseif current.seen_replay then
            local value = media_state()
            if value == obs.OBS_MEDIA_STATE_ERROR then
                finish("recovered", "回放媒体播放错误", true)
            elseif current.playback_state == "review_waiting" and not current.transition_until then
                if waiting_overlay_ready() then
                    current.waiting_confirmed = true
                    current.media_bad_at = nil
                elseif current.waiting_confirmed then
                    finish("recovered", "已显示的等待页已停止或不可见", true)
                end
            elseif current.playback_state == "review_paused" and not current.transition_until
                    and (value == obs.OBS_MEDIA_STATE_PAUSED or value == obs.OBS_MEDIA_STATE_ENDED) then
                current.media_bad_at = nil
            elseif value ~= obs.OBS_MEDIA_STATE_PLAYING and not current.transition_until and not current.loading_until then
                current.media_bad_at = current.media_bad_at or now
                if now - current.media_bad_at >= MEDIA_GRACE then
                    finish("recovered", "回放媒体停止或暂停超过三秒", true)
                end
            else current.media_bad_at = nil end
        end
    end
    write_ack()
end

local function emergency()
    -- Explicit user action is allowed to restore the configured live scene.
    if api_ok then
        if not current then native_cancel("用户紧急恢复实时游戏", true) end
        cleanup_overlay()
    end
    if current then finish("takeover", "用户紧急恢复实时游戏", true)
    elseif api_ok and scene_name() == cfg.replay then
        local media = obs.obs_get_source_by_name(cfg.media)
        if media then obs.obs_source_media_stop(media); obs.obs_source_release(media) end
        local live = obs.obs_get_source_by_name(cfg.live)
        if live then obs.obs_frontend_set_current_scene(live); obs.obs_source_release(live) end
        state, reason = "takeover", "用户紧急恢复实时游戏（无音频快照）"
        write_ack()
    end
end

function guard_hotkey(pressed)
    if pressed then emergency() end
end

function guard_button(properties, property)
    emergency()
    return true
end

function script_description()
    if managed() then
        return "SplaReplay 独立回退守护。配置由回放助手自动生成并同步，无需填写路径、场景或音源。" ..
            "保留脚本旁的自动配置文件；需要更新时在回放助手重新检查。"
    end
    return "SplaReplay 独立故障回退：心跳中断、媒体异常或回放超时后恢复实时场景。" ..
        "仅操作配置中指定的回放场景；用户切走后让出画面。音源白名单每行一个。" ..
        "请在“设置 → 快捷键”配置“SplaReplay：立即恢复实时游戏”。"
end

function script_properties()
    local properties = obs.obs_properties_create()
    if managed() then
        obs.obs_properties_add_button(properties, "emergency", "立即恢复实时游戏", guard_button)
        return properties
    end
    obs.obs_properties_add_path(properties, "heartbeat_path", "心跳文件（完整绝对路径）", obs.OBS_PATH_FILE, "JSON (*.json)", nil)
    obs.obs_properties_add_text(properties, "live_scene", "实时游戏场景", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(properties, "replay_scene", "指定回放场景", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(properties, "media_input", "指定回放媒体源", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(properties, "overlay_input", "项目动画源（位于实时及回放场景顶部）", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(properties, "audio_sources", "允许恢复的音源（每行一个）", obs.OBS_TEXT_MULTILINE)
    obs.obs_properties_add_int(properties, "heartbeat_timeout", "心跳超时（秒）", 1, 15, 1)
    obs.obs_properties_add_int(properties, "hard_limit", "整轮接管硬上限（秒；循环不重置）", 10, 1800, 1)
    obs.obs_properties_add_button(properties, "emergency", "立即恢复实时游戏", guard_button)
    return properties
end

function script_defaults(settings)
    obs.obs_data_set_default_int(settings, "heartbeat_timeout", 3)
    obs.obs_data_set_default_int(settings, "hard_limit", 600)
    obs.obs_data_set_default_string(settings, "overlay_input", "SplaReplay 墨汁转场")
end

function script_update(settings)
    if managed() then
        refresh_managed(true)
        write_ack()
        return
    end
    if current then finish("recovered", "回退脚本设置已改变", true) end
    cfg.path = fs.normalized(obs.obs_data_get_string(settings, "heartbeat_path"))
    cfg.live = obs.obs_data_get_string(settings, "live_scene")
    cfg.replay = obs.obs_data_get_string(settings, "replay_scene")
    cfg.media = obs.obs_data_get_string(settings, "media_input")
    cfg.overlay = obs.obs_data_get_string(settings, "overlay_input")
    cfg.audio_text = obs.obs_data_get_string(settings, "audio_sources")
    cfg.audio = {}
    for name in cfg.audio_text:gmatch("[^\r\n]+") do cfg.audio[name] = true end
    cfg.timeout = math.max(1, math.min(15, obs.obs_data_get_int(settings, "heartbeat_timeout")))
    cfg.hard_limit = math.max(10, math.min(1800, obs.obs_data_get_int(settings, "hard_limit")))
    write_ack()
end

function script_load(settings)
    local required = {"os_gettime_ns", "timer_add", "timer_remove", "obs_data_create_from_json",
        "obs_data_has_user_value", "obs_frontend_get_current_scene", "obs_frontend_set_current_scene",
        "obs_source_media_stop", "obs_source_media_get_state", "obs_source_set_volume",
        "obs_source_set_muted",
        "obs_scene_enum_items", "obs_sceneitem_get_source", "obs_sceneitem_set_visible", "sceneitem_list_release",
        "obs_sceneitem_visible", "obs_source_get_settings", "obs_source_get_unversioned_id",
        "obs_data_set_obj", "obs_data_array_create", "obs_data_array_push_back"}
    api_ok = true
    for _, name in ipairs(required) do if type(obs[name]) ~= "function" then api_ok = false end end
    if not api_ok then
        obs.script_log(obs.LOG_ERROR, "SplaReplay：当前 OBS 缺少回退脚本所需 API；禁止启用自动回放。")
        return
    end
    script_update(settings)
    hotkey_id = obs.obs_hotkey_register_frontend("splatreplay.emergency", "SplaReplay：立即恢复实时游戏", guard_hotkey)
    local keys = obs.obs_data_get_array(settings, "emergency_hotkey")
    if keys then obs.obs_hotkey_load(hotkey_id, keys); obs.obs_data_array_release(keys) end
    -- Lua timers hold the script mutex on OBS's graphics thread. A synchronous
    -- frontend scene change waits for the UI thread, whose frontend callbacks
    -- would attempt that same mutex: a deadlock, even with an internal flag.
    -- Poll scene ownership instead (250 ms; native runs also poll at 50 ms).
    -- This keeps emergency restoration independent of the Python process.
    obs.timer_add(guard_tick, 250)
    if native_available() then obs.timer_add(native_tick, 50) end
    loaded = true
    guard_tick()
end

function script_save(settings)
    if hotkey_id then
        local keys = obs.obs_hotkey_save(hotkey_id)
        obs.obs_data_set_array(settings, "emergency_hotkey", keys)
        obs.obs_data_array_release(keys)
    end
end

function script_unload()
    if not loaded then return end
    if current then finish("recovered", "独立回退脚本已卸载", true) end
    native_cancel("回退脚本已卸载", true)
    obs.timer_remove(native_tick)
    obs.timer_remove(guard_tick)
    obs.obs_hotkey_unregister(guard_hotkey)
    loaded, api_ok = false, false
    -- Remove health acknowledgement so a running controller cannot mistake unload for readiness.
    if cfg.path ~= "" then
        fs.remove(cfg.path .. ".ack")
        fs.remove(cfg.path .. ".native.ack")
    end
end
