"""Import and resolve optional local presentation artwork."""
from pathlib import Path
import tempfile
import unicodedata
from uuid import uuid4

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader

from .voice_bank import copy_pack_sound

FORMATS = {".png", ".jpg", ".jpeg", ".webp"}
COLLECTIONS = ("players", "weapons", "badges")


def _key(stem):
    name = unicodedata.normalize("NFC", stem.strip())
    return name if name and name not in {".", ".."} and not any(c in name for c in '/\\:\0\n') else ""


def artwork_image(root, relative, *keys):
    if root is None:
        return None
    for value in keys:
        key = _key(value) if isinstance(value, str) else ""
        if key:
            path = root / relative / (key + ".png")
            if path.is_file():
                return path
    return None


def _read_image(path, target, max_side):
    if path.suffix.lower() not in FORMATS or not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError(f"无法导入图片「{path.name}」")
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    if bytes(reader.format()).lower() not in {b"png", b"jpeg", b"jpg", b"webp"}:
        raise ValueError(f"不支持图片「{path.name}」的格式")
    size = reader.size()
    if size.isEmpty() or max(size.width(), size.height()) > 4096:
        raise ValueError(f"图片「{path.name}」的最长边须在 4096 像素以内")
    if max(size.width(), size.height()) > max_side:
        reader.setScaledSize(size.scaled(QSize(max_side, max_side), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull() or not image.save(str(target), "PNG"):
        raise ValueError(f"无法读取或保存图片「{path.name}」")


def import_artwork(source, destination, *, sidebar_only=False):
    """Copy raster images into a managed folder after decoding and validating the pack."""
    source, destination = Path(source), Path(destination)
    sounds = {}
    if sidebar_only:
        images = {"sidebar.png": source}
    else:
        paths = [*source.iterdir()]
        for collection in COLLECTIONS:
            folder = source / collection
            if folder.is_dir() and not folder.is_symlink():
                paths.extend(folder.iterdir())
        images = {}
        for path in paths:
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in FORMATS:
                continue
            relative = path.relative_to(source)
            key = _key(path.stem)
            if len(relative.parts) == 1 and key.casefold() == "sidebar":
                name = "sidebar.png"
            elif len(relative.parts) == 2 and key:
                name = f"{relative.parts[0]}/{key}.png"
            else:
                continue
            if name.casefold() in images:
                raise ValueError(f"素材包中有重名图片「{key}」")
            images[name.casefold()] = (name, path)
        images = dict(images.values())
        audio = source / "sounds"
        if audio.is_dir() and not audio.is_symlink():
            for path in audio.iterdir():
                key = _key(path.stem)
                if key and path.suffix.lower() == ".wav" and path.is_file() and not path.is_symlink():
                    if key.casefold() in sounds:
                        raise ValueError(f"素材包中有重名音效「{key}」")
                    sounds[key.casefold()] = (key, path)
    if not (images or sounds) or len(images) > 2500 or len(sounds) > 32:
        raise ValueError("美化包须含图片或 WAV 音效，最多 2500 张图片和 32 段音效")
    destination.mkdir(parents=True, exist_ok=True)
    bundle = destination / uuid4().hex
    with tempfile.TemporaryDirectory(prefix=".import-", dir=destination) as folder:
        stage = Path(folder) / "artwork"
        for name, path in images.items():
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            _read_image(path, target, 1280 if name == "sidebar.png" else 192)
        if sounds:
            (stage / "sounds").mkdir(parents=True, exist_ok=True)
            for key, path in sounds.values():
                copy_pack_sound(path, stage / "sounds" / (key + ".wav"))
        stage.rename(bundle)
    return bundle / "sidebar.png" if sidebar_only else bundle
