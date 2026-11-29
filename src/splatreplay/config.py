"""Small, non-secret JSON configuration. Relative paths are anchored to the config file's parent."""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .platform_labels import CREDENTIAL_STORE
from .interface_colors import DEFAULT_CUSTOM_COLOR, DEFAULT_PRESET, PRESET_LABELS, SCHEME_LABELS
from .visual_themes import DEFAULT_THEME, THEMES


FULL_RECORDING_HELP = (
    "默认关闭。平时复盘建议开启，由助手按局启动和停止 OBS 录制。\n"
    "如果你用 OBS 连续录制整场直播，请保持关闭，在 OBS 中手动录制。"
)
FULL_RECORDING_BRIEF = "默认关闭，复盘建议开启。用 OBS 连续录制整场直播时请保持关闭。"
FULL_RECORD_END_LABELS = {
    "personal_results": "个人成绩（推荐）",
    "match_end": "比赛结束",
}

DEFAULT_RECORDING_DIR = Path.home() / ("Videos" if os.name == "nt" else "Movies") / "SplaReplay"

ANALYSIS_EFFECTS = {"off": (0, 0, 0), "soft": (1, 1, 0), "standard": (2, 2, 1), "intense": (3, 3, 3)}


def managed_media_root(directory: Path) -> Path:
    """The dedicated app folder is already a namespace. Keep legacy shared roots intact."""
    return directory if directory.name.casefold() == "splareplay" else directory / "SplaReplay"


def recording_directory_help(root: Path, favorites_override: Path | None) -> str:
    location = ("当前目录下" if managed_media_root(root) == root else "当前目录的 SplaReplay 子文件夹下")
    contents = "整局和片段" if favorites_override else "整局、片段和收藏"
    favorites = f"收藏将单独保存到 {favorites_override}。" if favorites_override else ""
    return (f"OBS 的普通录像和回放缓冲先写入此目录。助手将{contents}归档到{location}，"
            f"手动录制的文件留在原位。{favorites}")


AUTO_FAVORITE_MAX_KILLS = 20
# Offer practical limits for new settings. Keep larger existing retention and
# recording limits editable so opening a dialog cannot shorten a user's archive.
PREFERRED_SETTING_MAX = {
    "results_skip_delay_seconds": 15, "full_record_results_timeout_seconds": 120,
    "full_record_max_seconds": 1800, "retention_matches": 1000,
    "retention_days": 730, "retention_gb": 4096,
}


def replay_buffer_requirements(multikill_window, highlight_pre_roll, death_pre_roll, post_roll, multikill_min=2):
    """Seconds needed for the entire first eligible chain and one ordinary death, including headroom."""
    first_window = (multikill_min - 1) * multikill_window + highlight_pre_roll + post_roll + 1
    return first_window, death_pre_roll + post_roll + 1


def replay_buffer_advice(buffer_seconds, multikill_window, highlight_pre_roll, death_pre_roll,
                         post_roll, multikill_min=2):
    """Describe first-save coverage using the draft settings, even before validation."""
    event_minimum = multikill_window + post_roll + 1
    if event_minimum > buffer_seconds:
        longest_gap = buffer_seconds - post_roll - 1
        alternative = (f"将相邻击杀间隔调至 {longest_gap:g} 秒以内"
                       if longest_gap >= 1 else "缩短事件后保留时间及相邻击杀间隔")
        return (f"当前缓冲长度为 {buffer_seconds:g} 秒。请{alternative}，"
                f"或将 OBS 与回放助手的缓冲长度都调至至少 {event_minimum:g} 秒。")
    first_window, death_window = replay_buffer_requirements(
        multikill_window, highlight_pre_roll, death_pre_roll, post_roll, multikill_min)
    details = []
    if first_window > buffer_seconds:
        details.append(f"若每两杀都相隔 {multikill_window:g} 秒，录全前 {multikill_min:g} 杀及起手画面建议 "
                       f"{first_window:g} 秒缓冲。可缩短击杀间隔或前后保留时间。")
    if death_window > buffer_seconds:
        details.append(f"录全阵亡前后画面建议 {death_window:g} 秒缓冲。")
    if not details:
        details.append(f"按当前间隔，前 {multikill_min:g} 杀连同前后画面预计需要 {first_window:g} 秒缓冲。")
    return f"单次缓冲 {buffer_seconds:g} 秒。{''.join(details)}后续连杀可用重叠录像拼接。"


