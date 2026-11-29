"""Create the optional cross-platform delta between two SplaReplay update wheels."""
import argparse
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

from packaging.utils import parse_wheel_filename
from splatreplay.update_delta import write_delta


def requirements(wheel):
    with ZipFile(wheel) as archive:
        metadata, = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        parsed = BytesParser().parsebytes(archive.read(metadata), headersonly=True)
        return parsed.get("Requires-Python"), sorted(parsed.get_all("Requires-Dist", []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    name, base_version, _, base_tags = parse_wheel_filename(args.base.name)
    target_name, version, _, tags = parse_wheel_filename(args.target.name)
    if name != "splatreplay" or target_name != name or base_version >= version or tags != base_tags:
        parser.error("Expected matching SplaReplay wheels with increasing versions")
    if requirements(args.base) != requirements(args.target):
        parser.error("Python or dependency requirements changed. Publish platform installers instead.")
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output / f"{args.target.stem}.from-{base_version}.delta.zip"
    if output.exists():
        parser.error(f"Already exists: {output}")
    write_delta(args.base, args.target, output)
    if output.stat().st_size >= args.target.stat().st_size:
        output.unlink()
        parser.exit(0, "Full wheel is smaller. No delta was kept.\n")
    print(output)


if __name__ == "__main__":
    main()
