"""Verify the installer feed with Velopack without installing or publishing it."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from zipfile import ZipFile

import velopack

from jvvv import updates


def main():
    feed = Path("dist/Releases").resolve()
    assets = json.loads((feed / "assets.win.json").read_text(encoding="utf-8-sig"))
    files = {item["Type"]: feed / item["RelativeFileName"] for item in assets}
    assert files["Installer"].is_file()
    with tempfile.TemporaryDirectory() as temp, ZipFile(files["Full"]) as package:
        assert package.read("lib/app/LOGO-LICENSE.md") == Path("LOGO-LICENSE.md").read_bytes()
        logo = Path("jvvv/assets/brand/archive-studio.svg")
        if logo.is_file():
            assert package.read(f"lib/app/_internal/{logo.as_posix()}") == logo.read_bytes()
        root = Path(temp)
        current = root / "current"
        current.mkdir()
        packages = root / "packages"
        packages.mkdir()
        manifest = current / "sq.version"
        xml = package.read("lib/app/sq.version")
        # Stand in for a previous install so even the first release can be checked.
        start = xml.index(b"<version>") + len(b"<version>")
        end = xml.index(b"</version>", start)
        version = xml[start:end].decode()
        manifest.write_bytes(xml[:start] + b"0.0.0-test" + xml[end:])
        updater = root / "Update.exe"
        updater.write_bytes(package.read("lib/app/Squirrel.exe"))
        locator = velopack.VelopackLocatorConfig(root, updater, packages, manifest, current, False)
        manager = velopack.UpdateManager(str(feed), locator=locator)
        assert manager.get_app_id() == updates.PACKAGE_ID
        with patch.object(updates, "_manager", return_value=manager):
            result = updates.download_update()
        assert result == updates.UPDATE_READY, "Could not stage the new Windows package"
        assert manager.get_update_pending_restart().Version == version
        print(f"Verified Archive Studio {version} from the local release feed.")


if __name__ == "__main__":
    main()
