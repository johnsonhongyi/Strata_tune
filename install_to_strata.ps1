param(
    [string]$TargetRoot = "",
    [switch]$ApplyOptimalParams
)

$ErrorActionPreference = 'Stop'
$tuneRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not $TargetRoot) {
    $parentDir = Split-Path -Parent $tuneRoot
    $cand = Join-Path $parentDir "Strata"
    if (Test-Path (Join-Path $cand "terminal\current\strata.py")) {
        $TargetRoot = $parentDir
    } else {
        $TargetRoot = Read-Host "请输入已部署 Strata 项目的上级目录（包含 Strata\ 文件夹）或 Strata 根目录"
    }
}

$TargetRoot = $TargetRoot.Trim('"').TrimEnd('\')
$targetStrata = Join-Path $TargetRoot "Strata"
$scriptTarget = $TargetRoot
if (Test-Path (Join-Path $targetStrata "terminal\current\strata.py")) {
    # TargetRoot is a wrapper directory containing Strata\
    $scriptTarget = $TargetRoot
} elseif (Test-Path (Join-Path $TargetRoot "terminal\current\strata.py")) {
    # TargetRoot IS the Strata directory itself (e.g. D:\Strata); keep scripts inside it to avoid polluting drive root
    $targetStrata = $TargetRoot
    $scriptTarget = $TargetRoot
} else {
    Write-Error "未在 '$TargetRoot' 找到 terminal\current\strata.py，请确认目标 Strata 部署路径。"
    exit 1
}

Write-Host "目标启动脚本目录 : $scriptTarget" -ForegroundColor Cyan
Write-Host "目标 Strata 目录 : $targetStrata" -ForegroundColor Cyan

Copy-Item (Join-Path $tuneRoot "start_strata.ps1") (Join-Path $scriptTarget "start_strata.ps1") -Force
Copy-Item (Join-Path $tuneRoot "start_strata.bat") (Join-Path $scriptTarget "start_strata.bat") -Force
Copy-Item (Join-Path $tuneRoot "strata_tuner_ui.bat") (Join-Path $scriptTarget "strata_tuner_ui.bat") -Force
Copy-Item (Join-Path $tuneRoot "strata_tuner_silent.bat") (Join-Path $scriptTarget "strata_tuner_silent.bat") -Force

Copy-Item (Join-Path $tuneRoot "Strata\tuner_server.py") (Join-Path $targetStrata "tuner_server.py") -Force
Copy-Item (Join-Path $tuneRoot "Strata\tuner_ui.html") (Join-Path $targetStrata "tuner_ui.html") -Force
Copy-Item (Join-Path $tuneRoot "Strata\bench_eval.py") (Join-Path $targetStrata "bench_eval.py") -Force

Write-Host "已复制启动脚本与调优 UI 文件！" -ForegroundColor Green

if ($ApplyOptimalParams) {
    $gpuName = "Unknown"
    $gpuCap = ""
    $vramMib = 0
    try {
        $smi = (& nvidia-smi --query-gpu=name,compute_cap,memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1)
        if ($smi) {
            $parts = $smi -split ','
            $gpuName = $parts[0].Trim()
            if ($parts.Count -ge 2) { $gpuCap = $parts[1].Trim() }
            if ($parts.Count -ge 3) { $vramMib = [int][double]$parts[2].Trim() }
        }
    } catch { }
    $isSm75 = ($gpuCap -eq "7.5")
    $vramGib = if ($vramMib -gt 0) { [math]::Round($vramMib / 1024.0, 1) } else { 8.0 }
    $vramTier = if ($vramGib -lt 10.5) { "8GB" } elseif ($vramGib -lt 14.5) { "12GB" } elseif ($vramGib -lt 20.5) { "16GB" } else { "24GB+" }
    Write-Host ("检测到显卡: {0} (compute_cap={1}, sm_75={2}, 显存={3} GiB -> {4} 档)" -f $gpuName, $gpuCap, $isSm75, $vramGib, $vramTier) -ForegroundColor Cyan

    $launchDir = Join-Path $targetStrata "LocalAppData\Strata\launch"
    if (-not (Test-Path $launchDir)) { $launchDir = Join-Path $env:LOCALAPPDATA "Strata\launch" }
    $cfgFiles = Get-ChildItem -Path $launchDir -Filter "*.json" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notmatch '\.choices\.json$|\.tmp$' }
    foreach ($f in $cfgFiles) {
        $pyExe = Join-Path $targetStrata "terminal\current\python\python.exe"
        if (-not (Test-Path $pyExe)) { $pyExe = "python" }
        $sm75Flag = if ($isSm75) { "True" } else { "False" }
        $pyCode = @"
import json, pathlib
p = pathlib.Path(r'$($f.FullName)')
d = json.loads(p.read_text('utf-8'))
env = d.setdefault('env', {})
env.setdefault('STRATA_RAM_KEEP_GIB', '4')
env.setdefault('STRATA_ADAPT_OVERLAP', '1')
if ${sm75Flag}:
    env.update({
        'STRATA_SM75_PERF': '1', 'STRATA_BF16_TC': '1', 'STRATA_SELECT_SIMT': '1',
        'STRATA_ADAPT_OVERLAP': '1', 'STRATA_PF_FUSED_SM75': '1', 'STRATA_TC_SM75': '1',
        'STRATA_QSA_K8V4_TC': '1', 'STRATA_RAM_KEEP_GIB': '4'
    })
if not d.get('host'):
    d['host'] = '0.0.0.0'
p.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding='utf-8')
print('已按显卡架构自适应合并参数至:', p)
"@
        & $pyExe -c $pyCode
    }
}

Write-Host "迁移完成！现在可在 $scriptTarget 双击 start_strata.bat 或 strata_tuner_ui.bat。" -ForegroundColor Yellow
