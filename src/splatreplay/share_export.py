"""Bounded local GIF / MP4 exports. Source media is always read-only."""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import errno
import math
import os
from pathlib import Path
import re
import queue
import shutil
import subprocess
import tempfile
import threading
import time


BACKGROUND_PROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ENCODE_SLOT = threading.BoundedSemaphore(1)


class ExportError(ValueError):
    pass


class ExportCancelled(ExportError):
    pass


def ffmpeg_binary() -> str:
    candidate = shutil.which("ffmpeg")
    if candidate:
        return candidate
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise ExportError("视频导出组件尚未安装，请在项目中运行 uv sync --frozen 后重开回放助手。") from exc


def _identity(path: Path) -> tuple:
    try:
        value = path.stat()
    except FileNotFoundError as exc:
        raise ExportError("原视频已不存在，请刷新回放资料库后重新选择") from exc
    except PermissionError as exc:
        raise ExportError("没有读取原视频的权限，请确认文件位置及访问权限") from exc
    if not path.is_file() or value.st_size <= 0:
        raise ExportError("原视频不存在或为空")
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    width: int
    height: int
    fps: float
    duration: float
    has_audio: bool
    start_time: float
    size: int
    identity: tuple


@dataclass(frozen=True)
class ExportOptions:
    kind: str = "gif"
    start: float = 0.
    end: float = 6.
    fps: int = 24
    height: int = 720
    gif_width: int = 480
    colors: int = 128


@dataclass(frozen=True)
class ExportPlan:
    options: ExportOptions
    width: int
    height: int
    fps: float
    duration: float
    video_bps: int
    audio_bps: int
    estimated_bytes: int
    estimate_low: int
    estimate_high: int


