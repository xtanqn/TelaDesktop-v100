# 构建脚本：构建前端 -> PyInstaller 打包 -> 冒烟 -> dist\TelaDesktop
# V100 分支不生成 NSIS 安装包（2026-12-22 起 NSIS 段已移除）。
#
# 用法：
#   .\build.ps1                          完整构建（前端 + 应用）
#   .\build.ps1 -EngineDir <tela目录>    把 tela 引擎（exe+assets+presets）一并打进 dist
#   .\build.ps1 -SkipWeb                 复用 web\dist，仅重打应用
#   .\build.ps1 -SkipApp                 复用 dist\TelaDesktop，仅做冒烟与资产校验
#   .\build.ps1 -Clean                   清理中间产物后重建
# 常用示例（V100 发布）：
#   .\build.ps1 -Version 0.16.0 -SkipWeb -PythonExe <python.exe> -EngineDir <含 assets/presets 的引擎目录>
[CmdletBinding()]
param(
    [switch]$SkipWeb,
    [switch]$SkipApp,
    [switch]$Clean,
    [string]$Version = "0.16.0",
    [string]$EngineDir = "",
    [string]$PythonExe = "python",
    [string]$FfmpegBinDir = "",
    [string]$CudaBinDir = ""
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

$Web      = Join-Path $Root "web"
$Dist     = Join-Path $Root "dist"
$Build    = Join-Path $Root "build"
$Payload  = Join-Path $Build "payload"
$EnginePayload = Join-Path $Payload "engines\tela"
$AppDir   = Join-Path $Dist "TelaDesktop"
if (-not $EngineDir -and $env:TELA_ENGINE_SOURCE) { $EngineDir = $env:TELA_ENGINE_SOURCE }

function Write-Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Write-Warn2($msg){ Write-Host "  [!!] $msg" -ForegroundColor Yellow }
function Assert-File($path, $hint) {
    if (-not (Test-Path $path)) { throw "缺少文件：$path`n$hint" }
}
function Find-Tool($candidates) {
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

# ---------------------------------------------------------------- 版本一致性
Write-Step "校验版本号"
$initPy = Join-Path $Root "app\__init__.py"
$pkgJson = Join-Path $Web "package.json"
Assert-File $initPy "缺少 app\__init__.py"
Assert-File $pkgJson "缺少 web\package.json"
$appVersion = [regex]::Match((Get-Content $initPy -Raw), '__version__\s*=\s*"([^"]+)"').Groups[1].Value
$webVersion = (Get-Content $pkgJson -Raw | ConvertFrom-Json).version
if ($appVersion -ne $Version -or $webVersion -ne $Version) {
    throw "版本号不一致：-Version=$Version，app=$appVersion，web=$webVersion"
}
Write-Ok "版本 $Version（app / web / 安装包一致）"

# ---------------------------------------------------------------- 0. 清理
if ($Clean) {
    Write-Step "清理中间产物"
    foreach ($p in @($Build, $Dist)) {
        if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Write-Ok "已清理 build\ 与 dist\"
}
New-Item -ItemType Directory -Force -Path $Dist, $Build, $Payload | Out-Null

# PyInstaller 版本资源（与安装包、应用版本一致）
$versionTemplate = Join-Path $Root "installer\version_info.txt"
Assert-File $versionTemplate "缺少 installer\version_info.txt"
$versionInfo = Get-Content $versionTemplate -Raw
$parts = $Version.Split('.')
if ($parts.Count -lt 3) { throw "版本号必须是 x.y.z：$Version" }
$versionTuple = "($($parts[0]), $($parts[1]), $($parts[2]), 0)"
$versionInfo = $versionInfo.Replace("@APP_VERSION_TUPLE@", $versionTuple).Replace("@APP_VERSION@", $Version)
[System.IO.File]::WriteAllText(
    (Join-Path $Build "version_info.txt"),
    $versionInfo,
    (New-Object System.Text.UTF8Encoding($false)))
Write-Ok "build\version_info.txt 已生成"

# ---------------------------------------------------------------- 引擎载荷
if ($EngineDir) {
    Write-Step "准备内置引擎"
    $src = (Resolve-Path $EngineDir).Path
    $engineExe = Find-Tool @(
        (Join-Path $src "tela.exe"),
        (Join-Path $src "bin\tela.exe")
    )
    if (-not $engineExe) {
        $engineExe = Get-ChildItem $src -Recurse -Filter "tela.exe" -File -ErrorAction SilentlyContinue |
                     Select-Object -First 1 -ExpandProperty FullName
    }
    Assert-File $engineExe "引擎目录中未找到 tela.exe：$src"

    $engineOut = & $engineExe --version 2>&1 | Out-String
    $engineVersion = [regex]::Match($engineOut, '(\d+\.\d+\.\d+)').Groups[1].Value
    if (-not $engineVersion) { throw "无法从 tela --version 解析版本号：$engineOut" }

    if (Test-Path $EnginePayload) { Remove-Item $EnginePayload -Recurse -Force }
    $engineDest = Join-Path $EnginePayload "versions\$engineVersion"
    New-Item -ItemType Directory -Force -Path $engineDest | Out-Null

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # robocopy 用退出码表达结果
    try {
        & robocopy $src $engineDest /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
        $robocopyExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($robocopyExit -ge 8) { throw "复制引擎失败（robocopy 退出码 $robocopyExit）" }
    if (-not (Test-Path (Join-Path $engineDest "tela.exe")) -and
        -not (Test-Path (Join-Path $engineDest "bin\tela.exe"))) {
        throw "引擎复制后未找到 tela.exe：$engineDest"
    }

    # V100 分支：引擎目录必须携带 assets/ 与 presets/（对齐官方发布 zip 布局）。
    # assets/h3-act-scales.safetensors 等是 W4A4/W4A8/NVFP4 在线校准的必需文件，
    # assets/qwen2-tokenizer 是每次渲染 Codecs 阶段的 tokenizer；缺了会在
    # 用户机上报 "nvfp4 auto-calibration ... requires h3-act-scales" 或
    # "tokenizer not found"。这里从 tela 源码树的 native/ 兜底补齐并校验。
    # 说明：engineDir 若是官方发布 zip（bin/assets/presets 布局），robocopy /E
    # 已经带上这些目录，此步骤只做校验；若是裸构建目录（只有 exe），则补齐。
    $engineNative = Join-Path $src "native"
    # 裸构建目录（如 native\build-sm70）的 assets/presets 在其父级 native\ 下。
    $engineParent = Split-Path $src -Parent
    $assetsSrc = @($src, $engineNative, $engineParent) |
        Where-Object { Test-Path (Join-Path $_ "assets") } |
        Select-Object -First 1
    $presetsSrc = @($src, $engineNative, $engineParent) |
        Where-Object { Test-Path (Join-Path $_ "presets") } |
        Select-Object -First 1
    if (-not $assetsSrc -or -not $presetsSrc) {
        throw "引擎源目录缺少 assets/presets，且未找到 tela 源码树（src、src\native、src 父级）可兜底：$src"
    }
    foreach ($name in @("assets", "presets")) {
        $from = Join-Path (& { if ($name -eq "assets") { $assetsSrc } else { $presetsSrc } }) $name
        $destDir = Join-Path $engineDest $name
        if (-not (Test-Path $destDir)) {
            New-Item -ItemType Directory -Force -Path $destDir | Out-Null
            Copy-Item (Join-Path $from "*") $destDir -Recurse -Force
            Write-Ok "已补齐引擎 $name\（来源：$from）"
        }
        if (-not (Get-ChildItem $destDir -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1)) {
            throw "引擎 $name\ 为空：$destDir"
        }
    }
    $requiredAssets = @(
        "h3-act-scales.safetensors",
        "h3-image-act-scales.safetensors",
        "qwen3vl-act-scales.safetensors"
    )
    foreach ($asset in $requiredAssets) {
        Assert-File (Join-Path $engineDest "assets\$asset") "引擎 assets\ 缺少 $asset（W4A4/W4A8/NVFP4 校准必需）"
    }
    Assert-File (Join-Path $engineDest "assets\qwen2-tokenizer\vocab.json") "引擎 assets\qwen2-tokenizer 缺少 vocab.json（渲染 tokenizer 必需）"
    Assert-File (Join-Path $engineDest "presets\default.txt") "引擎 presets\ 缺少 default.txt（无 --checkpoint 时的默认 preset）"

    $engineMb = [math]::Round(((Get-ChildItem $EnginePayload -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Ok "tela $engineVersion -> build\payload\engines\tela（$engineMb MB）"
} else {
    if (Test-Path $EnginePayload) { Remove-Item $EnginePayload -Recurse -Force }
    Write-Ok "未指定 -EngineDir，安装包不内置引擎（首次启动可在应用内下载）"
}

# ---------------------------------------------------------------- 1. 前端
# node_modules 健康守卫（2026-12-22）：备份/复制工具把 pnpm symlink 展开成不完整
# 实体目录后，pnpm 默认布局会陷入 rename EPERM 死循环（CPU 空转、0 文件写入），
# 曾导致一次打包卡死近 1 小时。web\.npmrc 已固化 node-linker=hoisted（纯复制、
# 无 rename 链，全量重装约 6 秒）。这里再加两道防线：
#   1) 安装前用 lockfile 包数抽查 node_modules，不完整或 .modules.yaml 缺失就整删重装；
#   2) install 超时（默认 300 秒）看门狗，超时杀进程、删 node_modules 重装一次。
if (-not $SkipWeb) {
    Write-Step "构建前端"
    $pnpm = Get-Command pnpm -ErrorAction SilentlyContinue
    if (-not $pnpm) { throw "未找到 pnpm，请先安装 Node.js 18+ 并启用 pnpm" }

    Push-Location $Web
    try {
        $modulesDir = Join-Path $Web "node_modules"
        # 健康判定：hoisted 布局的 .pnpm 计数天然小于 lockfile 总包数（子依赖去重），
        # 计数比较会误报；改用三类可靠信号——
        #   a) .modules.yaml 缺失（pnpm 从未在此目录完成过安装）；
        #   b) package.json 的直接依赖在顶层 node_modules 缺目录（备份展开截断的典型症状）；
        #   c) 存在 pnpm 卡死遗留的 *_tmp_* 目录。
        $modulesState = Join-Path $modulesDir ".modules.yaml"
        $missingDeps = @()
        $pkgJson = Get-Content (Join-Path $Web "package.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $directDeps = @()
        foreach ($section in @("dependencies", "devDependencies")) {
            if ($pkgJson.$section) { $directDeps += ($pkgJson.$section.PSObject.Properties.Name) }
        }
        foreach ($dep in $directDeps) {
            if (-not (Test-Path (Join-Path $modulesDir $dep.Replace("/", "\")))) { $missingDeps += $dep }
        }
        $tmpLeftovers = @(Get-ChildItem $modulesDir -Recurse -Directory -Filter "*_tmp_*" -ErrorAction SilentlyContinue)
        $looksBroken = (-not (Test-Path $modulesState)) -or
                       ($missingDeps.Count -gt 0) -or
                       ($tmpLeftovers.Count -gt 0)
        if ($looksBroken -and (Test-Path $modulesDir)) {
            $reason = if (-not (Test-Path $modulesState)) { ".modules.yaml 缺失" }
                      elseif ($missingDeps.Count -gt 0) { "缺直接依赖: $($missingDeps -join ', ')" }
                      else { "存在 $($tmpLeftovers.Count) 个 *_tmp_* 卡死残留" }
            Write-Warn2 "node_modules 不完整（$reason）——删除后全量重装"
            Remove-Item $modulesDir -Recurse -Force -ErrorAction SilentlyContinue
        }

        $webLog = Join-Path $Build "web-build.log"
        if (Test-Path $webLog) { Remove-Item $webLog -Force }

        function Invoke-PnpmInstall {
            # pnpm 在 PATH 上是 .ps1/.cmd 脚本，Start-Process 不能直接执行；
            # 经 cmd /c pnpm.cmd 启动才能拿到可等待的真实进程。
            $p = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "pnpm.cmd", "install", "--reporter=append-only" `
                -WorkingDirectory $Web -NoNewWindow -PassThru `
                -RedirectStandardOutput $webLog -RedirectStandardError (Join-Path $Build "web-build.err.log")
            if (-not $p.WaitForExit(300000)) {
                Write-Warn2 "pnpm install 超过 300 秒未完成——判定卡死，结束进程并重装 node_modules"
                try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
                Start-Sleep -Seconds 2
                if (Test-Path $modulesDir) { Remove-Item $modulesDir -Recurse -Force -ErrorAction SilentlyContinue }
                return -1
            }
            # cmd /c 包装下 ExitCode 可能为 null（cmd 未显式传递退出码时）；
            # 以日志中的 "Done in" 作为成功兜底，避免把成功安装误判为失败。
            if ($null -eq $p.ExitCode) {
                $logText = Get-Content $webLog -Raw -ErrorAction SilentlyContinue
                if ($logText -match "Done in ") { return 0 }
                return -2
            }
            return $p.ExitCode
        }

        $installExit = Invoke-PnpmInstall
        if ($installExit -ne 0) {
            Write-Warn2 "第一次安装失败/超时，删除 node_modules 重试一次"
            if (Test-Path $modulesDir) { Remove-Item $modulesDir -Recurse -Force -ErrorAction SilentlyContinue }
            $installExit = Invoke-PnpmInstall
        }
        if ($installExit -ne 0) {
            Get-Content $webLog -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
            throw "pnpm install 失败（退出码 $installExit）"
        }

        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"   # pnpm 把脚本命令行写到 stderr
        try {
            & pnpm build *>> $webLog
            $buildExit = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($buildExit -ne 0) {
            Get-Content $webLog -Tail 30 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
            throw "pnpm build 失败（退出码 $buildExit）"
        }
    } finally {
        Pop-Location
    }
    Assert-File (Join-Path $Web "dist\index.html") "前端构建未产出 index.html"
    Write-Ok "web\dist 已生成"
} else {
    Write-Step "跳过前端（-SkipWeb）"
    Assert-File (Join-Path $Web "dist\index.html") "web\dist 不存在，无法跳过前端构建"
    Write-Ok "复用现有 web\dist"
}

# ---------------------------------------------------------------- 2. PyInstaller
if (-not $SkipApp) {
    Write-Step "PyInstaller 打包应用"
    $spec = Join-Path $Root "TelaDesktop.spec"
    Assert-File $spec "缺少 TelaDesktop.spec"

    # A previously built app that is still running holds logs\*.log open and
    # makes the delete below fail. Reap anything running from the directory we
    # are about to replace (matched by path, so a copy elsewhere is untouched).
    $running = Get-Process -Name "TelaDesktop" -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($AppDir, [StringComparison]::OrdinalIgnoreCase) }
    foreach ($proc in $running) {
        Write-Warn2 "上一次构建的进程仍在运行（pid $($proc.Id)），正在结束"
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($running) { Start-Sleep -Milliseconds 500 }

    if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # PyInstaller 往 stderr 写日志
    try {
        & $PythonExe -m PyInstaller `
            --noconfirm --clean `
            --distpath $Dist `
            --workpath (Join-Path $Build "pyinstaller") `
            $spec 2>&1 | ForEach-Object { Write-Host "  $_" }
        $pyiExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($pyiExit -ne 0) { throw "PyInstaller 打包失败（退出码 $pyiExit）" }

    Assert-File (Join-Path $AppDir "TelaDesktop.exe") "PyInstaller 未生成 TelaDesktop.exe"
    # .NET Framework 会把某些位置（网络盘、被标记为 Internet 区域的目录）上的程序集
    # 当作远程加载并拒绝解析，pythonnet 的 Python.Runtime.dll 因此加载失败，
    # 表现为「WebView2 窗口创建失败」并降级到浏览器。随 exe 附带 app.config，
    # 显式允许从远程位置加载该程序集（应用只加载自身目录内的 DLL）。
    $appConfig = Join-Path $Root "installer\TelaDesktop.exe.config"
    Assert-File $appConfig "缺少 installer\TelaDesktop.exe.config"
    Copy-Item $appConfig (Join-Path $AppDir "TelaDesktop.exe.config") -Force

    # V100 branch: bundle FFmpeg next to the client and prefer it over system
    # PATH. If -FfmpegBinDir is omitted, fall back to the host's PATH ffmpeg.
    $ffmpegSrc = $FfmpegBinDir
    if (-not $ffmpegSrc -or -not (Test-Path $ffmpegSrc)) {
        $hostFfmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
        if ($hostFfmpeg) { $ffmpegSrc = Split-Path $hostFfmpeg.Source -Parent }
    }
    if ($ffmpegSrc -and (Test-Path (Join-Path $ffmpegSrc "ffmpeg.exe"))) {
        $ffmpegDest = Join-Path $AppDir "tools\ffmpeg\bin"
        if (Test-Path $ffmpegDest) { Remove-Item $ffmpegDest -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $ffmpegDest | Out-Null
        Copy-Item (Join-Path $ffmpegSrc "ffmpeg.exe") (Join-Path $ffmpegDest "ffmpeg.exe") -Force
        if (Test-Path (Join-Path $ffmpegSrc "ffprobe.exe")) {
            Copy-Item (Join-Path $ffmpegSrc "ffprobe.exe") (Join-Path $ffmpegDest "ffprobe.exe") -Force
        }
        Write-Ok "FFmpeg 已复制进客户端目录：tools\ffmpeg\bin"
    }

    # V100 branch: ship the staged engine inside the onedir client as well, not
    # only inside the NSIS installer payload. The frozen app uses its own dir as
    # data root, so engines/tela must exist next to TelaDesktop.exe.
    if ($EngineDir -and (Test-Path $EnginePayload)) {
        $installedEngineRoot = Join-Path $AppDir "engines\tela"
        if (Test-Path $installedEngineRoot) { Remove-Item $installedEngineRoot -Recurse -Force }
        New-Item -ItemType Directory -Force -Path (Split-Path $installedEngineRoot) | Out-Null
        Copy-Item $EnginePayload $installedEngineRoot -Recurse -Force
        Write-Ok "V100 引擎已复制进客户端目录：engines\tela"
    }

    # V100 branch: CUDA 12 runtime DLLs. Official-layout engine zips already
    # carry cudart64_12.dll / cublasLt64_12.dll in their bin/ directory, so do
    # not duplicate them next to TelaDesktop.exe (cublasLt64_12 alone is 660 MB).
    # Only the legacy bare-tela.exe layout needs the DLLs copied in.
    $cudaDlls = @("cudart64_12.dll", "cublasLt64_12.dll")
    $engineBinDir = $null
    if ($EngineDir -and (Test-Path $installedEngineRoot)) {
        $installedExe = Get-ChildItem $installedEngineRoot -Recurse -Filter "tela.exe" -File -ErrorAction SilentlyContinue |
                        Select-Object -First 1 -ExpandProperty FullName
        if ($installedExe) { $engineBinDir = Split-Path $installedExe -Parent }
    }
    $engineHasCuda = $engineBinDir -and
        (@($cudaDlls | Where-Object { Test-Path (Join-Path $engineBinDir $_) }).Count -eq $cudaDlls.Count)
    if ($engineHasCuda) {
        Write-Ok "引擎自带 CUDA 12 运行库（$engineBinDir），跳过根目录重复复制"
    } else {
        $cudaSrc = $CudaBinDir
        if (-not $cudaSrc -or -not (Test-Path $cudaSrc)) {
            $cudaSrc = "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.8\bin"
        }
        $cudaFound = @($cudaDlls | Where-Object { Test-Path (Join-Path $cudaSrc $_) })
        if ($cudaFound.Count -ne $cudaDlls.Count) {
            $missing = ($cudaDlls | Where-Object { -not (Test-Path (Join-Path $cudaSrc $_)) }) -join ", "
            throw "缺少 CUDA 12 运行库 DLL：$missing（目录：$cudaSrc）"
        }
        foreach ($dll in $cudaDlls) {
            Copy-Item (Join-Path $cudaSrc $dll) (Join-Path $AppDir $dll) -Force
        }
        Write-Ok "CUDA 12 运行库已复制进客户端目录：cudart64_12.dll / cublasLt64_12.dll"
    }


    $sizeMb = [math]::Round(((Get-ChildItem $AppDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Ok "dist\TelaDesktop 已生成（$sizeMb MB）"
} else {
    Write-Step "跳过 PyInstaller（-SkipApp）"
    Assert-File (Join-Path $AppDir "TelaDesktop.exe") "dist\TelaDesktop 不存在，无法跳过打包"
    Write-Ok "复用现有 dist\TelaDesktop"
}

# ---------------------------------------------------------------- 3. 冒烟测试
Write-Step "冒烟测试（--smoke-test）"
$exe = Join-Path $AppDir "TelaDesktop.exe"
$smokeJson = Join-Path $Build "smoke.json"
if (Test-Path $smokeJson) { Remove-Item $smokeJson -Force }
$env:TELA_DATA_DIR = Join-Path $Build "smoke-data"
$smokeStdout = Join-Path $Build "smoke.stdout.txt"
$smokeStderr = Join-Path $Build "smoke.stderr.txt"
try {
    $smokeProc = Start-Process -FilePath $exe `
        -ArgumentList @("--smoke-test", "--smoke-out", $smokeJson) `
        -Wait -PassThru -NoNewWindow `
        -RedirectStandardOutput $smokeStdout `
        -RedirectStandardError $smokeStderr
    $smokeExit = $smokeProc.ExitCode
} finally {
    Remove-Item Env:\TELA_DATA_DIR -ErrorAction SilentlyContinue
}
if ($smokeExit -ne 0) {
    Write-Warn2 (Get-Content $smokeStderr -Raw -ErrorAction SilentlyContinue)
    throw "打包产物冒烟测试失败（退出码 $smokeExit）"
}
Assert-File $smokeJson "冒烟测试未写出结果文件"
$smoke = Get-Content $smokeJson -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $smoke.ok) { throw "冒烟测试结果异常：$($smoke | ConvertTo-Json -Depth 4)" }
Write-Ok "HTTP 健康检查通过（pid $($smoke.health.pid)，端口 $($smoke.health.port)）"
Write-Ok "引擎状态：active=$($smoke.engine.active)，installable=$($smoke.engine.installable)"
if ($smoke.hardware) {
    Write-Ok "硬件：$($smoke.hardware.gpu.name)（$($smoke.hardware.readiness.level) · 驱动 $($smoke.hardware.gpu.driver)）"
}

# 引擎资产完整性断言：直接调用内置内核的 doctor --json，确认 presets 被识别。
# 这防止"只复制了 tela.exe 而漏掉 assets/presets"的问题再次流入发布包
# （2026-12-21 客户反馈的 nvfp4 act-scales 报错正是这个原因）。
if ($smoke.engine.active) {
    $engineExeSmoke = Find-Tool @(
        (Join-Path $AppDir "engines\tela\versions\$($smoke.engine.active)\tela.exe"),
        (Join-Path $AppDir "engines\tela\versions\$($smoke.engine.active)\bin\tela.exe")
    )
    if ($engineExeSmoke) {
        $doctorJson = & $engineExeSmoke doctor --json 2>$null | Out-String
        $global:LASTEXITCODE = 0
        if ($doctorJson -notmatch '"presets"\s*:\s*\[' -or $doctorJson -match '"presets"\s*:\s*\[\s*\]') {
            throw "内核 doctor 未识别到 presets，引擎目录缺 assets/presets：$engineExeSmoke"
        }
        Write-Ok "内核资产校验通过（presets 已被 doctor 识别）"
    }
}

# The bootloader is a launcher: -Wait returns when it exits, which can be before
# the real GUI process does. A straggler keeps dist\TelaDesktop\logs\*.log open
# and the next build then fails to remove $AppDir, so reap anything still running
# from the freshly built exe (never a user's own copy elsewhere).
$stragglers = Get-Process -Name "TelaDesktop" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $exe }
foreach ($proc in $stragglers) {
    Write-Warn2 "冒烟测试残留进程 pid $($proc.Id)，正在结束"
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
}
if ($stragglers) { Start-Sleep -Milliseconds 500 }

# ---------------------------------------------------------------- 4. 安装包（已移除）
# V100 分支不再生成 NSIS 安装包：发布形态只有 onedir 的 dist\TelaDesktop
# （2026-12-22 移除 NSIS 流程，避免误跑出 TelaDesktop-Setup-*.exe 与发布副本
# 误导分发）。如需恢复安装包，从 git 历史 / 升级前备份取回本段与 installer\。

Write-Host "`n构建完成（未生成安装包）。" -ForegroundColor Green
Write-Host "  应用: $exe"
