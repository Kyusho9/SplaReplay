from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
import sys
from pathlib import Path

from .image_files import read_image, write_image
from .platform_labels import CREDENTIAL_STORE
from .config import Config


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def ensure_config(path):
    p = Path(path).resolve()
    if not p.exists():
        cfg = Config.for_new_file(p)
        cfg.save(p)
    return Config.load(p)


def doctor():
    result = {"platform": platform.platform(), "machine": platform.machine(), "python": sys.version.split()[0],
              "executable": sys.executable, "target_mac": platform.system() == "Darwin" and platform.machine() == "arm64",
              "obs_running": "未查询运行实例；连接检查使用 inspect 命令"}
    info = Path("/Applications/OBS.app/Contents/Info.plist")
    if platform.system() == "Darwin" and info.exists():
        result["installed_obs_version"] = plistlib.loads(info.read_bytes()).get("CFBundleShortVersionString")
    config = Path.home() / "Library/Application Support/obs-studio/plugin_config/obs-websocket/config.json"
    if os.name == "nt":
        config = Path(os.environ.get("APPDATA", Path.home()/"AppData"/"Roaming"))/"obs-studio/plugin_config/obs-websocket/config.json"
        result["windows_x64"] = platform.machine().lower() in {"amd64", "x86_64"}
    if config.exists():
        data = json.loads(config.read_text(encoding="utf-8"))
        result["saved_websocket_settings"] = {k: data.get(k) for k in ("server_enabled", "server_port", "auth_required")}
    emit(result)