def make_plan(info: MediaInfo, options: ExportOptions) -> ExportPlan:
    if options.kind not in {"gif", "video"}:
        raise ExportError("请选择 GIF 或压缩视频")
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
           for x in (options.start, options.end)):
        raise ExportError("导出起止时间无效")
    if not 0 <= options.start < options.end <= info.duration + .001:
        raise ExportError("导出范围必须位于原视频内，结束时间要晚于开始时间")
    duration = options.end - options.start
    if duration < .1:
        raise ExportError("请至少保留 0.1 秒画面")
    if options.kind == "gif":
        if options.fps not in (15, 24, 30, 50) or options.gif_width not in (320, 480, 640) or options.colors not in (64, 128, 256):
            raise ExportError("GIF 参数无效")
        if duration > 30.001:
            raise ExportError("GIF 最多转换 30 秒，请缩短开始／结束范围；较长内容可使用压缩视频")
        scale = min(1., options.gif_width / info.width)
    else:
        if options.fps not in (24, 30, 45, 50, 60) or options.height not in (360, 480, 720, 1080):
            raise ExportError("视频分辨率或帧率无效")
        scale = min(1., options.height / info.height)
    width, height = max(2, int(info.width*scale)//2*2), max(2, int(info.height*scale)//2*2)
    fps = min(float(options.fps), info.fps)
    if fps <= 0:
        raise ExportError("无法确认原视频帧率")
    if options.kind == "gif":
        # GIF has no target bitrate. Give a deliberately broad content-sensitive
        # range instead of pretending it has MP4-style size control.
        pixels = width * height * fps * duration
        factor = {64: .75, 128: 1., 256: 1.3}[options.colors]
        low, high = int(pixels*.01*factor + 4096), int(pixels*.85*factor + 4096)
        return ExportPlan(options, width, height, fps, duration, 0, 0, (low+high)//2, low, high)
    base = {360: 600_000, 480: 950_000, 720: 1_800_000, 1080: 3_600_000}[options.height]
    target = int(base*(height/options.height)**2*math.sqrt(fps/30))
    audio = 96_000 if info.has_audio else 0
    # Avoid selecting a bitrate far above a source that is already compact.
    source_bps = info.size * 8 / info.duration
    target = max(100_000, min(target, int(source_bps*.85)-audio))
    estimate = round((target + audio)*duration/8*1.03 + 4096)
    return ExportPlan(options, width, height, fps, duration, target, audio,
                      estimate, round(estimate*.65), round(estimate*1.25))


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise ExportCancelled("已取消导出")


@contextmanager
def _encoding_slot(cancel):
    # Multiple open sharing dialogs must not multiply CPU pressure on live
    # recognition and playback. Waiting jobs remain cancellable.
    while not _ENCODE_SLOT.acquire(timeout=.1):
        _cancelled(cancel)
    try:
        _cancelled(cancel)
        yield
    finally:
        _ENCODE_SLOT.release()


def _run(command: list[str], cancel: threading.Event | None, progress=None, *, seconds=1., timeout=90.) -> tuple[str, float]:
    """Read progress without blocking cancellation on a pipe readline."""
    _cancelled(cancel)
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=errors, creationflags=BACKGROUND_PROCESS_FLAGS)
        # Windows select() accepts sockets only. Drain the child pipe on a reader thread so
        # cancellation, progress and deadlines also work while FFmpeg is silent.
        lines = queue.SimpleQueue()

        def read_output():
            try:
                for line in process.stdout:
                    if line.startswith(b"out_time_us="):
                        lines.put(line)
            finally:
                lines.put(None)

        reader = threading.Thread(target=read_output, name="ffmpeg-progress", daemon=True)
        reader.start()
        elapsed = 0.
        started = time.monotonic()

        try:
            eof = False
            while not eof or process.poll() is None:
                _cancelled(cancel)
                if time.monotonic()-started > timeout:
                    raise ExportError("导出耗时超出本次上限，已停止；请缩短范围或降低分辨率后重试")
                try:
                    line = lines.get(timeout=.1)
                except queue.Empty:
                    continue
                if line is None:
                    eof = True
                    continue
                try:
                    elapsed = max(elapsed, int(line.partition(b"=")[2]) / 1_000_000)
                except ValueError:
                    continue
                if progress:
                    progress(min(.99, elapsed / max(.001, seconds)))
            _cancelled(cancel)
            errors.seek(0, 2)
            size = errors.tell()
            errors.seek(max(0, size-32768))
            detail = errors.read().decode("utf-8", errors="replace")
            if process.returncode != 0:
                raise ExportError("视频处理失败：" + (detail.strip()[-900:] or f"进程代码 {process.returncode}"))
            return detail, elapsed
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            reader.join()
            process.stdout.close()


def probe_media(path: str | Path, cancel: threading.Event | None = None, *, binary=None) -> MediaInfo:
    path = Path(path).expanduser().resolve()
    identity = _identity(path)
    _cancelled(cancel)
    binary = binary or ffmpeg_binary()
    # A stream-copy null pass inspects packets and their actual timestamps with
    # no pixel decode. This avoids treating an MOV's positive start offset as
    # extra playable content and handles VFR more accurately than frame_count/fps.
    command = [binary, "-hide_banner", "-nostdin", "-threads", "2", "-i", str(path),
               "-map", "0:v:0", "-c:v", "copy", "-an", "-progress", "pipe:1", "-nostats", "-f", "null", "-"]
    detail, packet_duration = _run(command, cancel, timeout=90.)
    video = next((line for line in detail.splitlines() if "Stream #0:" in line and "Video:" in line), "")
    size = re.search(r"(?:, |\s)(\d{2,5})x(\d{2,5})(?:[ ,\[])", video)
    fps = re.search(r"([\d.]+) fps", video) or re.search(r"([\d.]+) tbr", video)
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", detail)
    start = re.search(r"start: (-?[\d.]+)", detail)
    if not size or not fps or not duration:
        raise ExportError("无法读取原视频的尺寸、帧率或时长")
    raw_duration = int(duration[1])*3600 + int(duration[2])*60 + float(duration[3])
    start_time = float(start[1]) if start else 0.
    rate = float(fps[1])
    playable = packet_duration if packet_duration > 0 else raw_duration-max(0., start_time)
    # Copy's last DTS can trail the final frame by reorder delay. Container
    # duration is preferable only when it agrees closely with the packet span.
    # MOV variants disagree about whether Duration includes the start offset.
    # Select the interpretation supported by the actual packet pass.
    normalized = min((raw_duration, raw_duration-max(0., start_time)),
                     key=lambda value: abs(value-playable))
    if abs(normalized-playable) <= max(.25, 4/max(rate, 1)):
        playable = normalized
    if not all(math.isfinite(x) for x in (playable, rate, start_time)) or not .1 <= playable <= 24*3600 or not .1 <= rate <= 240:
        raise ExportError("原视频的时间信息不适合导出")
    _cancelled(cancel)
    if _identity(path) != identity:
        raise ExportError("读取期间原视频发生变化，请重新选择")
    return MediaInfo(path, int(size[1]), int(size[2]), rate, playable,
                     any("Stream #0:" in line and "Audio:" in line for line in detail.splitlines()),
                     start_time, identity[2], identity)


def _publish(temporary: Path, destination: Path, cancel):
    """Publish exclusively; an existing file can never be replaced."""
    _cancelled(cancel)
    try:
        if os.name == "nt":
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination)
        return
    except FileExistsError as exc:
        raise ExportError("目标文件已存在，请换一个新文件名") from exc
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EXDEV}:
            raise
    # FAT/exFAT destinations may not support hard links. Reserve the new name
    # exclusively and remove only our inode if copying or cancellation fails.
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    owned = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as output, temporary.open("rb") as source:
            while block := source.read(1024*1024):
                _cancelled(cancel)
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        try:
            actual = destination.lstat()
            if actual.st_dev == owned.st_dev and actual.st_ino == owned.st_ino:
                destination.unlink()
        except FileNotFoundError:
            pass
        raise


