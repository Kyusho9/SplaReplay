"""Seed the user's writable application environment from the installed bundle."""
import fcntl
import shutil
import subprocess
import sys
import venv
from pathlib import Path


def prepare(runtime):
    interpreter = Path(sys.executable)
    executable = runtime / "bin" / interpreter.name
    runtime.mkdir(parents=True, exist_ok=True)
    with (runtime / ".prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if executable.resolve() != interpreter.resolve() or not (runtime / "pyvenv.cfg").is_file():
            # Refresh the interpreter link after the application is moved.
            executable.unlink(missing_ok=True)
            venv.EnvBuilder(system_site_packages=True, symlinks=True).create(runtime)
        ready = runtime / ".seeded"
        if not ready.exists():
            wheel, = Path(__file__).parent.glob("splatreplay-*.whl")
            subprocess.run(
                [executable, "-IBm", "pip", "--isolated", "--disable-pip-version-check",
                 "install", "--no-index", "--no-deps", "--no-compile", wheel],
                check=True,
            )
            shutil.copyfile(wheel, runtime / ".splatreplay-update-base.whl")
            ready.touch()


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