@dataclass
class Config:
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    remember_password: bool = False
    setup_completed: bool = False
    advanced_debug: bool = field(default=False, kw_only=True)
    show_setting_descriptions: bool = field(default=True, kw_only=True)
    ui_color_preset: str = field(default=DEFAULT_PRESET, kw_only=True)
    ui_custom_color: str = field(default=DEFAULT_CUSTOM_COLOR, kw_only=True)
    ui_scheme: str = field(default="system", kw_only=True)
    sidebar_weapon_enabled: bool = field(default=True, kw_only=True)
    sidebar_weapon_follow_match: bool = field(default=True, kw_only=True)
    artwork_pack_path: str = field(default="", kw_only=True)
    sidebar_image_path: str = field(default="", kw_only=True)
    battle_sample_debug: bool = field(default=False, kw_only=True)
    battle_sampling_mode: str = field(default="auto", kw_only=True)
    sync_obs_buffer: bool = field(default=True, kw_only=True)
    source_name: str = ""
    live_scene: str = ""
    replay_scene: str = ""
    media_input: str = ""
    calibration_path: str = "calibration/profile.json"
    data_dir: str = "data"
    replay_save_dir: str = ""
    favorites_dir: str = ""
    auto_favorite_multikill: bool = field(default=True, kw_only=True)
    auto_favorite_min_kills: int = field(default=3, kw_only=True)
    auto_favorite_manual: bool = field(default=True, kw_only=True)
    retention_matches: int = 50
    retention_gb: float = 0.0
    retention_days: int = 0
    retention_policy: str = "oldest"
    cleanup_merged_cache: bool = True
    capture_width: int = 960
    sample_fps: float = 5.0
    buffer_seconds: float = 15.0
    post_roll: float = 2.0
    multikill_window: float = 8.0
    multikill_min: int = 2
    record_death_clips: bool = field(default=True, kw_only=True)
    play_death_fillers: bool = field(default=True, kw_only=True)
    highlight_pre_roll: float = 3.0
    death_pre_roll: float = 5.0
    multikill_max_span: float = 120.0
    max_clips: int = 3
    max_clip_seconds: float = 60.0
    max_playback_seconds: float = 45.0
    results_required: bool = True
    results_hold_seconds: float = 2.5
    results_skip_delay_seconds: float = 3.0
    record_full_matches: bool = False
    full_record_end: str = "personal_results"
    full_record_results_timeout_seconds: float = 90.0
    full_record_max_seconds: float = 1800.0
    loop_replays: bool = False
    replay_session_seconds: float = 600.0
    wait_for_intro: bool = True
    intro_wait_seconds: float = 8.0
    transitions_enabled: bool = True
    transition_sound_enabled: bool = True
    transition_sound_volume: float = .35
    transition_sound_monitor: bool = True
    transition_sound_mode: str = "builtin"
    transition_voice_dir: str = ""
    waiting_audio_mode: str = "live"
    waiting_audio_file: str = ""
    waiting_music_volume: float = .2
    transition_color_mode: str = "random"
    transition_color_theme: str = DEFAULT_THEME
    replay_badge_enabled: bool = True
    overlay_input: str = "SplaReplay 墨汁转场"
    save_timeout: float = 12.0
    input_timeout: float = 2.0
    live_audio_inputs: list[str] = field(default_factory=list)
    duck_multiplier: float = 0.15
    source_activity_verified: bool = False
    buffer_duration_verified: bool = False
    buffer_exclusive_verified: bool = False
    audio_verified: bool = False
    allow_streaming: bool = False
    guard_required: bool = True
    _base_dir: Path = field(default_factory=Path.cwd, repr=False, compare=False)
    _observed_replay_dir: Path | None = field(default=None, repr=False, compare=False)

    analysis_track_style: str = "ink"
    analysis_effect_preset: str = "standard"
    analysis_rings: int = 2
    analysis_sparks: int = 2
    analysis_shake: int = 1

    def analysis_visuals(self):
        rings, sparks, shake = ANALYSIS_EFFECTS.get(
            self.analysis_effect_preset, (self.analysis_rings, self.analysis_sparks, self.analysis_shake)
        )
        return {"style": self.analysis_track_style, "rings": rings, "sparks": sparks, "shake": shake}

    def __post_init__(self):
        if self.battle_sampling_mode == "auto" and self.sample_fps != 5:
            self.battle_sampling_mode = "custom"

    def path(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else self._base_dir / p

    @property
    def effective_sampling_mode(self):
        if self.battle_sampling_mode == "auto" and self.sample_fps != 5:
            return "custom"
        return self.battle_sampling_mode

    @property
    def recognition_fps(self):
        from .battle_profile import sample_rate
        return sample_rate(self.effective_sampling_mode, self.sample_fps).live

    @property
    def recording_directory(self) -> Path | None:
        """One media root; the journal/data directory is deliberately separate."""
        if self.replay_save_dir.strip():
            return self.path(self.replay_save_dir).resolve()
        return self._observed_replay_dir

    @property
    def favorite_directory(self) -> Path:
        if self.favorites_dir:
            return self.path(self.favorites_dir)
        if self.recording_directory:
            return managed_media_root(self.recording_directory) / "收藏"
        # Offline legacy projects still know where their existing favorites are.
        return self.path(self.data_dir) / "favorites"

    @property
    def playback_limit(self) -> float:
        # max_playback_seconds limits selected CONTENT, not animation/handshake
        # overhead. The independent guard uses the same bounded wall-clock limit.
        if self.loop_replays:
            return self.replay_session_seconds
        return min(self.replay_session_seconds, self.max_playback_seconds + 3 * (self.max_clips + 1) + 5)

    def validate(self) -> None:
        from .battle_profile import MODES
        if not isinstance(self.ui_scheme, str) or self.ui_scheme not in SCHEME_LABELS:
            raise ValueError("请选择有效的界面明暗模式")
        if not isinstance(self.ui_color_preset, str) or self.ui_color_preset not in PRESET_LABELS:
            raise ValueError("请选择有效的界面配色")
        if not isinstance(self.ui_custom_color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", self.ui_custom_color):
            raise ValueError("自定义界面颜色需要是六位十六进制色值，例如 #49b99b")
        if self.battle_sampling_mode not in MODES:
            raise ValueError("请选择有效的战况采样档位")
        # The application controls the OBS instance on this Mac only.
        if self.obs_host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("首版仅允许连接本机 OBS")
        ranges = {"obs_port": (1, 65535), "capture_width": (320, 1920), "sample_fps": (1, 15),
                  "buffer_seconds": (5, 60), "post_roll": (0, 10), "multikill_window": (1, 30),
                  "multikill_min": (2, 8), "max_clips": (1, 10), "max_playback_seconds": (5, 120),
                  "highlight_pre_roll": (0, 10), "death_pre_roll": (0, 10), "multikill_max_span": (8, 120),
                  "max_clip_seconds": (1, 120), "retention_matches": (1, 10000),
                  "retention_gb": (0, 100000), "retention_days": (0, 36500),
                  "auto_favorite_min_kills": (1, AUTO_FAVORITE_MAX_KILLS),
                  "save_timeout": (2, 30), "input_timeout": (.5, 5), "duck_multiplier": (0, 1),
                  "results_hold_seconds": (0, 10), "results_skip_delay_seconds": (0, 30),
                  "full_record_max_seconds": (300, 7200), "replay_session_seconds": (45, 1800),
                  "full_record_results_timeout_seconds": (10, 180),
                  "intro_wait_seconds": (1, 10), "transition_sound_volume": (0, 1),
                  "waiting_music_volume": (0, 1)}
        for name, (low, high) in ranges.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name} 必须在 {low}～{high} 之间")
        for name in ("obs_port", "capture_width", "multikill_min", "max_clips", "retention_matches",
                     "retention_days", "auto_favorite_min_kills"):
            if not isinstance(getattr(self, name), int):
                raise ValueError(f"{name} 必须是整数")
        if self.multikill_window + self.post_roll + 1 > self.buffer_seconds:
            raise ValueError(replay_buffer_advice(self.buffer_seconds, self.multikill_window, self.highlight_pre_roll,
                                                 self.death_pre_roll, self.post_roll, self.multikill_min))
        if self.multikill_max_span < self.highlight_pre_roll + self.post_roll + self.multikill_window:
            raise ValueError("连杀片段上限应覆盖前后画面和至少一个相邻击杀间隔")
        if len(self.live_audio_inputs) > 15 or len(set(self.live_audio_inputs)) != len(self.live_audio_inputs):
            raise ValueError("实时音源最多 15 个，不能重复（另留一个位置恢复回放媒体源）")
        for value in (self.source_name, self.live_scene, self.replay_scene, self.media_input,
                      self.overlay_input, *self.live_audio_inputs):
            if not isinstance(value, str) or len(value) > 256 or "\n" in value:
                raise ValueError("源/场景名称无效")
        if not self.overlay_input.strip() or self.overlay_input in {self.source_name, self.media_input}:
            raise ValueError("墨汁转场必须使用独立的源名称")
        if (not isinstance(self.transition_color_mode, str)
                or self.transition_color_mode not in {"random", "fixed"}):
            raise ValueError("转场配色模式必须是随机轮换或固定配色")
        if (not isinstance(self.transition_color_theme, str)
                or self.transition_color_theme not in THEMES):
            raise ValueError("转场配色不存在，请在回放外观中重新选择")
        if self.analysis_track_style not in ("comet", "ink") or self.analysis_effect_preset not in (*ANALYSIS_EFFECTS, "custom"):
            raise ValueError("请重新选择对战分析室的轨迹样式和特效强度")
        if any(type(n) is not int or not 0 <= n <= 3 for n in (self.analysis_rings, self.analysis_sparks, self.analysis_shake)):
            raise ValueError("对战分析室特效强度应在 0 到 3 之间")
        if self.retention_policy not in ("oldest", "full_first"):
            raise ValueError("请选择有效的自动清理顺序")
        if self.transition_sound_mode not in ("bundled", "builtin", "voices", "pack"):
            raise ValueError("转场音效配置无效")
        if not isinstance(self.waiting_audio_mode, str) or self.waiting_audio_mode not in {"live", "file", "silent"}:
            raise ValueError("请选择有效的选片声音")
        if not isinstance(self.waiting_audio_file, str) or any(c in self.waiting_audio_file for c in ("\0", "\n")):
            raise ValueError("选片音频文件路径无效")
        if self.waiting_audio_mode == "file" and not self.waiting_audio_file.strip():
            raise ValueError("请先选择选片时循环播放的音频文件")
        if not isinstance(self.full_record_end, str) or self.full_record_end not in FULL_RECORD_END_LABELS:
            raise ValueError("整局录制结束点必须是比赛结束或个人成绩出现")
        if (not isinstance(self.transition_voice_dir, str) or "\0" in self.transition_voice_dir
                or "\n" in self.transition_voice_dir):
            raise ValueError("角色语音目录必须是有效路径")
        if self.transition_sound_mode == "voices" and not self.transition_voice_dir.strip():
            raise ValueError("随机角色语音需要先选择素材目录")
        for value in (self.calibration_path, self.data_dir):
            if not isinstance(value, str) or not value or "\0" in value:
                raise ValueError("校准与数据目录必须是有效路径")
        for value in (self.replay_save_dir, self.favorites_dir, self.artwork_pack_path, self.sidebar_image_path):
            if not isinstance(value, str) or "\0" in value or "\n" in value:
                raise ValueError("录像、收藏与本地素材路径必须有效")
        for f in fields(self):
            if isinstance(f.default, bool) and not isinstance(getattr(self, f.name), bool):
                raise ValueError(f"{f.name} 必须是布尔值")

    @classmethod
    def for_new_file(cls, path):
        directory = Path(path).expanduser().resolve().parent
        relative = Path("..") if directory.name == "config" else Path(".")
        return cls(_base_dir=directory, replay_save_dir=str(DEFAULT_RECORDING_DIR),
                   data_dir=(relative / "data").as_posix(),
                   calibration_path=(relative / "calibration/profile.json").as_posix())

    @classmethod
    def load(cls, path: str | Path) -> Config:
        p = Path(path).expanduser().resolve()
        data = json.loads(p.read_text(encoding="utf-8"))
        # These switches controlled different behavior. Neither showing all controls
        # nor having once collected samples opts a user into the new preferences.
        for old_key in ("advanced_settings", "collect_battle_samples", "organize_obs_sources"):
            data.pop(old_key, None)
        if "waiting_music_enabled" in data and not isinstance(data["waiting_music_enabled"], bool):
            raise ValueError("waiting_music_enabled 必须是布尔值")
        legacy_music = data.pop("waiting_music_enabled", None)
        if data.get("waiting_audio_mode") == "music" or (
            "waiting_audio_mode" not in data and legacy_music is not None
        ):
            data["waiting_audio_mode"] = "silent" if legacy_music is False else "live"
        allowed = {f.name for f in fields(cls) if not f.name.startswith("_")}
        if set(data) - allowed:
            raise ValueError(f"配置含未知字段（密码不能写入配置，请使用界面、{CREDENTIAL_STORE}或环境变量）")
        if data.get("transition_sound_mode") == "bundled":
            data["transition_sound_mode"] = "builtin"
        if "battle_sampling_mode" not in data and data.get("sample_fps", 5) != 5:
            data["battle_sampling_mode"] = "custom"
        old_kills = data.get("auto_favorite_min_kills")
        if type(old_kills) is int and AUTO_FAVORITE_MAX_KILLS < old_kills <= 99:
            data["auto_favorite_min_kills"] = AUTO_FAVORITE_MAX_KILLS
        cfg = cls(**data, _base_dir=p.parent)
        cfg.validate()
        return cfg

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if not k.startswith("_")}

    def save(self, path: str | Path) -> None:
        self.validate()
        p = Path(path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        # Preserve path meaning if a GUI saves the same configuration elsewhere.
        data = self.to_dict()
        if p.parent != self._base_dir:
            for key in ("calibration_path", "data_dir", "replay_save_dir", "favorites_dir",
                        "transition_voice_dir", "waiting_audio_file", "artwork_pack_path", "sidebar_image_path"):
                if data[key]:
                    data[key] = str(self.path(data[key]))
        temp = p.with_suffix(p.suffix + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(p)
        self._base_dir = p.parent
