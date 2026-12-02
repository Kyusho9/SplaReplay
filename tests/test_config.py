import json
import math

import pytest

from splatreplay.config import Config


@pytest.mark.parametrize("stored", [None, "ink", "silver", "moss", "lagoon", "violet", "custom"])
def test_silver_default_preserves_saved_interface_colors(tmp_path, stored):
    path = tmp_path / "settings.json"
    data = {"ui_custom_color": "#B67755"}
    if stored is not None:
        data["ui_color_preset"] = stored
    path.write_text(json.dumps(data))
    assert Config().ui_color_preset == "silver"
    cfg = Config.load(path)
    assert cfg.ui_color_preset == (stored or "silver")
    cfg.save(path)
    assert Config.load(path).ui_custom_color == "#B67755"


def test_relative_paths_do_not_depend_on_launch_directory(tmp_path, monkeypatch):
    config_path = tmp_path / "config" / "local.json"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps({"data_dir": "../data", "calibration_path": "../calibration/profile.json"}))
    cfg = Config.load(config_path)
    monkeypatch.chdir(tmp_path.parent)
    assert cfg.path(cfg.data_dir).resolve() == tmp_path / "data"
    cfg.save(config_path)
    assert Config.load(config_path).path(cfg.data_dir).resolve() == tmp_path / "data"


def test_password_and_unknown_keys_are_not_accepted_in_config(tmp_path):
    p = tmp_path / "config.json"
    p.write_text('{"password":"no"}')
    with pytest.raises(ValueError, match="密码"):
        Config.load(p)


def test_remember_password_is_only_a_boolean_preference(tmp_path):
    path = tmp_path / "config.json"
    assert not Config().remember_password
    Config(remember_password=True).save(path)
    assert Config.load(path).remember_password
    assert "password" not in json.loads(path.read_text())
    with pytest.raises(ValueError, match="布尔值"):
        Config(remember_password="secret").validate()


@pytest.mark.parametrize("field,value", [("sample_fps", math.nan), ("obs_port", 1.5), ("post_roll", 100), ("obs_host", "remote.invalid"), ("allow_streaming", "true")])
def test_unsafe_config_rejected(field, value):
    cfg = Config()
    setattr(cfg, field, value)
    with pytest.raises(ValueError):
        cfg.validate()


def test_window_must_fit_buffer():
    with pytest.raises(ValueError, match="缓冲长度"):
        Config(buffer_seconds=10, multikill_window=8, post_roll=2).validate()


def test_buffer_advice_distinguishes_first_save_from_joined_duration():
    from splatreplay.config import replay_buffer_advice
    assert "14 秒" in replay_buffer_advice(15, 8, 3, 5, 2)
    assert "22 秒" in replay_buffer_advice(15, 8, 3, 5, 2, 3)
    assert "阵亡前后画面建议 13 秒" in replay_buffer_advice(12, 7, 1, 10, 2)
    assert "12 秒以内" in replay_buffer_advice(15, 14, 3, 5, 2)
    Config(multikill_min=3, multikill_max_span=120, max_clip_seconds=60).validate()


def test_preferences_round_trip_and_migrate_valid_previous_favorite_limit(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"auto_favorite_min_kills":99,"retention_matches":2600}')
    cfg = Config.load(path)
    assert cfg.record_death_clips and cfg.play_death_fillers
    assert cfg.auto_favorite_min_kills == 20 and cfg.retention_matches == 2600
    cfg.record_death_clips = False
    cfg.save(path)
    assert not Config.load(path).record_death_clips and Config.load(path).play_death_fillers
    with pytest.raises(ValueError):
        Config(auto_favorite_min_kills=21).validate()
    with pytest.raises(ValueError):
        Config(play_death_fillers="false").validate()


def test_legacy_config_gets_random_colors_and_replay_badge_without_losing_policy(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"source_name": "采集卡", "loop_replays": True,
                                "audio_verified": True, "replay_session_seconds": 600}))
    cfg = Config.load(path)
    assert cfg.transition_color_mode == "random"
    assert cfg.transition_color_theme == "purple_lime"
    assert cfg.replay_badge_enabled
    assert cfg.source_name == "采集卡" and cfg.loop_replays and cfg.audio_verified
    assert cfg.replay_session_seconds == 600
    cfg.save(path)
    restored = Config.load(path)
    assert restored.to_dict() == cfg.to_dict()


@pytest.mark.parametrize("mode,theme", [("random", "purple_lime"), ("fixed", "blue_orange"),
                                      ("fixed", "pink_cyan"), ("fixed", "orange_blue"),
                                      ("fixed", "teal_pink")])
