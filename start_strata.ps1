$ErrorActionPreference = 'Stop'

$rootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$strataDir = Join-Path $rootDir "Strata"
if (-not (Test-Path (Join-Path $strataDir "terminal\current\strata.py"))) {
    $strataDir = $rootDir
}
if (-not (Test-Path (Join-Path $strataDir "terminal\current\strata.py"))) {
    $parentStrata = Join-Path (Split-Path -Parent $rootDir) "Strata"
    if (Test-Path (Join-Path $parentStrata "terminal\current\strata.py")) {
        $strataDir = $parentStrata
    }
}

$env:STRATA_DATA_DIR = $strataDir
$parentDir = Split-Path -Parent $strataDir
$isDriveRoot = ($parentDir -match '^[A-Za-z]:\\?$')
$env:STRATA_HOME = if ($isDriveRoot) { Join-Path $strataDir "StrataHome" } else { Join-Path $parentDir "StrataHome" }
if (Test-Path (Join-Path $strataDir "LocalAppData")) {
    $env:LOCALAPPDATA = Join-Path $strataDir "LocalAppData"
}
$env:PATH = "$(Join-Path $strataDir 'terminal\current\bin');$env:PATH"

$launchDir = Join-Path $env:LOCALAPPDATA "Strata\launch"
$activeProfileFile = Join-Path $strataDir "active_profile.txt"
$cfgFile = $null
if (Test-Path $activeProfileFile) {
    $lastProfile = (Get-Content $activeProfileFile -Raw -Encoding UTF8).Trim()
    if ($lastProfile -and (Test-Path (Join-Path $launchDir $lastProfile))) {
        $cfgFile = Get-Item (Join-Path $launchDir $lastProfile)
    }
}
if (-not $cfgFile) {
    $cfgFile = Get-ChildItem -Path $launchDir -Filter "*.json" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notmatch '\.choices\.json$|\.tmp$' } |
        Sort-Object @{Expression={ if ($_.Name -like 'compact-*') { 0 } else { 1 } }}, Name |
        Select-Object -First 1
}

if (-not $cfgFile) {
    Write-Error "未找到 Strata launch 配置文件，目录：$launchDir"
    exit 1
}

$cfgPath = $cfgFile.FullName
$cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
$argsList = @($cfg.args)
function Get-ArgVal($flag, $def = "default") {
    $i = [Array]::IndexOf($argsList, $flag)
    if ($i -ge 0 -and ($i + 1) -lt $argsList.Count) { return $argsList[$i + 1] }
    return $def
}

$listenHost = if ($cfg.host) { $cfg.host } else { "0.0.0.0" }
$listenPort = if ($cfg.port) { $cfg.port } else { 8080 }
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.InterfaceAlias -notmatch 'Loopback|VMware|vEthernet' -and $_.IPAddress -notmatch '^169\.254\.' } |
    Select-Object -First 1 -ExpandProperty IPAddress)
if (-not $lanIp) { $lanIp = "127.0.0.1" }

Write-Host "============================================================" -ForegroundColor DarkGray
Write-Host (" Strata ({0} · 自动适配启动)" -f $cfg.model_name) -ForegroundColor Yellow
Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host ("  部署目录     : {0}" -f $strataDir)
Write-Host ("  配置文件     : {0}" -f $cfgPath)
Write-Host ("  KV 精度      : {0}  (QSA_K8V4_TC={1})" -f (Get-ArgVal "--kv"), $cfg.env.STRATA_QSA_K8V4_TC)
Write-Host ("  上下文上限   : {0}  | Prefill 分块: {1}" -f (Get-ArgVal "--max-context"), (Get-ArgVal "--prefill"))
Write-Host ("  显存预留     : {0} MiB  | 内存保留: {1} GiB" -f (Get-ArgVal "--vram-reserve-mib"), $cfg.env.STRATA_RAM_KEEP_GIB)
Write-Host ("  PLE I/O      : {0}  | 投机解码 (--spec): {1}" -f (Get-ArgVal "--ple-io"), (Get-ArgVal "--spec" "0"))
Write-Host ("  异步专家交换 : adapt-async={0}, every={1}, swaps={2}, decay={3}" -f (Get-ArgVal "--adapt-async"), (Get-ArgVal "--adapt-every"), (Get-ArgVal "--adapt-swaps"), (Get-ArgVal "--adapt-decay"))
$visionInfo = "off"
if ($cfg.vision -and $cfg.vision.mmproj) {
    $vDev = if ($cfg.vision.gpu) { "gpu (elastic)" } else { "cpu (0 VRAM)" }
    $visionInfo = "{0}, max_tokens={1}" -f $vDev, $cfg.vision.max_tokens
}
Write-Host ("  图像与分流   : vision={0}  | pcie-frac={1}" -f $visionInfo, (Get-ArgVal "--pcie-frac" "auto"))
Write-Host ("  思考模式     : thinking={0}, effort={1}" -f $cfg.thinking, $cfg.effort)
$gpuDesc = "Auto"
$isSm75 = $false
try {
    $smi = (& nvidia-smi --query-gpu=name,compute_cap,memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1)
    if ($smi) {
        $gp = $smi -split ','
        $gpuDesc = "{0} (sm_{1}, {2} MiB)" -f $gp[0].Trim(), ($gp[1].Trim() -replace '\.', ''), $gp[2].Trim()
        $isSm75 = ($gp[1].Trim() -eq "7.5")
    }
} catch { }
Write-Host ("  目标显卡     : {0}" -f $gpuDesc)
if ($isSm75 -or $cfg.env.STRATA_SM75_PERF -eq "1") {
    Write-Host ("  20系内核开关 : SM75_PERF={0}, BF16_TC={1}, ADAPT_OVERLAP={2}, PF_FUSED_SM75={3}" -f $cfg.env.STRATA_SM75_PERF, $cfg.env.STRATA_BF16_TC, $cfg.env.STRATA_ADAPT_OVERLAP, $cfg.env.STRATA_PF_FUSED_SM75)
} else {
    Write-Host ("  通用内核开关 : ADAPT_OVERLAP={0}, BF16_TC={1}" -f $cfg.env.STRATA_ADAPT_OVERLAP, $cfg.env.STRATA_BF16_TC)
}
Write-Host ("  服务监听     : http://{0}:{1}  (局域网: http://{2}:{1})" -f $listenHost, $listenPort, $lanIp)
Write-Host ("  调优控制台   : http://127.0.0.1:8081/  (双击 strata_tuner_ui.bat)")
Write-Host "============================================================" -ForegroundColor DarkGray

strata serve --profile $cfgPath --host $listenHost --port $listenPort
