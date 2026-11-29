"""Reconstruct the verified release wheel from unchanged ZIP entries and a small payload."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


BASE_WHEEL = ".splatreplay-update-base.whl"


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _members(path):
    """Return the offsets of entries that can be copied without recompressing."""
    with ZipFile(path) as archive:
        entries = sorted(archive.infolist(), key=lambda info: info.header_offset)
        stops = [info.header_offset for info in entries[1:]] + [archive.start_dir]
        return {info.filename: (info.header_offset, stop) for info, stop in zip(entries, stops)}


def write_delta(base, target, destination):
    old, new = Path(base).read_bytes(), Path(target).read_bytes()
    members = _members(base)
    steps, payload = [], bytearray()

    def literal(data):
        if data:
            steps.append([0, len(payload), len(data)])
            payload.extend(data)

    position = 0
    for name, (start, end) in _members(target).items():
        literal(new[position:start])
        candidate = members.get(name)
        if candidate is not None and old[candidate[0]:candidate[1]] == new[start:end]:
            steps.append([1, candidate[0], end - start])
        else:
            literal(new[start:end])
        position = end
    literal(new[position:])
    manifest = {"schema": 1, "base_sha256": hashlib.sha256(old).hexdigest(),
                "target_sha256": hashlib.sha256(new).hexdigest(), "steps": steps}
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, separators=(",", ":")))
        archive.writestr("payload", payload)


def apply_delta(base, patch, destination, *, target_size, target_sha256):
    """Write to a staging path. The caller verifies the entire resulting wheel."""
    base = Path(base)
    with ZipFile(patch) as archive:
        if sorted(archive.namelist()) != ["manifest.json", "payload"]:
            raise ValueError("增量包内容无效")
        manifest_size = archive.getinfo("manifest.json").file_size
        if not 0 < manifest_size <= 4_000_000 or archive.getinfo("payload").file_size > target_size:
            raise ValueError("增量包大小无效")
        manifest = json.loads(archive.read("manifest.json"))
        if (not isinstance(manifest, dict) or manifest.get("schema") != 1
                or manifest.get("target_sha256") != target_sha256 or manifest.get("base_sha256") != sha256(base)
                or not isinstance(manifest.get("steps"), list)):
            raise ValueError("增量包与本机应用包不匹配")
        remaining, literal_offset = target_size, 0
        sizes = (archive.getinfo("payload").file_size, base.stat().st_size)
        with archive.open("payload") as payload, base.open("rb") as source, Path(destination).open("xb") as output:
            for step in manifest["steps"]:
                if not isinstance(step, list) or len(step) != 3 or any(type(value) is not int for value in step):
                    raise ValueError("增量区段无效")
                kind, offset, count = step
                if (kind not in (0, 1) or offset < 0 or not 0 < count <= remaining
                        or offset + count > sizes[kind] or kind == 0 and offset != literal_offset):
                    raise ValueError("增量区段越界")
                if kind:
                    source.seek(offset)
                    reader = source
                else:
                    literal_offset += count
                    reader = payload
                remaining -= count
                while count:
                    block = reader.read(min(1024 * 1024, count))
                    if not block:
                        raise ValueError("增量区段不完整")
                    output.write(block)
                    count -= len(block)
        if remaining or literal_offset != sizes[0]:
            raise ValueError("增量重建后的安装包大小不符")