def export_media(info: MediaInfo, options: ExportOptions, destination: str | Path,
                 cancel: threading.Event | None = None, progress=None, *, binary=None) -> dict:
    plan = make_plan(info, options)
    destination = Path(destination).expanduser().absolute()
    expected_suffix = ".gif" if options.kind == "gif" else ".mp4"
    if destination.suffix.lower() != expected_suffix:
        raise ExportError(f"请选择 {expected_suffix} 文件名")
    if destination.exists() or destination.is_symlink() or destination.resolve() == info.path:
        raise ExportError("不能覆盖原视频或已有文件，请选择新的文件名")
    if not destination.parent.is_dir():
        raise ExportError("目标文件夹不存在")
    if _identity(info.path) != info.identity:
        raise ExportError("原视频已变化，请重新打开导出窗口")
    binary = binary or ffmpeg_binary()
    with _encoding_slot(cancel), tempfile.TemporaryDirectory(prefix=".splareplay-export-", dir=destination.parent) as work:
        if _identity(info.path) != info.identity:
            raise ExportError("原视频已变化，请重新打开导出窗口")
        output = Path(work) / ("output" + expected_suffix)
        base = [binary, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-threads", "2",
                "-filter_threads", "1", "-filter_complex_threads", "1", "-ss", f"{options.start:.6f}", "-i", str(info.path)]
        length = ["-t", f"{plan.duration:.6f}"]
        visual = f"setpts=PTS-STARTPTS,fps={plan.fps:.8f},scale={plan.width}:{plan.height}:flags=lanczos"
        end = ["-threads", "2", "-progress", "pipe:1", "-nostats"]
        if options.kind == "gif":
            palette = Path(work) / "palette.png"
            first = base + length + ["-map", "0:v:0", "-an", "-vf", visual + f",palettegen=max_colors={options.colors}:stats_mode=diff",
                                     "-frames:v", "1"] + end + [str(palette)]
            _run(first, cancel, lambda x: progress(x*.3) if progress else None,
                 seconds=plan.duration, timeout=max(60, plan.duration*15))
            second = base + ["-i", str(palette)] + length + ["-filter_complex",
                f"[0:v:0]{visual}[v];[v][1:v:0]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle[out]",
                "-map", "[out]", "-an", "-loop", "0", "-gifflags", "+transdiff"] + end + [str(output)]
            _run(second, cancel, lambda x: progress(.3+x*.65) if progress else None,
                 seconds=plan.duration, timeout=max(60, plan.duration*15))
        else:
            command = base + length + ["-map", "0:v:0", "-vf", visual, "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", str(plan.video_bps), "-maxrate", str(round(plan.video_bps*1.3)), "-bufsize", str(plan.video_bps*2),
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-map_metadata", "-1"]
            if info.has_audio:
                command += ["-map", "0:a:0", "-c:a", "aac", "-b:a", str(plan.audio_bps),
                            "-af", "asetpts=PTS-STARTPTS", "-ac", "2"]
            else:
                command += ["-an"]
            _run(command + end + [str(output)], cancel, lambda x: progress(x*.95) if progress else None,
                 seconds=plan.duration, timeout=max(90, plan.duration*15))
        verified = probe_media(output, cancel, binary=binary)
        if (verified.width != plan.width or verified.height != plan.height
                or abs(verified.duration-plan.duration) > max(.25, 3/plan.fps)
                or options.kind == "video" and abs(verified.fps-plan.fps) > .1
                or options.kind == "video" and info.has_audio and not verified.has_audio
                or options.kind == "gif" and verified.has_audio):
            raise ExportError("导出的视频尺寸、帧率、时长或音轨校验未通过，未保留这次结果")
        if _identity(info.path) != info.identity:
            raise ExportError("导出期间原视频发生变化，未保留这次结果")
        _publish(output, destination, cancel)
        if progress:
            progress(1.)
        return {"path": str(destination), "bytes": destination.stat().st_size,
                "duration": verified.duration, "width": verified.width, "height": verified.height,
                "fps": plan.fps, "kind": options.kind, "estimated_bytes": plan.estimated_bytes}
