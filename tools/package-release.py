"""Build signed GitHub release assets on the maintainer's Mac."""

import hashlib
import io
import os
import plistlib
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts/agent_collaboration"
APP = "Peer-Room-macOS-universal.zip"
LINK = "Peer-Room-Link.zip"
MANIFEST = "PeerRoom-update.json"


def check_archive(archive):
    for entry in archive.namelist():
        data = archive.read(entry)
        if any(p in data for p in (b"/Users/", b"/var/folders/", b"PRIVATE KEY-----")):
            raise ValueError("Check release metadata in " + entry)
        if entry.endswith(".pyz"):
            with zipfile.ZipFile(io.BytesIO(data)) as nested:
                check_archive(nested)


def package(dist):
    dist.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="peer-release-") as tmp:
        # Never install a build into the release operator's application directory.
        home = Path(tmp)
        subprocess.run(
            ["/bin/sh", SOURCE / "peer/build-room.sh", "--universal"],
            env={**os.environ, "HOME": tmp},
            check=True,
        )
        bundle = home / "Applications/Peer Room.app"
        with (bundle / "Contents/Info.plist").open("rb") as f:
            version = plistlib.load(f)["CFBundleShortVersionString"]
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", "--all-architectures", bundle],
            check=True,
        )
        subprocess.run(
            ["/usr/bin/lipo", bundle / "Contents/MacOS/PeerRoom", "-verify_arch", "arm64", "x86_64"],
            check=True,
        )
        with zipfile.ZipFile(dist / APP, "x", compression=zipfile.ZIP_DEFLATED) as out:
            for path in sorted(bundle.rglob("*")):
                if path.is_symlink():
                    raise ValueError("Unexpected app symlink")
                if path.is_file():
                    out.write(path, path.relative_to(bundle.parent))
        subprocess.run(
            [sys.executable, "-I", SOURCE / "link_kit.py", "--export", dist / LINK],
            check=True,
        )
    for name in (APP, LINK):
        with zipfile.ZipFile(dist / name) as archive:
            check_archive(archive)
    subprocess.run(
        ["/usr/bin/swift", "tools/sign-release.swift", version, dist],
        cwd=ROOT,
        check=True,
    )
    with (dist / "SHA256SUMS").open("x", encoding="utf-8") as f:
        for name in (APP, LINK, MANIFEST):
            print(hashlib.sha256((dist / name).read_bytes()).hexdigest(), name, sep="  ", file=f)
    print(f"v{version} assets: {dist}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tools/package-release.py NEW_OUTPUT_DIR")
    package(Path(sys.argv[1]).resolve())
