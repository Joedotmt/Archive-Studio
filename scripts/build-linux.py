"""Build the x86-64 AppImage without invoking the Windows packager."""
import argparse
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
NAME = "ArchiveStudio"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ffmpeg", type=Path, help="Extracted linux64-gpl-shared FFmpeg directory")
    parser.add_argument("--version", required=True, help="AppImage version, e.g. 1.1.0")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("Build this AppImage on x86-64 Linux")
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", args.version):
        parser.error("Use a version such as 1.1.0 without a tag prefix")
    ffmpeg = args.ffmpeg.resolve()
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--name", NAME, "--noupx",
            "--specpath", work, "--workpath", work / "work", "--distpath", work / "dist",
            "--collect-data", "jvvv", "jvvv_appimage.py",
        ], cwd=ROOT, check=True)
        frozen = work / "dist" / NAME
        for license_file in ("LICENSE", "LOGO-LICENSE.md"):
            shutil.copy2(ROOT / license_file, frozen)

        # Keep the CLI tools and their shared libraries separate from Qt and PyAV.
        tools = frozen / "_internal" / "tools"
        (tools / "bin").mkdir(parents=True)
        (tools / "lib").mkdir()
        shutil.copy2(ffmpeg / "LICENSE.txt", tools)
        for program in ("ffmpeg", "ffprobe"):
            shutil.copy2(ffmpeg / "bin" / program, tools / "bin")
        for library in (ffmpeg / "lib").iterdir():
            if re.fullmatch(r"lib.*\.so\.\d+", library.name):
                shutil.copy2(library, tools / "lib")

        icon = ROOT / "jvvv/assets/brand/png/archive-studio-256.png"
        subprocess.run([
            "vpk", "pack", "--skip-updates", "--packId", "Joedotmt.ArchiveStudio",
            "--packTitle", "Archive Studio", "--packAuthors", "Joemt", "--runtime", "linux-x64",
            "--packVersion", args.version, "--packDir", frozen, "--mainExe", NAME,
            "--categories", "Utility;Archiving", "--outputDir", ROOT / "dist/Linux",
            *(["--icon", icon] if icon.is_file() else []),
        ], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
