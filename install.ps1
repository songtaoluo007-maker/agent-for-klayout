<#
.SYNOPSIS
    One-click installer & updater for Agent Channel for KLayout (v5.1 / grain 0.5.1).
.DESCRIPTION
    Designed for external engineering teams on Windows:
    - Verifies Python 3.10+
    - Installs/updates `klayout-klink` and `pillow` (optional -SkipPip for offline machines)
    - Installs the KLayout `klink_plugin` Salt grain
    - Copies `plugin/` safely into `%USERPROFILE%\KLayout\salt\agent_for_klayout`
      (so deleting a downloaded ZIP folder in Downloads never breaks KLayout!)
      Use `-DevLink` for developer NTFS junction mode.
    - Optionally creates a Desktop shortcut launching KLayout in Edit Mode (`-e`).
    - Runs an automatic post-install health check.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -CreateShortcut
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -DevLink -SkipPip
#>
[CmdletBinding()]
param(
    [switch]$DevLink,
    [switch]$SkipPip,
    [switch]$CreateShortcut,
    [switch]$Uninstall,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"

$src = Join-Path $PSScriptRoot "plugin"
$klayoutHome = Join-Path $env:USERPROFILE "KLayout"
$saltDir = Join-Path $klayoutHome "salt"
$dst = Join-Path $saltDir "agent_for_klayout"
$klinkSalt = Join-Path $saltDir "klink_plugin"

function Write-Step($msg) { Write-Host "`n[Agent Installer] $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red }

function Remove-ExistingTarget([string]$targetPath) {
    if (-not (Test-Path -LiteralPath $targetPath)) { return }
    $item = Get-Item -LiteralPath $targetPath -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        cmd /c rmdir "$targetPath" | Out-Null
    } else {
        Remove-Item -LiteralPath $targetPath -Recurse -Force
    }
}

function Find-Python([string]$override) {
    $candidates = @()
    if ($override) { $candidates += ,@($override) }
    $candidates += ,@("python")
    $candidates += ,@("py", "-3")
    foreach ($cand in $candidates) {
        $exe = $cand[0]
        $prefixArgs = @()
        if ($cand.Count -gt 1) { $prefixArgs = $cand[1..($cand.Count - 1)] }
        try {
            $ver = & $exe @prefixArgs -c "import sys; print('%d.%d.%d' % sys.version_info[:3]); sys.exit(0 if sys.version_info >= (3,10) else 2)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                $fullExe = & $exe @prefixArgs -c "import sys; print(sys.executable)" 2>$null
                return @{ Exe = ($fullExe | Select-Object -First 1).Trim(); Version = ($ver | Select-Object -First 1).Trim() }
            }
        } catch {}
    }
    return $null
}

function Find-KLayoutExe() {
    $paths = @(
        (Join-Path $env:APPDATA "KLayout\klayout_app.exe"),
        (Join-Path $env:LOCALAPPDATA "KLayout\klayout_app.exe"),
        "C:\Program Files\KLayout\klayout_app.exe",
        "C:\Program Files (x86)\KLayout\klayout_app.exe"
    )
    foreach ($p in $paths) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    $cmd = Get-Command "klayout_app.exe" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return ""
}

if ($Uninstall) {
    Write-Step "卸载 Agent Channel for KLayout..."
    if (Test-Path -LiteralPath $dst) {
        Remove-ExistingTarget $dst
        Write-Ok "已移除 $dst（个人记忆目录 %USERPROFILE%\KLayout\agent_channel 保留未删）"
    } else {
        Write-Warn "未检测到已安装目录：$dst"
    }
    exit 0
}

if (-not (Test-Path -LiteralPath (Join-Path $src "grain.xml"))) {
    Write-Fail "未找到 $src\grain.xml。请在解压后的仓库根目录（同时包含 plugin 与 install.ps1）运行本脚本。"
    exit 1
}

Write-Step "1/4 检查系统 Python 环境 (要求 3.10+)..."
$pyInfo = Find-Python $PythonExe
if ($null -eq $pyInfo) {
    Write-Fail "未检测到可用的 Python 3.10+。请先安装 Python 3.12（勾选 Add python.exe to PATH）后重开终端重试。"
    exit 1
}
$py = $pyInfo.Exe
Write-Ok "检测到 Python $($pyInfo.Version) ($py)"

