"""Build the Apple Silicon DMG from a wheel and the uv-locked runtime dependencies."""
import argparse
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
from hashlib import file_digest
from pathlib import Path

from packaging.utils import parse_wheel_filename
from PySide6.QtWidgets import QApplication

from splatreplay.branding import brand_pixmap

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QT_RUNTIME = tomllib.loads((HERE.parent / "qt-runtime.toml").read_text(encoding="utf-8"))
QT_MODULES = frozenset(QT_RUNTIME["modules"])
QT_PLUGINS = frozenset(QT_RUNTIME["plugins"])
MACH_O_MAGIC = {
    b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xce",
    b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca",
}


def run(*args, **kwargs):
    return subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def make_icon(resources, work):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    png = work / "SplaReplay.png"
    if not brand_pixmap(512, dark=True, ratio=1).save(str(png)):
        raise RuntimeError("Could not render application icon")
    run("/usr/bin/sips", "-s", "format", "icns", png, "--out", resources / "SplaReplay.icns")
    app.quit()


def prune_qt(pyside):
    # Qt Widgets, media and WebEngine load these plugins at runtime.
    qt = pyside / "Qt"
    for folder in (qt / "plugins").iterdir():
        if folder.is_dir() and folder.name not in QT_PLUGINS:
            shutil.rmtree(folder)

    bindings = list(pyside.glob("Qt*.abi3.so"))
    seeds = {path.name.split(".")[0]: path for path in bindings}
    pending = [seeds[module] for module in sorted(QT_MODULES)]
    pending.extend((qt / "plugins").rglob("*.dylib"))
    pending.extend((qt / "lib" / "QtWebEngineCore.framework").glob(
        "Versions/*/Helpers/QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess"))
    required_frameworks = set()
    while pending:
        binary = pending.pop()
        links = run("/usr/bin/otool", "-arch", "arm64", "-L", binary, capture_output=True, text=True).stdout
        for relative in re.findall(r"(Qt\w+\.framework/Versions/\w+/\w+) \(", links):
            name = relative.split("/")[0]
            if name in required_frameworks:
                continue
            required_frameworks.add(name)
            # Keep the Qt dependencies needed by the retained modules and plugins.
            pending.append(qt / "lib" / relative)

    for framework in (qt / "lib").glob("*.framework"):
        if framework.name not in required_frameworks:
            shutil.rmtree(framework)
    for path in bindings:
        if path.name.split(".")[0] not in QT_MODULES:
            path.unlink()
    # The application uses QWidget and local HTML, with no QML UI or Qt build tools.
    for directory in ("Assistant.app", "Designer.app", "Linguist.app", "doc", "glue", "include",
                      "typesystems", "Qt/libexec", "Qt/metatypes", "Qt/qml"):
        shutil.rmtree(pyside / directory, ignore_errors=True)
    for name in ("balsam", "balsamui", "lrelease", "lupdate", "qmlformat", "qmllint", "qmlls",
                 "qsb", "svgtoqml"):
        (pyside / name).unlink(missing_ok=True)

    # This wheel stores the same Chromium resources at both framework paths.
    webengine = qt / "lib/QtWebEngineCore.framework"
    resources = webengine / "Resources"
    versioned = webengine / "Versions/A/Resources"
    if resources.is_dir() and not resources.is_symlink() and versioned.is_dir():
        if subprocess.run(["/usr/bin/diff", "-qr", resources, versioned], capture_output=True).returncode == 0:
            shutil.rmtree(resources)
            resources.symlink_to(versioned.relative_to(webengine), target_is_directory=True)


def keep_arm64(runtime):
    for binary in sorted(runtime.rglob("*")):
        if binary.is_symlink() or not binary.is_file():
            continue
        with binary.open("rb") as stream:
            if stream.read(4) not in MACH_O_MAGIC:
                continue
        archs = run("/usr/bin/lipo", "-archs", binary, capture_output=True, text=True).stdout.split()
        if archs == ["arm64"]:
            continue
        if "arm64" not in archs:
            raise RuntimeError(f"Missing arm64 slice: {binary.relative_to(runtime)}")
        thin = binary.with_suffix(binary.suffix + ".arm64")
        run("/usr/bin/lipo", "-thin", "arm64", binary, "-output", thin)
        shutil.copystat(binary, thin)
        os.replace(thin, binary)
        if subprocess.run(["/usr/bin/codesign", "--verify", binary], capture_output=True).returncode:
            run("/usr/bin/codesign", "--force", "--sign", "-", binary)


