$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "plugin"
$dst = Join-Path $env:USERPROFILE "KLayout\salt\agent_for_klayout"
$salt = Split-Path $dst -Parent
New-Item -ItemType Directory -Force -Path $salt | Out-Null

if (Test-Path $dst) {
    $item = Get-Item $dst -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        cmd /c rmdir "$dst"
    } else {
        throw "Refusing to replace existing directory: $dst"
    }
}

cmd /c mklink /J "$dst" "$src"
if ($LASTEXITCODE -ne 0) {
    throw "mklink failed"
}
Write-Host "linked $dst -> $src"
Write-Host "Restart KLayout in edit mode (-e) to load Agent Channel."