if (-not $SkipPip) {
    Write-Step "2/4 安装或校验依赖 (klayout-klink, pillow) 与 klink KLayout 插件..."
    $hasDeps = $false
    try {
        & $py -c "import klink, PIL" 2>$null
        if ($LASTEXITCODE -eq 0) { $hasDeps = $true }
    } catch {}

    if (-not $hasDeps) {
        Write-Host "  正在安装 klayout-klink 与 pillow..."
        & $py -m pip install --upgrade klayout-klink pillow
        if ($LASTEXITCODE -ne 0) {
            Write-Warn "pip 安装返回非零状态；若处于离线内网，请先手动安装 wheel 包后加 -SkipPip 重跑。"
        }
    } else {
        Write-Ok "Python 依赖 klink 与 Pillow 已就绪"
    }

    if (-not (Test-Path -LiteralPath (Join-Path $klinkSalt "grain.xml"))) {
        Write-Host "  正在注册 klink KLayout Salt 插件..."
        try {
            & $py -m klink.cli plugin install
        } catch {
            try { klink plugin install } catch {}
        }
    }
    if (Test-Path -LiteralPath (Join-Path $klinkSalt "grain.xml")) {
        Write-Ok "klink_plugin 已安装至 $klinkSalt"
    } else {
        Write-Warn "未检测到 $klinkSalt\grain.xml，请在终端手动执行：klink plugin install"
    }
} else {
    Write-Step "2/4 已按 -SkipPip 跳过 pip 依赖安装（离线模式）"
}

Write-Step "3/4 安装 Agent Channel 插件至 $dst..."
New-Item -ItemType Directory -Force -Path $saltDir | Out-Null
Remove-ExistingTarget $dst

if ($DevLink) {
    cmd /c mklink /J "$dst" "$src" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "创建开发者软链失败（mklink /J）。请改用默认安全复制模式（去掉 -DevLink）。"
        exit 1
    }
    Write-Ok "已创建开发者软链：$dst -> $src"
} else {
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    $rc = Start-Process -FilePath "robocopy.exe" -ArgumentList @("`"$src`"", "`"$dst`"", "/E", "/XD", "__pycache__", ".pytest_cache", "/XF", "*.pyc", "*.pyo", "/NFL", "/NDL", "/NJH", "/NJS", "/NC", "/NS") -NoNewWindow -Wait -PassThru
    if ($rc.ExitCode -ge 8) {
        # Fallback to PowerShell Copy-Item if robocopy unavailable
        Copy-Item -Path (Join-Path $src "*") -Destination $dst -Recurse -Force
    }
    Write-Ok "已安全复制安装至 $dst（后续可放心清理原下载文件夹）"
}

$klayoutExe = Find-KLayoutExe
if ($CreateShortcut) {
    if ($klayoutExe) {
        try {
            $desktop = [Environment]::GetFolderPath("Desktop")
            $lnkPath = Join-Path $desktop "KLayout (编辑模式 - Agent).lnk"
            $ws = New-Object -ComObject WScript.Shell
            $sc = $ws.CreateShortcut($lnkPath)
            $sc.TargetPath = $klayoutExe
            $sc.Arguments = "-e"
            $sc.WorkingDirectory = Split-Path $klayoutExe -Parent
            $sc.Description = "启动 KLayout 编辑模式（含 klink 与 Agent 侧栏）"
            $sc.Save()
            Write-Ok "已创建桌面快捷方式：$lnkPath"
        } catch {
            Write-Warn "创建桌面快捷方式失败：$($_.Exception.Message)"
        }
    } else {
        Write-Warn "未自动找到 klayout_app.exe，跳过快捷方式创建。"
    }
}

Write-Step "4/4 安装后快速自检..."
$checksOk = $true
if (Test-Path -LiteralPath (Join-Path $dst "grain.xml")) {
    Write-Ok "Agent 插件文件完整 ($dst\grain.xml)"
} else {
    Write-Fail "Agent grain.xml 缺失"
    $checksOk = $false
}
if (Test-Path -LiteralPath (Join-Path $klinkSalt "grain.xml")) {
    Write-Ok "klink_plugin 已就绪 ($klinkSalt)"
} else {
    Write-Warn "klink_plugin 尚未安装，侧栏打开后无法操作画布（请运行 klink plugin install）"
}
& $py -c "import klink, PIL" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Ok "Python 运行时依赖 (klink + Pillow) 验证通过"
} else {
    Write-Warn "Python 中未能同时导入 klink 与 PIL（视觉巡检网格依赖 Pillow）"
}

Write-Host ""
if ($checksOk) {
    Write-Host "================ 安装完成 ================" -ForegroundColor Green
    if ($klayoutExe) {
        Write-Host "请用编辑模式重启 KLayout："
        Write-Host "  & `"$klayoutExe`" -e" -ForegroundColor White
    } else {
        Write-Host "请用编辑模式（带 -e 参数）重启 KLayout。"
    }
    Write-Host "首次打开右侧 Agent 面板后，可点击顶部「诊断」按钮一键检查环境与 API 连通性。"
} else {
    Write-Host "安装存在警告或异常，请根据上方提示处理后重跑。" -ForegroundColor Yellow
}