def test_appearance_choices_are_valid_and_round_trip(tmp_path, mode, theme):
    cfg = Config(transition_color_mode=mode, transition_color_theme=theme, replay_badge_enabled=False)
    path = tmp_path / "settings.json"
    cfg.save(path)
    restored = Config.load(path)
    assert restored.transition_color_mode == mode and restored.transition_color_theme == theme
    assert not restored.replay_badge_enabled


@pytest.mark.parametrize("field,value", [("transition_color_mode", "shuffle"),
                                        ("transition_color_mode", []),
                                        ("transition_color_mode", True),
                                        ("transition_color_theme", "../../something"),
                                        ("transition_color_theme", None),
                                        ("transition_color_theme", {}),
                                        ("replay_badge_enabled", "false")])
def test_invalid_appearance_setting_is_rejected_with_value_error(field, value):
    cfg = Config()
    setattr(cfg, field, value)
    with pytest.raises(ValueError):
        cfg.validate()


@pytest.mark.parametrize("legacy,expected", [(True, "live"), (False, "silent")])
def test_old_waiting_audio_preference_is_preserved(tmp_path, legacy, expected):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"waiting_music_enabled": legacy}))
    cfg = Config.load(path)
    assert cfg.waiting_audio_mode == expected
    cfg.save(path)
    assert Config.load(path).waiting_audio_mode == expected


@pytest.mark.parametrize("field,value", [("waiting_audio_mode", "unknown"),
                                        ("waiting_audio_mode", []),
                                        ("transition_sound_mode", "unknown"),
                                        ("transition_sound_mode", True),
                                        ("transition_voice_dir", None),
                                        ("transition_voice_dir", "bad\0path")])
def test_invalid_audio_preferences_rejected(field, value):
    cfg = Config()
    setattr(cfg, field, value)
    with pytest.raises(ValueError):
        cfg.validate()


def test_voice_directory_keeps_its_meaning_when_saving_elsewhere(tmp_path):
    cfg = Config(transition_sound_mode="voices", transition_voice_dir="音效", _base_dir=tmp_path)
    cfg.save(tmp_path / "elsewhere" / "settings.json")
    restored = Config.load(tmp_path / "elsewhere" / "settings.json")
    assert restored.path(restored.transition_voice_dir) == tmp_path / "音效"
    assert restored.waiting_audio_mode == "live"
    with pytest.raises(ValueError, match="素材目录"):
        Config(transition_sound_mode="voices").validate()


@pytest.mark.parametrize("settings,expected", [
    ({}, "live"),
    ({"waiting_audio_mode": "music"}, "live"),
    ({"waiting_audio_mode": "music", "waiting_music_enabled": True}, "live"),
    ({"waiting_audio_mode": "music", "waiting_music_enabled": False}, "silent"),
    ({"waiting_audio_mode": "live", "waiting_music_enabled": False}, "live"),
    ({"waiting_audio_mode": "file", "waiting_audio_file": "音乐/自选.ogg", "waiting_music_enabled": True}, "file"),
])
def test_waiting_audio_load_save_and_switch_mode(tmp_path, settings, expected):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(settings))
    config = Config.load(path)
    assert config.waiting_audio_mode == expected
    config.save(path)
    assert "waiting_music_enabled" not in json.loads(path.read_text())
    config = Config.load(path)
    config.waiting_audio_mode = "music"
    with pytest.raises(ValueError, match="选片声音"):
        config.validate()


def test_old_settings_do_not_opt_into_diagnostic_capture_or_hide_descriptions(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"advanced_settings": False, "collect_battle_samples": True,
                                "organize_obs_sources": False}))
    config = Config.load(path)
    assert config.show_setting_descriptions and not config.battle_sample_debug
    config.show_setting_descriptions = False
    config.battle_sample_debug = True
    config.save(path)
    assert not {"advanced_settings", "collect_battle_samples", "organize_obs_sources"} & json.loads(path.read_text()).keys()
    restored = Config.load(path)
    assert not restored.show_setting_descriptions and restored.battle_sample_debug


def test_diagnostics_use_rules_from_the_loaded_model():
    from splatreplay.monitor_presenter import calibration_coverage, score_rows
    from splatreplay.vision import BUILTIN_MODEL, open_adapter

    model = open_adapter(BUILTIN_MODEL)
    assert model.ready
    assert "塔楼、鱼虎、区域、蛤蜊、涂地" in calibration_coverage(model.rules)
    scores = {"death_respawn_countdown/respawn_text_variants": .86, "kill_notifications": .73}
    death, kill = score_rows(scores, model.rules, model.notification_config, learned=True)
    assert "倒计时文字" in death[0] and death[1:3] == ["0.860", "0.500"]
    assert kill[:3] == ["本人击倒通知", "0.730", "0.500"]
    assert all("连续 2 帧" in row[3] for row in (death, kill))
