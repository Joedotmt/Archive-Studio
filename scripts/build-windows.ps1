param(
    [string]$Version = (python -c "from jvvv import __version__; print(__version__)"),
    [string]$Vpk = 'vpk',
    [string]$OutputDir = 'dist/Releases'
)

$ErrorActionPreference = 'Stop'
if ($Version -cnotmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
    throw "Expected a stable version such as 1.2.3, got '$Version'."
}

$icon = Join-Path $PWD 'jvvv/assets/brand/archive-studio.ico'
$iconArgs = @()
if (Test-Path -LiteralPath $icon -PathType Leaf) {
    $iconArgs = @('--icon', $icon)
}

python -m PyInstaller --noconfirm --onedir --windowed --name 'Archive Studio' --specpath build --collect-data jvvv @iconArgs jvvv_app.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
Copy-Item -LiteralPath 'LICENSE', 'LOGO-LICENSE.md' -Destination 'dist/Archive Studio/'

& $Vpk pack --skip-updates --packId Joedotmt.ArchiveStudio --packTitle 'Archive Studio' --packAuthors Joemt `
    --runtime win-x64 --packVersion $Version --packDir 'dist/Archive Studio' --mainExe 'Archive Studio.exe' `
    @iconArgs --noPortable --outputDir $OutputDir
if ($LASTEXITCODE -ne 0) { throw 'Velopack packaging failed.' }
