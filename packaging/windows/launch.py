"""Start the per-user Windows build with a private, offline Python environment."""
import ctypes
import json
import msvcrt
import os
import shutil
import subprocess
import sys
import traceback
import venv
from importlib.metadata import Distribution
from pathlib import Path

from packaging.version import Version


def _venv_home(config):
    if config.is_file():
        for line in config.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "home":
                return Path(value.strip()).resolve()
    return None


def launch():
    bundle = Path(__file__).resolve().parent
    support = Path(os.environ["LOCALAPPDATA"]) / "SplaReplay"
    manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
    runtime = support / "Runtime" / manifest["runtime"]
    runtime.mkdir(parents=True, exist_ok=True)
    python = runtime / "Scripts" / "python.exe"
    with (support / "startup.log").open("w", encoding="utf-8") as report:
        try:
            with (runtime / ".prepare.lock").open("a+b") as lock:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                config = runtime / "pyvenv.cfg"
                if not python.is_file() or _venv_home(config) != Path(sys._base_executable).resolve().parent:
                    venv.EnvBuilder(system_site_packages=True, symlinks=False).create(runtime)
                ready = runtime / ".seeded"
                if not ready.exists():
                    installed = next(Distribution.discover(
                        name="splatreplay", path=[str(runtime / "Lib" / "site-packages")],
                    ), None)
                    # Repair the bundled version without downgrading an in-app update.
                    if installed is None or Version(installed.version) <= Version(manifest["version"]):
                        subprocess.run(
                            [python, "-IBm", "pip", "--isolated", "--disable-pip-version-check", "install",
                             "--no-index", "--no-deps", "--no-compile", "--force-reinstall", bundle / manifest["wheel"]],
                            cwd=support, check=True, stdin=subprocess.DEVNULL, stdout=report,
                            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                        shutil.copyfile(bundle / manifest["wheel"], runtime / ".splatreplay-update-base.whl")
                    ready.touch()
            subprocess.run(
                [python.with_name("pythonw.exe"), "-IBm", "splatreplay.cli", "--config",
                 support / "config" / "local.json", "gui"],
                cwd=support, check=True, stdin=subprocess.DEVNULL, stdout=report, stderr=subprocess.STDOUT,
            )
        except Exception:
            traceback.print_exc(file=report)
            raise


if __name__ == "__main__":
    try:
        launch()
    except Exception:
        ctypes.windll.user32.MessageBoxW(
            0, "无法打开 SplaReplay。请查看本机 SplaReplay 数据目录中的 startup.log。",
            "SplaReplay", 0x10,
        )
        sys.exit(1)