def build(wheel, output, work):
    name, version, _, _ = parse_wheel_filename(wheel.name)
    if name != "splatreplay":
        raise ValueError("Expected a SplaReplay wheel")
    # The bundle version stays numeric. Each distinct wheel seeds its own
    # runtime, while user configuration is shared between builds.
    series = ".".join(map(str, version.release))
    with wheel.open("rb") as stream:
        seed = f"{version}-{file_digest(stream, 'sha256').hexdigest()[:12]}"
    folder = work / "image"
    app = folder / "SplaReplay.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    executable = contents / "MacOS" / "SplaReplay"
    executable.parent.mkdir(parents=True)
    resources.mkdir()

    base = Path(sys.base_prefix)
    runtime = resources / "python"
    (runtime / "bin").mkdir(parents=True)
    shutil.copy2(base / "bin/python3.12", runtime / "bin")
    shutil.copytree(base / "lib", runtime / "lib", symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "pkgconfig", "*.a"))
    shutil.copy2(HERE / "prepare.py", resources)
    shutil.copy2(wheel, resources)
    for document in ("README.md", "LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(ROOT / document, resources)
    shutil.copytree(HERE.parent / "licenses", resources / "OpenSourceLicenses")
    requirements = work / "requirements.txt"
    with requirements.open("wb") as stream:
        run("uv", "export", "--offline", "--frozen", "--no-dev", "--no-emit-project", stdout=stream)
    site_packages = runtime / "lib/python3.12/site-packages"
    run("uv", "pip", "install", "--offline", "--link-mode", "copy", "--no-deps",
        "--target", site_packages, "-r", requirements, "--require-hashes")
    prune_qt(site_packages / "PySide6")
    keep_arm64(runtime)
    run(runtime / "bin/python3.12", "-IBm", "pip", "--version")
    imports = "\n".join(f"import PySide6.{module}" for module in sorted(QT_MODULES))
    run(runtime / "bin/python3.12", "-IBc", imports)

    dylib = runtime / "lib/libpython3.12.dylib"
    run("/usr/bin/install_name_tool", "-id", "@rpath/libpython3.12.dylib", dylib)
    run("/usr/bin/codesign", "--force", "--sign", "-", dylib)
    run("/usr/bin/clang", "-arch", "arm64", "-mmacosx-version-min=14.0", "-fobjc-arc",
        "-I", sysconfig.get_path("include"), "-framework", "Cocoa", HERE / "launcher.m",
        dylib, "-Wl,-rpath,@executable_path/../Resources/python/lib", "-o", executable)
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump({
            "CFBundleIdentifier": "com.kyusho9.splareplay",
            "CFBundleName": "SplaReplay",
            "CFBundleDisplayName": "SplaReplay",
            "CFBundleExecutable": "SplaReplay",
            "CFBundleIconFile": "SplaReplay.icns",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": series,
            "CFBundleVersion": series,
            "SplaReplaySeedVersion": seed,
            "LSMinimumSystemVersion": "14.0",
            "LSArchitecturePriority": ["arm64"],
            "NSHighResolutionCapable": True,
        }, stream)
    make_icon(resources, work)
    run("/usr/bin/codesign", "--force", "--sign", "-", app)
    run("/usr/bin/codesign", "--verify", "--strict", app)
    (folder / "Applications").symlink_to("/Applications")
    image = work / "SplaReplay.dmg"
    run("/usr/bin/hdiutil", "create", "-srcfolder", folder, "-volname", "SplaReplay",
        "-format", "ULMO", "-fs", "HFS+", image)
    run("/usr/bin/hdiutil", "verify", image)
    os.replace(image, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("dmg", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 12):
        parser.error("Use Apple Silicon macOS with a standalone Python 3.12 environment from uv")
    output = args.dmg.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".macos-build-", dir=output.parent, ignore_cleanup_errors=True,
    ) as folder:
        build(args.wheel.resolve(strict=True), output, Path(folder))


if __name__ == "__main__":
    main()
