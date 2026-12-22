"""Verify the AppImage and stage a Linux update without contacting GitHub."""
import argparse
import filecmp
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

import velopack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jvvv import updates


def verify(feed, root):
    assets = json.loads((feed / "assets.linux.json").read_text(encoding="utf-8-sig"))
    files = {item["Type"]: feed / item["RelativeFileName"] for item in assets}
    with ZipFile(files["Full"]) as package:
        image = Path(package.extract(f"lib/app/{updates.PACKAGE_ID}.AppImage", root))
    assert filecmp.cmp(image, files["Portable"], shallow=False)
    image.chmod(0o755)
    # CI runners can exercise AppRun without mounting an image through FUSE.
    subprocess.run([image, "--appimage-extract"], cwd=root, stdout=subprocess.DEVNULL,
                   check=True, timeout=120)
    appdir = root / "squashfs-root"
    env = dict(os.environ, APPIMAGE=str(image), APPDIR=str(appdir), HOME=str(root),
               QT_QPA_PLATFORM="offscreen")
    subprocess.run([appdir / "AppRun", "--self-test"], env=env, cwd=root, check=True, timeout=120)

    current = appdir / "usr/bin"
    for name in ("LICENSE", "LOGO-LICENSE.md"):
        assert (current / name).read_bytes() == (ROOT / name).read_bytes()
    logo = Path("jvvv/assets/brand/archive-studio.svg")
    if (ROOT / logo).is_file():
        assert (current / "_internal" / logo).read_bytes() == (ROOT / logo).read_bytes()

    # Simulate a previous install so the very first release can be tested too.
    packages = root / "packages"
    packages.mkdir(exist_ok=True)
    manifest = current / "sq.version"
    xml = manifest.read_bytes()
    start = xml.index(b"<version>") + len(b"<version>")
    end = xml.index(b"</version>", start)
    version = xml[start:end].decode()
    manifest.write_bytes(xml[:start] + b"0.0.0-test" + xml[end:])
    locator = velopack.VelopackLocatorConfig(
        image, current / "UpdateNix", packages, manifest, current, True,
    )
    manager = velopack.UpdateManager(str(feed), locator=locator)
    assert manager.get_app_id() == updates.PACKAGE_ID
    result = updates.download_update(manager_factory=lambda: manager)
    assert result == updates.UPDATE_READY, "Could not stage the local Linux update"
    assert manager.get_update_pending_restart().Version == version
    print(f"Verified Archive Studio {version} and its local Linux update feed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        verify(args.feed.resolve(), Path(temp))