def parser():
    p = argparse.ArgumentParser(prog="splatreplay", description="SplaReplay · 本机 OBS 自动赛后回放助手")
    p.add_argument("--config", default="config/local.json", help="无密码 JSON 配置")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="创建本地配置（不覆盖）")
    sub.add_parser("doctor", help="只读本机环境检查，不连接 OBS")
    sub.add_parser("gui", help="打开简体中文控制界面")
    sub.add_parser("inspect", help="连接 OBS 并只读检查场景、源、推流与缓冲状态")
    sub.add_parser("setup-test", help="明确创建独立命名的测试回放场景/媒体源，不开播、不切场景")
    run = sub.add_parser("run", help="实时固定源识别")
    run.add_argument("--mode", choices=["observe", "auto"], default="observe")
    shot = sub.add_parser("screenshot", help="保存所选原始源截图，不改变场景")
    shot.add_argument("output", type=Path)
    off = sub.add_parser("offline", help="本地录像媒体时间分析，完全不连接 OBS")
    off.add_argument("video", type=Path)
    off.add_argument("--output", type=Path, required=True)
    off.add_argument("--fps", type=float, default=5.)
    battle = sub.add_parser("battle-analysis", help="从归档采样和事件日志生成本地逐次交手报告")
    battle.add_argument("batch", type=Path)
    battle.add_argument("--output", type=Path, required=True)
    battle.add_argument("--overview", action="store_true", help="将本次分析关联至概览页的历史对局")
    battle.add_argument("--review", type=Path, help="已核对的阵容和画面读数，默认使用批次中的 review.json")
    battle.add_argument("--rechecks", type=Path, help="三局或单局整局回测结果目录")
    sub.add_parser("simulate", help="无 OBS 的确定性控制链演练，使用合成测试视频")
    cal = sub.add_parser("calibrate", help="以真实截图和归一化 ROI 建立模板")
    cal.add_argument("image", type=Path)
    cal.add_argument("--game-roi", type=float, nargs=4, metavar=("X", "Y", "W", "H"))
    cal.add_argument("--kind", choices=["death", "match_end", "match_start", "match_active", "lobby",
                                      "player_alive", "results_personal", "results_team",
                                      "results_exit", "results_skip", "match_intro"])
    cal.add_argument("--roi", type=float, nargs=4)
    cal.add_argument("--name")
    cal.add_argument("--evidence-group", default="primary")
    cal.add_argument("--threshold", type=float, default=.93)
    export = sub.add_parser("diagnostics", help="导出本项目脱敏诊断，不包含录像和 OBS 服务设置")
    export.add_argument("output", type=Path)
    export.add_argument("--match", action="append", dest="matches", help="仅导出指定对局，可重复指定；默认最近三局")
    export.add_argument("--no-general", action="store_true", help="排除不属于具体对局的一般运行日志")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            doctor()
            return 0
        if args.command == "simulate":
            from .simulation import run_simulation
            emit(run_simulation())
            return 0
        if args.command == "battle-analysis":
            from .battle_analysis import analyze_batch
            from .battle_profile import sample_rate
            cfg = Config.load(args.config) if Path(args.config).is_file() else Config()
            emit(analyze_batch(args.batch, args.output, args.review, args.rechecks, publish=args.overview,
                               rate=sample_rate(cfg.effective_sampling_mode, cfg.sample_fps), window=cfg.multikill_window))
            return 0
        if args.command == "gui":
            from .gui import launch
            return launch(args.config)
        cfg = ensure_config(args.config)
        if args.command == "init":
            emit({"config": str(Path(args.config).resolve()), "password": f"界面可选择保存至{CREDENTIAL_STORE}，CLI 使用环境变量 OBS_WEBSOCKET_PASSWORD"})
        elif args.command == "offline":
            from .offline import analyze
            emit(analyze(args.video, cfg.path(cfg.calibration_path), args.output, args.fps,
                         window_seconds=cfg.multikill_window, min_kills=cfg.multikill_min,
                         clip_seconds=cfg.buffer_seconds, post_seconds=cfg.post_roll))
        elif args.command == "calibrate":
            from .calibration import add_template, create_calibration
            frame = read_image(str(args.image))
            if frame is None:
                raise ValueError("无法读取校准截图")
            path = cfg.path(cfg.calibration_path)
            if args.game_roi:
                emit(create_calibration(path, frame, args.game_roi))
            if args.kind:
                if not args.roi:
                    raise ValueError("添加模板需要 --roi X Y W H")
                emit(add_template(path, frame, args.kind, args.roi, name=args.name,
                                  threshold=args.threshold, evidence_group=args.evidence_group))
            if not args.kind and not args.game_roi:
                raise ValueError("需要 --game-roi 创建校准或 --kind 与 --roi 添加模板")
        elif args.command == "diagnostics":
            from .diagnostics import export
            emit({"archive": export(cfg, args.output, match_ids=args.matches, include_general=not args.no_general)})
        else:
            from .runtime import Runtime
            runtime = Runtime(cfg)
            try:
                inventory = runtime.connect(inspect_only=args.command != "run")
                if args.command == "inspect":
                    emit(inventory)
                elif args.command == "setup-test":
                    from .setup_obs import create_test_scene
                    emit(create_test_scene(runtime.client, cfg))
                elif args.command == "screenshot":
                    from .obs import screenshot
                    if not cfg.source_name:
                        raise ValueError("请先配置 source_name")
                    if args.output.exists():
                        raise ValueError("输出已存在，拒绝覆盖截图")
                    frame, at, elapsed = screenshot(runtime.client, cfg.source_name, cfg.capture_width)
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    if not write_image(str(args.output), frame):
                        raise ValueError("无法写入截图")
                    emit({"path": args.output.resolve(), "observed_at": at, "capture_ms": elapsed * 1000})
                elif args.command == "run":
                    if runtime.battle_samples is not None:
                        print("调试模式已开启，将在本机保存战况样本。", flush=True)
                    print("从指定原始源持续观察；Ctrl+C 停止。自动模式必须通过全部实机检查。", flush=True)
                    runtime.run(args.mode)
            finally:
                runtime.close()
        return 0
    except KeyboardInterrupt:
        print("已请求退出并恢复临时状态。", file=sys.stderr)
        return 130
    except Exception as exc:
        # Deliberately no network traceback: authentication material stays private.
        print(f"SplaReplay：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
