"""Strata 性能调优 Web 服务（可移植自动适配版，对齐 Basalt 调优界面）。"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def _detect_strata_root() -> Path:
    """自动探测 Strata 部署根目录（支持命令行参数、环境变量或相对路径发现）。"""
    for i, arg in enumerate(sys.argv[1:], start=1):
        if arg == "--strata-root" and i + 1 < len(sys.argv):
            return Path(sys.argv[i + 1]).resolve()
    env_dir = os.environ.get("STRATA_DATA_DIR", "").strip()
    if env_dir and Path(env_dir).exists():
        return Path(env_dir).resolve()
    here = Path(__file__).resolve().parent
    for cand in (here, here.parent / "Strata", here.parent.parent / "Strata"):
        if (cand / "terminal" / "current" / "strata.py").exists() or (cand / "terminal" / "current" / "bin" / "strata.cmd").exists():
            return cand.resolve()
    return here


def _detect_config_path(strata_root: Path) -> Path:
    """自动发现 launch 目录下的主运行配置文件（优先记忆的最后一次配置，其次 compact-*.json）。"""
    launch_dirs = [
        strata_root / "LocalAppData" / "Strata" / "launch",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Strata" / "launch",
    ]
    last_file = strata_root / "active_profile.txt"
    last_name = last_file.read_text(encoding="utf-8").strip() if last_file.is_file() else ""
    for ldir in launch_dirs:
        if not ldir.exists():
            continue
        if last_name and (ldir / last_name).is_file():
            return ldir / last_name
        jsons = sorted(
            p for p in ldir.glob("*.json")
            if not p.name.endswith(".choices.json") and not p.name.endswith(".tmp")
        )
        for p in jsons:
            if p.name.startswith("compact-"):
                return p
        if jsons:
            return jsons[0]
    return strata_root / "LocalAppData" / "Strata" / "launch" / "compact-32k.json"


def _get_lan_ip() -> str:
    """获取本机局域网 IPv4 地址。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:  # noqa: BLE001
        return "127.0.0.1"


def _detect_gpu_profile() -> dict[str, Any]:
    """自动探测本机 NVIDIA GPU 型号、算力架构与显存容量。"""
    arch_names = {
        "7.5": "Turing",
        "8.0": "Ampere",
        "8.6": "Ampere",
        "8.7": "Ampere",
        "8.9": "Ada Lovelace",
        "9.0": "Hopper",
        "10.0": "Blackwell",
        "12.0": "Blackwell",
    }
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,compute_cap,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
            name = parts[0] if len(parts) >= 1 else "NVIDIA GPU"
            cap = parts[1] if len(parts) >= 2 else ""
            vram = int(float(parts[2])) if len(parts) >= 3 else 0
            arch_tag = f"sm_{cap.replace('.', '')}" if cap else "unknown"
            family = arch_names.get(cap, "CUDA")
            return {
                "ok": True,
                "name": name,
                "compute_cap": cap,
                "arch_tag": arch_tag,
                "arch_label": f"{family} ({arch_tag})" if cap else family,
                "vram_total_mib": vram,
                "is_sm75": cap == "7.5",
            }
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": False,
        "name": "Unknown GPU",
        "compute_cap": "",
        "arch_tag": "unknown",
        "arch_label": "Unknown",
        "vram_total_mib": 0,
        "is_sm75": False,
    }


GPU_PROFILE = _detect_gpu_profile()


def _build_vram_tier_recommendation(gpu: dict[str, Any]) -> dict[str, Any]:
    """根据显卡显存容量（8GB / 12GB / 16GB / 24GB+）与架构生成分档推荐参数与一键最优预设。"""
    vram_mib = int(gpu.get("vram_total_mib") or 0)
    vram_gib = round(vram_mib / 1024.0, 1) if vram_mib > 0 else 8.0
    is_sm75 = bool(gpu.get("is_sm75"))

    common_env = {
        "sm75_perf": is_sm75,
        "bf16_tc": is_sm75,
        "select_simt": is_sm75,
        "adapt_overlap": True,
        "pf_fused_sm75": is_sm75,
        "tc_sm75": is_sm75,
        "qsa_k8v4_tc": is_sm75,
    }

    if vram_gib < 10.5:
        tier_id = "8gb"
        tier_label = "8GB 级显存"
        expert_slots = "~1,500 槽位"
        summary = "显存紧凑型：优先保热专家驻留与低 KV 占用，建议关闭或 CPU 运行视觉模型"
        presets = [
            {
                "id": "tier_optimal",
                "label": f"★ 本卡一键最优（8GB 极速：{('k8v4' if is_sm75 else 'int8')} · 32K · 留{256 if is_sm75 else 384}M）",
                "params": {
                    "kv": "k8v4" if is_sm75 else "int8",
                    "max_context": 32768,
                    "vram_reserve_mib": 256 if is_sm75 else 384,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 3,
                    "prefill": "4096" if is_sm75 else "auto",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 80,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_balanced",
                "label": "日常稳态 / 外接屏（8GB 防 WDDM 抖动：int8 · 32K · 留512M）",
                "params": {
                    "kv": "int8",
                    "max_context": 32768,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 3,
                    "prefill": "4096",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 80,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_long_ctx",
                "label": "长上下文优先（8GB 128K 省显存：k8v4 · 128K · prefill=2048）",
                "params": {
                    "kv": "k8v4",
                    "max_context": 131072,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 3,
                    "prefill": "2048",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "0.35",
                    "vision_mode": "off",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 64,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
        ]
    elif vram_gib < 14.5:
        tier_id = "12gb"
        tier_label = "12GB 级显存"
        expert_slots = "~3,800 槽位"
        summary = "主流甜点级：可兼顾 int8 精度与 64K–128K 上下文，建议预留 512 MiB 防止桌面抢占"
        presets = [
            {
                "id": "tier_optimal",
                "label": "★ 本卡一键最优（12GB 均衡：int8 · 64K · 留512M · spec=4）",
                "params": {
                    "kv": "int8",
                    "max_context": 65536,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "auto",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 96,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_balanced",
                "label": "多任务稳态（12GB 高余量：int8 · 32K · 留768M）",
                "params": {
                    "kv": "int8",
                    "max_context": 32768,
                    "vram_reserve_mib": 768,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 3,
                    "prefill": "auto",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 80,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_long_ctx",
                "label": "长上下文优先（12GB 128K：k8v4 · 128K · 留512M）",
                "params": {
                    "kv": "k8v4",
                    "max_context": 131072,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "4096",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 80,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
        ]
    elif vram_gib < 20.5:
        tier_id = "16gb"
        tier_label = "16GB 级显存"
        expert_slots = "~5,800 槽位"
        summary = "高配甜点级：可原生驻留更多专家并开启 128K 上下文与 GPU 弹性视觉编码"
        presets = [
            {
                "id": "tier_optimal",
                "label": "★ 本卡一键最优（16GB 性能：int8 · 128K · 留512M · vision=gpu）",
                "params": {
                    "kv": "int8",
                    "max_context": 131072,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "auto",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "gpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 112,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_balanced",
                "label": "高吞吐稳态（16GB 留768M：int8 · 64K · prefill=8192）",
                "params": {
                    "kv": "int8",
                    "max_context": 65536,
                    "vram_reserve_mib": 768,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "8192",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "gpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 96,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_long_ctx",
                "label": "超长上下文（16GB 256K：k8v4 · 256K · vision=cpu）",
                "params": {
                    "kv": "k8v4",
                    "max_context": 262144,
                    "vram_reserve_mib": 512,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "4096",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "cpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 96,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
        ]
    else:
        tier_id = "24gb_plus"
        tier_label = "24GB+ 旗舰显存"
        expert_slots = "10,000+ 槽位 (高驻留)"
        summary = "旗舰显存级：大幅减少专家换入换出，支持高精度 KV、256K+ 长上下文与全 GPU 视觉"
        presets = [
            {
                "id": "tier_optimal",
                "label": "★ 本卡一键最优（24GB+ 旗舰：int8 · 128K · 留768M · vision=gpu）",
                "params": {
                    "kv": "int8",
                    "max_context": 131072,
                    "vram_reserve_mib": 768,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "auto",
                    "prefill_cpu_share": "0",
                    "pcie_frac": "auto",
                    "vision_mode": "gpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 128,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_balanced",
                "label": "高保真质量（24GB+ FP16 KV：fp16 · 64K · 留1024M）",
                "params": {
                    "kv": "fp16",
                    "max_context": 65536,
                    "vram_reserve_mib": 1024,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "auto",
                    "prefill_cpu_share": "0",
                    "pcie_frac": "auto",
                    "vision_mode": "gpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 128,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
            {
                "id": "tier_long_ctx",
                "label": "超长上下文（24GB+ 256K：int8 · 256K · 留768M）",
                "params": {
                    "kv": "int8",
                    "max_context": 262144,
                    "vram_reserve_mib": 768,
                    "ram_keep_gib": 4,
                    "ple_io": "direct",
                    "spec": 4,
                    "prefill": "8192",
                    "prefill_cpu_share": "auto",
                    "pcie_frac": "auto",
                    "vision_mode": "gpu",
                    "adapt_async": "1",
                    "adapt_every": 1,
                    "adapt_swaps": 128,
                    "adapt_decay": 0.97,
                    **common_env,
                },
            },
        ]

    return {
        "tier_id": tier_id,
        "tier_label": tier_label,
        "vram_gib": vram_gib,
        "expert_slots": expert_slots,
        "summary": summary,
        "presets": presets,
    }


STRATA_ROOT = _detect_strata_root()
if sys.stdout is None or sys.stderr is None:
    _log_f = (STRATA_ROOT / "tuner_service.log").open("a", encoding="utf-8", errors="replace")
    if sys.stdout is None:
        sys.stdout = _log_f
    if sys.stderr is None:
        sys.stderr = _log_f
CONFIG_PATH = _detect_config_path(STRATA_ROOT)
LAUNCH_DIR = CONFIG_PATH.parent
STRATA_PY = STRATA_ROOT / "terminal" / "current" / "strata.py"
PYTHON_EXE = STRATA_ROOT / "terminal" / "current" / "python" / "python.exe"
if not PYTHON_EXE.exists():
    PYTHON_EXE = Path(sys.executable)
BENCH_SCRIPT = Path(__file__).resolve().parent / "bench_eval.py"
HTML_PATH = Path(__file__).resolve().parent / "tuner_ui.html"
BENCH_HISTORY_FILE = STRATA_ROOT / "bench_history.jsonl"
TUNER_SETTINGS_FILE = STRATA_ROOT / "tuner_settings.json"


def _load_tuner_port() -> int:
    """读取持久化的调优控制台监听端口（默认 8081）。"""
    try:
        if TUNER_SETTINGS_FILE.is_file():
            data = json.loads(TUNER_SETTINGS_FILE.read_text(encoding="utf-8"))
            p = int(data.get("tuner_port", 8081))
            if 1024 <= p <= 65535:
                return p
    except Exception:  # noqa: BLE001
        pass
    return 8081


def _save_tuner_port(port: int) -> None:
    """持久化保存调优控制台监听端口。"""
    data: dict[str, Any] = {}
    try:
        if TUNER_SETTINGS_FILE.is_file():
            data = json.loads(TUNER_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    data["tuner_port"] = int(port)
    TUNER_SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


TUNER_PORT = _load_tuner_port()
_HTTP_SERVER: ThreadingHTTPServer | None = None
_RESTARTING_UI = False

_STATE_LOCK = threading.Lock()
_BENCH_STATE: dict[str, Any] = {"running": False, "output": "", "ok": None}
_PROC_LOCK = threading.Lock()
_MANAGED_PROC: subprocess.Popen[str] | None = None
_LOG_RING: deque[str] = deque(maxlen=250)


def _get_arg(args: list[str], flag: str, default: str = "") -> str:
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            return str(args[idx + 1])
    return default


def _set_arg(args: list[str], flag: str, value: str | None) -> list[str]:
    out: list[str] = []
    skip_next = False
    replaced = False
    for item in args:
        if skip_next:
            skip_next = False
            continue
        if item == flag:
            skip_next = True
            if value is not None and value != "":
                out.extend([flag, str(value)])
                replaced = True
            continue
        out.append(item)
    if not replaced and value is not None and value != "":
        out.extend([flag, str(value)])
    return out


def _get_log_path() -> Path:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if raw.get("log"):
            return Path(raw["log"])
    except Exception:  # noqa: BLE001
        pass
    return CONFIG_PATH.with_suffix(".engine.log")


def _find_vision_assets(args: list[str] | None = None) -> tuple[str, str]:
    """自动查找引擎目录下的 strata-vision.exe 与模型目录下的 mmproj.gguf（若仅有 Vision.strata 则自动转换）。"""
    exe_path = ""
    mmproj_path = ""
    comp_dirs = [
        STRATA_ROOT / "LocalAppData" / "Strata" / "components",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Strata" / "components",
    ]
    for cdir in comp_dirs:
        if cdir.exists():
            hits = sorted(cdir.rglob("strata-vision.exe"))
            if hits:
                exe_path = str(hits[0])
                break

    models_dir = STRATA_ROOT / "models"
    if not models_dir.exists():
        native_arg = _get_arg(args or [], "--native")
        if native_arg:
            models_dir = Path(native_arg).resolve().parent.parent.parent
    if models_dir.exists():
        hits = sorted(models_dir.rglob("*mmproj*.gguf"))
        if hits:
            mmproj_path = str(hits[0])
        else:
            strata_vis = sorted(models_dir.rglob("*Vision*.strata"))
            conv_tool = STRATA_ROOT / "terminal" / "current" / "tools" / "qwen4_vision_strata_to_gguf.py"
            if strata_vis and conv_tool.is_file():
                native_arg = _get_arg(args or [], "--native")
                base_dir = Path(native_arg).resolve().parent if native_arg else (strata_vis[0].parent / "main" / "compact")
                out_gguf = base_dir / "vision" / "mmproj.gguf"
                out_gguf.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    [str(PYTHON_EXE), str(conv_tool), "--strata", str(strata_vis[0]), "--out", str(out_gguf)],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=120,
                )
                if out_gguf.is_file():
                    mmproj_path = str(out_gguf)
    return exe_path, mmproj_path


STARTUP_VBS = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "StrataTunerSilent.vbs"


def is_autostart_enabled() -> bool:
    """检查当前用户启动目录是否已注册静默开机自启。"""
    return bool(os.environ.get("APPDATA")) and STARTUP_VBS.is_file()


def set_autostart(enabled: bool) -> dict[str, Any]:
    """开启或关闭 Windows 当前用户登录静默开机自启（无需管理员权限）。"""
    if not os.environ.get("APPDATA"):
        raise RuntimeError("未检测到 APPDATA 环境变量")
    if enabled:
        STARTUP_VBS.parent.mkdir(parents=True, exist_ok=True)
        pyw = STRATA_ROOT / "terminal" / "current" / "python" / "pythonw.exe"
        if not pyw.is_file():
            pyw = PYTHON_EXE
        tuner_py = Path(__file__).resolve()
        cmd = f'"{pyw}" "{tuner_py}" --autostart'
        vbs = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.Run "{cmd.replace(chr(34), chr(34)+chr(34))}", 0, False\n'
        )
        STARTUP_VBS.write_text(vbs, encoding="utf-8")
        return {"ok": True, "enabled": True, "message": f"已开启开机静默自启（随系统登录后台托管 {TUNER_PORT}+8080）。"}
    if STARTUP_VBS.exists():
        STARTUP_VBS.unlink()
    return {"ok": True, "enabled": False, "message": "已关闭开机静默自启。"}


def _profile_model_key(raw: dict[str, Any], fallback_stem: str = "") -> str:
    """提取配置文件所属物理模型的唯一标识（优先 --pack 路径，其次 --native 路径，最后 model_name）。"""
    args = list(raw.get("args") or [])
    pack_str = _get_arg(args, "--pack")
    if pack_str:
        try:
            return f"pack:{Path(pack_str).resolve()}".lower()
        except Exception:  # noqa: BLE001
            return f"pack:{pack_str}".lower()
    native_str = _get_arg(args, "--native") or _get_arg(args, "--model") or _get_arg(args, "--native-dense-gguf")
    if native_str:
        try:
            return f"native:{Path(native_str).resolve()}".lower()
        except Exception:  # noqa: BLE001
            return f"native:{native_str}".lower()
    return f"name:{str(raw.get('model_name') or fallback_stem).strip()}".lower()


def _list_profiles() -> list[dict[str, Any]]:
    """列出 launch 目录下适配当前选中模型的运行配置文件。"""
    if not LAUNCH_DIR.exists():
        return []
    active_key = ""
    try:
        if CONFIG_PATH.is_file():
            active_raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            active_key = _profile_model_key(active_raw, CONFIG_PATH.stem)
    except Exception:  # noqa: BLE001
        active_key = ""

    items: list[dict[str, Any]] = []
    for p in sorted(LAUNCH_DIR.glob("*.json")):
        if p.name.endswith(".choices.json") or p.name.endswith(".tmp"):
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if active_key and _profile_model_key(raw, p.stem) != active_key:
                continue
            args = list(raw.get("args") or [])
            vis = raw.get("vision")
            v_mode = ("gpu" if vis.get("gpu") else "cpu") if isinstance(vis, dict) and vis.get("mmproj") else "off"
            items.append({
                "name": p.name,
                "active": p.resolve() == CONFIG_PATH.resolve(),
                "model_name": str(raw.get("model_name", p.stem)),
                "kv": _get_arg(args, "--kv", "k8v4"),
                "max_context": int(_get_arg(args, "--max-context", "32768") or 32768),
                "vram_reserve_mib": int(_get_arg(args, "--vram-reserve-mib", "256") or 256),
                "vision_mode": v_mode,
            })
        except Exception:  # noqa: BLE001
            continue
    return items


def _find_model_pack_assets(pack_dir: Path) -> dict[str, str]:
    """根据 packs/<name> 目录自动匹配对应的 GGUF 权重、PLE、mmproj 与专家热力图文件。"""
    models_root = pack_dir.parent.parent  # .../models/models
    pack_name = pack_dir.name.lower()
    cand_dirs: list[Path] = []
    for d in models_root.iterdir() if models_root.exists() else []:
        if not d.is_dir() or d.name in ("packs", "mtp", "conversation-spill"):
            continue
        if d.name == "models":
            for sub in d.iterdir():
                if sub.is_dir():
                    cand_dirs.append(sub)
        else:
            cand_dirs.append(d)

    matched_dir: Path | None = None
    for d in cand_dirs:
        if not any(d.glob("*.gguf")):
            continue
        dn = d.name.lower()
        if dn in pack_name or pack_name in dn or dn.replace("-", "_") in pack_name.replace("-", "_"):
            matched_dir = d
            break
    if matched_dir is None and cand_dirs:
        # 优先按目录内 gguf 文件名匹配
        for d in cand_dirs:
            if any(pack_name.split("-")[0] in f.name.lower() for f in d.glob("*.gguf")):
                matched_dir = d
                break

    native_path = ""
    ple_path = ""
    mmproj_path = ""
    expert_prof = ""
    if matched_dir and matched_dir.exists():
        trunks = sorted(matched_dir.glob("trunk*.gguf"))
        shard1s = sorted(matched_dir.glob("*-00001-of-*.gguf"))
        shard2s = sorted(matched_dir.glob("*-00002-of-*.gguf"))
        if trunks:
            native_path = str(trunks[0])
        elif shard1s:
            native_path = str(shard1s[0])
        if shard2s:
            ple_path = str(shard2s[0])
        mmprojs = sorted(matched_dir.glob("*mmproj*.gguf"))
        if mmprojs:
            mmproj_path = str(mmprojs[0])
        exps = sorted(matched_dir.glob("expert-profile*.bin"))
        if exps:
            expert_prof = str(exps[0])
    if not expert_prof:
        ctrl_data = STRATA_ROOT / "control" / "data"
        if (ctrl_data / "expert-profile.bin").is_file():
            expert_prof = str(ctrl_data / "expert-profile.bin")
    return {
        "native": native_path,
        "ple_gguf": ple_path,
        "mmproj": mmproj_path,
        "expert_profile": expert_prof,
    }


def _calc_model_size_gb(paths: list[str]) -> float:
    """统计模型关联文件与目录的去重总磁盘占用 (GiB)。"""
    seen: set[str] = set()
    total = 0
    for raw in paths:
        if not raw:
            continue
        p = Path(raw)
        if not p.exists():
            continue
        key = str(p.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if p.is_file():
                total += p.stat().st_size
            elif p.is_dir():
                for f in p.rglob("*"):
                    if f.is_file():
                        total += f.stat().st_size
        except Exception:  # noqa: BLE001
            continue
    return round(total / (1024 ** 3), 1)


_GGUF_META_CACHE: dict[str, dict[str, Any]] = {}


def _read_gguf_metadata(gguf_path: str) -> dict[str, Any]:
    """零依赖读取 GGUF 文件头元数据（名称、架构、原生上下文、层数、专家数、量化作者与标签）。"""
    if not gguf_path:
        return {}
    p = Path(gguf_path)
    if not p.is_file():
        return {}
    try:
        st = p.stat()
        cache_key = f"{p.resolve()}:{st.st_mtime_ns}:{st.st_size}"
    except Exception:  # noqa: BLE001
        return {}
    if cache_key in _GGUF_META_CACHE:
        return _GGUF_META_CACHE[cache_key]

    import struct

    fmts = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
    out: dict[str, Any] = {}
    try:
        with p.open("rb") as f:
            hdr = f.read(24)
            if len(hdr) < 24:
                return {}
            magic, _ver, _n_t, n_kv = struct.unpack("<4sIQQ", hdr)
            if magic != b"GGUF":
                return {}

            def r_str() -> str:
                n = struct.unpack("<Q", f.read(8))[0]
                return f.read(n).decode("utf-8", "replace")

            def skip_str() -> None:
                n = struct.unpack("<Q", f.read(8))[0]
                f.seek(n, 1)

            def r_val(t: int, keep: bool = True) -> Any:
                if t in fmts:
                    sz = struct.calcsize("<" + fmts[t])
                    raw_b = f.read(sz)
                    return struct.unpack("<" + fmts[t], raw_b)[0] if keep and len(raw_b) == sz else None
                if t == 8:
                    return r_str() if keep else (skip_str(), None)[1]
                if t == 9:
                    et, cnt = struct.unpack("<IQ", f.read(12))
                    if et in fmts and cnt > 32:
                        f.seek(struct.calcsize("<" + fmts[et]) * cnt, 1)
                        return None
                    vals = [r_val(et, keep and cnt <= 32) for _ in range(cnt)]
                    return vals if keep and cnt <= 32 else None
                return None

            for _ in range(min(n_kv, 512)):
                k = r_str()
                t = struct.unpack("<I", f.read(4))[0]
                keep = not k.startswith("tokenizer.ggml.")
                v = r_val(t, keep)
                if keep and v is not None:
                    out[k] = v
    except Exception:  # noqa: BLE001
        out = {}
    _GGUF_META_CACHE[cache_key] = out
    return out


def _inspect_chat_template_caps(pack_dir: str) -> list[str]:
    """从分词器 chat_template.jinja 自动探测思考模式与工具调用能力。"""
    caps: list[str] = []
    if not pack_dir:
        return caps
    tpl = Path(pack_dir) / "tokenizer" / "chat_template.jinja"
    if not tpl.is_file():
        return caps
    try:
        txt = tpl.read_text(encoding="utf-8", errors="replace")
        if "<think>" in txt or "enable_thinking" in txt:
            caps.append("深度思考")
        if "<tool_call>" in txt or "tools" in txt:
            caps.append("工具调用")
    except Exception:  # noqa: BLE001
        pass
    return caps


def _describe_model(
    name: str,
    has_vision: bool,
    has_mtp: bool,
    size_gb: float,
    native_path: str = "",
    pack_dir: str = "",
) -> dict[str, Any]:
    """优先从 GGUF 文件头与 chat_template.jinja 自动提取模型架构、上下文、量化、能力与简介。"""
    gguf_meta = _read_gguf_metadata(native_path)
    arch = str(gguf_meta.get("general.architecture", "")).strip()
    display_name = str(gguf_meta.get("general.name", "")).strip() or name
    size_label = str(gguf_meta.get("general.size_label", "")).strip()
    quant_by = str(gguf_meta.get("general.quantized_by", "")).strip()
    desc_raw = str(gguf_meta.get("general.description", "")).strip()
    tags = [str(t).lower() for t in (gguf_meta.get("general.tags") or []) if isinstance(t, str)]

    native_ctx = 0
    blocks = 0
    experts = 0
    experts_used = 0
    for k, v in gguf_meta.items():
        if k.endswith(".context_length") and isinstance(v, int):
            native_ctx = v
        elif k.endswith(".block_count") and isinstance(v, int):
            blocks = v
        elif k.endswith(".expert_count") and isinstance(v, int):
            experts = v
        elif k.endswith(".expert_used_count") and isinstance(v, int):
            experts_used = v

    low = f"{name} {display_name} {' '.join(tags)}".lower()
    quant = "未知"
    for q in ("iq1_m", "ud-iq4_xs", "iq4_xs", "q4_k_xl", "q4_k_m", "q4_0", "q8_0", "bf16", "fp16"):
        if q in low:
            quant = q.upper()
            break

    caps = _inspect_chat_template_caps(pack_dir)
    if has_vision:
        caps.append("图像视觉")
    if has_mtp:
        caps.append("MTP 投机加速")

    domain_parts: list[str] = []
    if "code" in tags or "coder" in low:
        domain_parts.append("代码生成与工程编程")
    else:
        domain_parts.append("通用对话与综合推理")
    if experts > 0:
        domain_parts.append(f"MoE 混合专家 ({experts}选{experts_used or '?'})")
    if caps:
        domain_parts.extend(caps)
    domain = " · ".join(domain_parts)

    arch_bits = [b for b in (arch, f"{blocks}层" if blocks else "", size_label) if b]
    ctx_txt = f"{native_ctx // 1024}K" if native_ctx >= 1024 else (str(native_ctx) if native_ctx else "未知")
    summary_parts = [f"{display_name}"]
    if arch_bits:
        summary_parts.append(f"架构 {' / '.join(arch_bits)}")
    if native_ctx:
        summary_parts.append(f"原生上下文 {ctx_txt}")
    if quant_by:
        summary_parts.append(f"量化来源 {quant_by}")
    if desc_raw:
        summary_parts.append(desc_raw)
    summary = "；".join(summary_parts) + f"。磁盘占用 {size_gb} GiB。"

    modality = "文本 + 图像 (Vision)" if has_vision else "纯文本"
    return {
        "quant": quant,
        "modality": modality,
        "domain": domain,
        "native_context": native_ctx,
        "summary": summary,
    }


def _scan_models() -> list[dict[str, Any]]:
    """按物理模型去重扫描 launch 配置与 models/packs 下已准备好的模型包。"""
    grouped: dict[str, dict[str, Any]] = {}
    seen_packs: set[str] = set()
    active_resolved = CONFIG_PATH.resolve()

    if LAUNCH_DIR.exists():
        for p in sorted(LAUNCH_DIR.glob("*.json")):
            if p.name.endswith(".choices.json") or p.name.endswith(".tmp"):
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                args = list(raw.get("args") or [])
                mkey = _profile_model_key(raw, p.stem)
                pack_str = _get_arg(args, "--pack")
                if pack_str:
                    seen_packs.add(str(Path(pack_str).resolve()).lower())
                is_active = p.resolve() == active_resolved
                if mkey not in grouped:
                    vis = raw.get("vision")
                    mmproj_str = str(vis.get("mmproj", "")) if isinstance(vis, dict) else ""
                    mtp_str = _get_arg(args, "--mtp")
                    native_str = _get_arg(args, "--native") or _get_arg(args, "--model") or _get_arg(args, "--native-dense-gguf")
                    size_gb = _calc_model_size_gb([
                        pack_str,
                        native_str,
                        _get_arg(args, "--ple-gguf"),
                        mmproj_str,
                    ])
                    mname = str(raw.get("model_name", p.stem))
                    meta = _describe_model(mname, bool(mmproj_str), bool(mtp_str), size_gb, native_str, pack_str)
                    grouped[mkey] = {
                        "id": f"model:{mkey}",
                        "model_name": mname,
                        "profile_name": p.name,
                        "profile_count": 1,
                        "pack_dir": pack_str,
                        "active": is_active,
                        "configured": True,
                        "size_gb": size_gb,
                        **meta,
                    }
                else:
                    grouped[mkey]["profile_count"] += 1
                    if is_active:
                        grouped[mkey]["active"] = True
                        grouped[mkey]["profile_name"] = p.name
            except Exception:  # noqa: BLE001
                continue

    models: list[dict[str, Any]] = []
    for entry in grouped.values():
        cnt = entry["profile_count"]
        entry["label"] = f"{entry['model_name']} ({entry['size_gb']} GiB · {cnt} 套配置)"
        models.append(entry)

    packs_roots = [
        STRATA_ROOT / "models" / "models" / "packs",
        STRATA_ROOT / "models" / "packs",
    ]
    for pr in packs_roots:
        if not pr.exists():
            continue
        for pack_dir in sorted(pr.iterdir()):
            if not pack_dir.is_dir():
                continue
            if not ((pack_dir / ".strata-prepared.json").is_file() or (pack_dir / "dense.bin").is_file()):
                continue
            resolved_key = str(pack_dir.resolve()).lower()
            if resolved_key in seen_packs:
                continue
            seen_packs.add(resolved_key)
            assets = _find_model_pack_assets(pack_dir)
            size_gb = _calc_model_size_gb([
                str(pack_dir),
                assets.get("native", ""),
                assets.get("ple_gguf", ""),
                assets.get("mmproj", ""),
            ])
            meta = _describe_model(
                pack_dir.name,
                bool(assets.get("mmproj")),
                False,
                size_gb,
                assets.get("native", ""),
                str(pack_dir),
            )
            models.append({
                "id": f"pack:{pack_dir.name}",
                "label": f"{pack_dir.name} ({size_gb} GiB · 自动生成配置)",
                "model_name": pack_dir.name,
                "profile_name": None,
                "profile_count": 0,
                "pack_dir": str(pack_dir),
                "active": False,
                "configured": False,
                "size_gb": size_gb,
                **meta,
            })
    return models


def select_model(model_id: str) -> dict[str, Any]:
    """切换当前模型；若该模型尚无 launch/*.json 配置，则自动按当前硬件分档生成。"""
    global CONFIG_PATH
    if model_id.startswith("model:"):
        target_key = model_id[len("model:"):]
        if LAUNCH_DIR.exists():
            candidates: list[Path] = []
            for p in sorted(LAUNCH_DIR.glob("*.json")):
                if p.name.endswith(".choices.json") or p.name.endswith(".tmp"):
                    continue
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    if _profile_model_key(raw, p.stem) == target_key:
                        candidates.append(p)
                except Exception:  # noqa: BLE001
                    continue
            if candidates:
                chosen = next((c for c in candidates if c.resolve() == CONFIG_PATH.resolve()), candidates[0])
                return select_profile(chosen.name)
        raise FileNotFoundError(f"未找到模型对应的配置文件: {target_key}")
    if model_id.startswith("profile:"):
        return select_profile(model_id[len("profile:"):])
    if not model_id.startswith("pack:"):
        raise ValueError(f"未知模型标识: {model_id}")
    pack_name = model_id[len("pack:"):]
    pack_dir = None
    for pr in (STRATA_ROOT / "models" / "models" / "packs", STRATA_ROOT / "models" / "packs"):
        cand = pr / pack_name
        if cand.is_dir():
            pack_dir = cand
            break
    if pack_dir is None:
        raise FileNotFoundError(f"未找到模型包: {pack_name}")

    target_cfg = LAUNCH_DIR / f"{pack_name}.json"
    if target_cfg.is_file():
        return select_profile(target_cfg.name)

    base_raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
    assets = _find_model_pack_assets(pack_dir)
    tier = _build_vram_tier_recommendation(GPU_PROFILE)
    opt = tier["presets"][0]["params"]

    args: list[str] = ["--pack", str(pack_dir)]
    if assets["native"]:
        args.extend(["--native", assets["native"]])
    if assets["ple_gguf"]:
        args.extend(["--ple-gguf", assets["ple_gguf"]])
    if assets["expert_profile"]:
        args.extend(["--expert-profile", assets["expert_profile"]])
    args.extend([
        "--expert-cache", "auto",
        "--prefill", str(opt.get("prefill", "auto")),
        "--spec", str(opt.get("spec", 3)),
        "--spec-min-p", "0.5",
        "--max-context", str(opt.get("max_context", 32768)),
        "--kv", str(opt.get("kv", "int8")),
        "--vram-reserve-mib", str(opt.get("vram_reserve_mib", 512)),
        "--mmap-experts",
        "--prompt-cache-spread",
    ])

    new_raw: dict[str, Any] = {
        "exe": base_raw.get("exe", "component:strata-engine"),
        "args": args,
        "cwd": base_raw.get("cwd", str(STRATA_ROOT / "control")),
        "tokenizer": str(pack_dir / "tokenizer"),
        "model_name": pack_name,
        "log": str(target_cfg.with_suffix(".engine.log")),
        "lib_dirs": base_raw.get("lib_dirs", []),
        "port": int(base_raw.get("port", 8080)),
        "host": str(base_raw.get("host", "0.0.0.0")),
        "gpu": int(base_raw.get("gpu", 0)),
        "gpus_asked": True,
        "open_browser": False,
        "effort": str(base_raw.get("effort", "high")),
        "thinking": str(base_raw.get("thinking", "on")),
        "env": {
            "STRATA_RAM_KEEP_GIB": str(opt.get("ram_keep_gib", 4)),
            "STRATA_ADAPT_OVERLAP": "1",
        },
    }
    if base_raw.get("api_key"):
        new_raw["api_key"] = base_raw["api_key"]
    v_exe, _ = _find_vision_assets(args)
    if v_exe and assets["mmproj"] and assets["native"]:
        args.append("--vision")
        new_raw["vision"] = {
            "exe": v_exe,
            "mmproj": assets["mmproj"],
            "model": assets["native"],
            "gpu": opt.get("vision_mode") == "gpu",
            "elastic": opt.get("vision_mode") == "gpu",
            "max_tokens": 300,
        }
    new_raw["args_written"] = list(args)
    LAUNCH_DIR.mkdir(parents=True, exist_ok=True)
    target_cfg.write_text(json.dumps(new_raw, indent=1, ensure_ascii=False), encoding="utf-8")
    CONFIG_PATH = target_cfg
    _remember_active_profile()
    return read_config_summary()


def _remember_active_profile() -> None:
    """持久化记住最后一次选中的配置文件名称，供重启或开机自启自动沿用。"""
    try:
        (STRATA_ROOT / "active_profile.txt").write_text(CONFIG_PATH.name, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def select_profile(name: str) -> dict[str, Any]:
    """切换当前激活的配置文件。"""
    global CONFIG_PATH
    safe_name = Path(name).name
    target = LAUNCH_DIR / safe_name
    if not target.is_file():
        raise FileNotFoundError(f"配置文件不存在: {safe_name}")
    CONFIG_PATH = target
    _remember_active_profile()
    return read_config_summary()


def save_as_profile(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """将当前配置另存为新的 Profile 文件并切换激活。"""
    global CONFIG_PATH
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip()).strip("-")
    if not stem:
        raise ValueError("配置名称不能为空")
    if not stem.endswith(".json"):
        stem += ".json"
    target = LAUNCH_DIR / stem
    with _STATE_LOCK:
        base_raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        base_raw["log"] = str(target.with_suffix(".engine.log"))
        target.write_text(json.dumps(base_raw, indent=1, ensure_ascii=False), encoding="utf-8")
        CONFIG_PATH = target
        _remember_active_profile()
    return write_config_summary(payload)


def read_config_summary() -> dict[str, Any]:
    global CONFIG_PATH
    if not CONFIG_PATH.is_file():
        CONFIG_PATH = _detect_config_path(STRATA_ROOT)
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    args: list[str] = list(raw.get("args") or [])
    env: dict[str, str] = dict(raw.get("env") or {})
    vis = raw.get("vision")
    if isinstance(vis, dict) and vis.get("mmproj"):
        vision_mode = "gpu" if vis.get("gpu") else "cpu"
    else:
        vision_mode = "off"
    is_sm75 = bool(GPU_PROFILE.get("is_sm75"))
    default_sm75 = "1" if is_sm75 else "0"
    cfg_host = str(raw.get("host", "0.0.0.0")).strip() or "0.0.0.0"
    cfg_port = int(raw.get("port", 8080))
    open_host = "127.0.0.1" if cfg_host in ("", "0.0.0.0", "::") else cfg_host
    return {
        "config_path": str(CONFIG_PATH),
        "config_name": CONFIG_PATH.name,
        "model_name": str(raw.get("model_name", CONFIG_PATH.stem)),
        "strata_root": str(STRATA_ROOT),
        "gpu_profile": GPU_PROFILE,
        "vram_tier": _build_vram_tier_recommendation(GPU_PROFILE),
        "api_key": str(raw.get("api_key", "")).strip(),
        "tuner_port": TUNER_PORT,
        "service_url": f"http://{open_host}:{cfg_port}/",
        "lan_url": f"http://{_get_lan_ip()}:{cfg_port}/",
        "kv": _get_arg(args, "--kv", "k8v4" if is_sm75 else "int8"),
        "max_context": int(_get_arg(args, "--max-context", "32768") or 32768),
        "vram_reserve_mib": int(_get_arg(args, "--vram-reserve-mib", "256") or 256),
        "ram_keep_gib": int(env.get("STRATA_RAM_KEEP_GIB", "4") or 4),
        "ple_io": _get_arg(args, "--ple-io", "direct"),
        "spec": int(_get_arg(args, "--spec", "3") or 3),
        "prefill": _get_arg(args, "--prefill", "4096" if is_sm75 else "auto"),
        "prefill_cpu_share": str(env.get("STRATA_PREFILL_CPU_SHARE", "auto")),
        "pcie_frac": _get_arg(args, "--pcie-frac", "auto"),
        "vision_mode": vision_mode,
        "adapt_async": _get_arg(args, "--adapt-async", "1"),
        "adapt_every": int(_get_arg(args, "--adapt-every", "1") or 1),
        "adapt_swaps": int(_get_arg(args, "--adapt-swaps", "80") or 80),
        "adapt_decay": float(_get_arg(args, "--adapt-decay", "0.97") or 0.97),
        "host": str(raw.get("host", "0.0.0.0")),
        "port": int(raw.get("port", 8080)),
        "effort": str(raw.get("effort", "high")),
        "thinking": str(raw.get("thinking", "on")),
        "sm75_perf": env.get("STRATA_SM75_PERF", default_sm75) == "1",
        "bf16_tc": env.get("STRATA_BF16_TC", default_sm75) == "1",
        "select_simt": env.get("STRATA_SELECT_SIMT", default_sm75) == "1",
        "adapt_overlap": env.get("STRATA_ADAPT_OVERLAP", "1") == "1",
        "pf_fused_sm75": env.get("STRATA_PF_FUSED_SM75", default_sm75) == "1",
        "tc_sm75": env.get("STRATA_TC_SM75", default_sm75) == "1",
        "qsa_k8v4_tc": env.get("STRATA_QSA_K8V4_TC", default_sm75) == "1",
        "raw_args": " ".join(args),
    }


def write_config_summary(payload: dict[str, Any]) -> dict[str, Any]:
    with _STATE_LOCK:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        args: list[str] = list(raw.get("args") or [])
        env: dict[str, str] = dict(raw.get("env") or {})

        kv = str(payload.get("kv", "k8v4"))
        args = _set_arg(args, "--kv", kv)
        args = _set_arg(args, "--max-context", str(int(payload.get("max_context", 32768))))
        args = _set_arg(args, "--vram-reserve-mib", str(int(payload.get("vram_reserve_mib", 256))))
        args = _set_arg(args, "--ple-io", str(payload.get("ple_io", "direct")))
        spec_val = int(payload.get("spec", 3))
        args = _set_arg(args, "--spec", str(spec_val) if spec_val > 0 else None)
        args = _set_arg(args, "--prefill", str(payload.get("prefill", "4096")))
        pcie_frac = str(payload.get("pcie_frac", "auto"))
        args = _set_arg(args, "--pcie-frac", None if pcie_frac == "auto" else pcie_frac)
        args = _set_arg(args, "--adapt-async", str(payload.get("adapt_async", "1")))
        args = _set_arg(args, "--adapt-every", str(int(payload.get("adapt_every", 1))))
        args = _set_arg(args, "--adapt-swaps", str(int(payload.get("adapt_swaps", 80))))
        args = _set_arg(args, "--adapt-decay", str(float(payload.get("adapt_decay", 0.97))))

        vision_mode = str(payload.get("vision_mode", "off"))
        args = [x for x in args if x != "--vision"]
        prev_vision = raw.get("vision") if isinstance(raw.get("vision"), dict) else {}
        if vision_mode in ("cpu", "gpu"):
            v_exe, v_mmproj = _find_vision_assets(args)
            v_model = _get_arg(args, "--native") or _get_arg(args, "--model") or _get_arg(args, "--native-dense-gguf")
            if v_exe and v_mmproj and v_model:
                args.append("--vision")
                vis_obj: dict[str, Any] = {
                    "exe": v_exe,
                    "mmproj": v_mmproj,
                    "model": v_model,
                    "gpu": vision_mode == "gpu",
                    "elastic": vision_mode == "gpu",
                    "max_tokens": 1024 if vision_mode == "gpu" else 300,
                }
                if "threads" in prev_vision:
                    vis_obj["threads"] = prev_vision["threads"]
                raw["vision"] = vis_obj
        else:
            raw.pop("vision", None)

        is_sm75 = bool(GPU_PROFILE.get("is_sm75"))
        env["STRATA_RAM_KEEP_GIB"] = str(int(payload.get("ram_keep_gib", 4)))
        env["STRATA_PREFILL_CPU_SHARE"] = str(payload.get("prefill_cpu_share", "auto"))
        env["STRATA_ADAPT_OVERLAP"] = "1" if payload.get("adapt_overlap", True) else "0"
        for json_key, env_key in (
            ("sm75_perf", "STRATA_SM75_PERF"),
            ("bf16_tc", "STRATA_BF16_TC"),
            ("select_simt", "STRATA_SELECT_SIMT"),
            ("pf_fused_sm75", "STRATA_PF_FUSED_SM75"),
            ("tc_sm75", "STRATA_TC_SM75"),
        ):
            val = payload.get(json_key)
            if is_sm75 or val is True or env_key in env:
                env[env_key] = "1" if val else "0"
        if kv == "k8v4" or payload.get("qsa_k8v4_tc") is True or "STRATA_QSA_K8V4_TC" in env:
            env["STRATA_QSA_K8V4_TC"] = "1" if payload.get("qsa_k8v4_tc", is_sm75) else "0"

        raw["args"] = args
        raw["args_written"] = list(args)
        raw["env"] = env
        raw["host"] = str(payload.get("host", "0.0.0.0"))
        raw["port"] = int(payload.get("port", 8080))
        raw["effort"] = str(payload.get("effort", "high"))
        raw["thinking"] = str(payload.get("thinking", "on"))
        raw["ui_thinking_written"] = raw["thinking"]

        tmp_path = CONFIG_PATH.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(CONFIG_PATH)
        _remember_active_profile()
    return read_config_summary()


def parse_engine_vram_warnings() -> dict[str, Any]:
    """解析最近一次引擎启动后的日志，检测 LOW 显存告警与 WDDM 分页风险。"""
    log_path = _get_log_path()
    if not log_path.exists():
        return {"has_warning": False, "level": "ok", "summary": "暂无引擎日志", "suggested_reserve": None, "details": []}
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_idx = 0
    for i in range(len(lines) - 1, -1, -1):
        if "engine started:" in lines[i]:
            start_idx = i
            break
    recent = lines[start_idx:]

    details: list[str] = []
    suggested_reserve: int | None = None
    has_low = False
    has_wddm = False
    free_at_req: int | None = None
    pcie_spike: str | None = None

    for ln in recent:
        if "LOW: requests may stall" in ln:
            has_low = True
            details.append(ln.strip())
            m = re.search(r"--vram-reserve-mib\s+(\d+)", ln)
            if m:
                suggested_reserve = int(m.group(1))
        elif "Below 1024 MiB Windows can move GPU memory to system RAM" in ln:
            has_wddm = True
            details.append(ln.strip())
            m = re.search(r"(\d+)\s+MiB of the card's memory are free", ln)
            if m:
                free_at_req = int(m.group(1))
        elif "pcie_frac 0.9" in ln:
            pcie_spike = ln.strip()

    if has_low:
        level = "danger"
        msg = f"触发显存 LOW 告警（请求时仅剩 {free_at_req or '?'} MiB），易致 WDDM 换出降速"
        if suggested_reserve:
            msg += f"；引擎建议 --vram-reserve-mib ≥ {suggested_reserve}"
    elif has_wddm:
        level = "warn"
        msg = f"请求时剩余显存 {free_at_req} MiB (< 1024 MiB)，存在 WDDM 分页风险；若掉速建议提高显存预留"
    else:
        level = "ok"
        msg = "当前启动周期引擎日志未检测到 LOW 显存或 WDDM 降速告警"

    if pcie_spike:
        details.append(pcie_spike)

    return {
        "has_warning": has_low or has_wddm,
        "level": level,
        "summary": msg,
        "suggested_reserve": suggested_reserve,
        "free_at_req_mib": free_at_req,
        "details": details[-3:],
    }


def query_hardware_status() -> dict[str, Any]:
    gpu_info: dict[str, Any] = {"ok": False}
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,clocks.current.graphics,clocks.current.memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 8:
                gpu_info = {
                    "ok": True,
                    "name": parts[0],
                    "mem_used_mib": int(float(parts[1])),
                    "mem_total_mib": int(float(parts[2])),
                    "util_pct": int(float(parts[3])),
                    "temp_c": int(float(parts[4])),
                    "power_w": float(parts[5]),
                    "clk_gpu_mhz": int(float(parts[6])),
                    "clk_mem_mhz": int(float(parts[7])),
                }
    except Exception as exc:  # noqa: BLE001
        gpu_info = {"ok": False, "error": str(exc)}

    service_online = False
    model_id = ""
    try:
        raw_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        port = int(raw_cfg.get("port", 8080))
        cfg_host = str(raw_cfg.get("host", "127.0.0.1")).strip()
        probe_host = "127.0.0.1" if cfg_host in ("", "0.0.0.0", "::") else cfg_host
        headers = {}
        if raw_cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {raw_cfg['api_key']}"
        req = urllib.request.Request(f"http://{probe_host}:{port}/v1/models", headers=headers)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            items = data.get("data") or []
            if items:
                service_online = True
                model_id = items[0].get("id", "")
    except Exception:  # noqa: BLE001
        service_online = False

    return {
        "gpu": gpu_info,
        "service_online": service_online,
        "model_id": model_id,
        "vram_alert": parse_engine_vram_warnings(),
    }


def _is_port_free(port: int) -> bool:
    """检查本地指定 TCP 端口是否已处于空闲可绑定状态。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def _kill_all_strata(port: int = 8080) -> None:
    """清理所有托管及占用目标端口的 Strata 进程，并等待端口完全释放。"""
    global _MANAGED_PROC
    with _PROC_LOCK:
        if _MANAGED_PROC is not None and _MANAGED_PROC.poll() is None:
            try:
                _MANAGED_PROC.terminate()
                _MANAGED_PROC.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
        _MANAGED_PROC = None
    ps_kill = (
        f"$p = {int(port)}; "
        "$portPids = @(Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess); "
        "Get-CimInstance Win32_Process | "
        "Where-Object { ($_.CommandLine -notmatch 'tuner_server') -and "
        "(($_.ProcessId -in $portPids) -or ($_.Name -in @('strata.exe','strata-vision.exe')) -or ($_.CommandLine -match 'strata(\\.exe|\\.py)?\\s+serve\\b')) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_kill],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=10,
    )
    for _ in range(25):
        if _is_port_free(port):
            break
        time.sleep(0.2)


def _stream_reader(proc: subprocess.Popen[str]) -> None:
    """后台持续读取托管 Strata 进程的输出并写入环形日志缓冲。"""
    if proc.stdout is None:
        return
    try:
        for line in proc.stdout:
            clean = line.rstrip("\r\n")
            if clean:
                _LOG_RING.append(clean)
    except Exception as exc:  # noqa: BLE001
        _LOG_RING.append(f"[tuner] 日志流读取结束: {exc}")


def stop_strata_service() -> dict[str, Any]:
    """停止当前运行中的 Strata 模型服务。"""
    cfg = read_config_summary()
    _kill_all_strata(int(cfg.get("port", 8080)))
    _LOG_RING.append("[tuner] Strata 服务已停止。")
    return {"ok": True, "message": "Strata 服务已停止，显存与端口已释放。"}


def start_strata_service() -> dict[str, Any]:
    """清理冲突进程并以统一托管模式启动 Strata，实时捕获控制台日志。"""
    global _MANAGED_PROC
    cfg = read_config_summary()
    port = int(cfg.get("port", 8080))
    host = str(cfg.get("host", "0.0.0.0"))
    _kill_all_strata(port)

    env = os.environ.copy()
    env["STRATA_DATA_DIR"] = str(STRATA_ROOT)
    is_drive_root = len(STRATA_ROOT.parent.parts) <= 1
    env["STRATA_HOME"] = str((STRATA_ROOT if is_drive_root else STRATA_ROOT.parent) / "StrataHome")
    local_app = STRATA_ROOT / "LocalAppData"
    if local_app.exists():
        env["LOCALAPPDATA"] = str(local_app)
    env["PATH"] = f"{STRATA_ROOT / 'terminal' / 'current' / 'bin'};{env.get('PATH', '')}"
    env["PYTHONIOENCODING"] = "utf-8"

    _LOG_RING.clear()
    lan_ip = _get_lan_ip()
    raw_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    vis_obj = raw_cfg.get("vision") or {}
    if isinstance(vis_obj, dict) and vis_obj.get("mmproj"):
        vis_txt = f"{'gpu (elastic)' if vis_obj.get('gpu') else 'cpu (0 VRAM)'}, max_tokens={vis_obj.get('max_tokens')}"
    else:
        vis_txt = "off"
    gpu_desc = f"{GPU_PROFILE.get('name', 'Unknown')} ({GPU_PROFILE.get('arch_label', 'Unknown')}, {GPU_PROFILE.get('vram_total_mib', 0)} MiB)"
    kernel_line = (
        f"  20系内核开关 : SM75_PERF={int(cfg['sm75_perf'])}, BF16_TC={int(cfg['bf16_tc'])}, ADAPT_OVERLAP={int(cfg['adapt_overlap'])}, PF_FUSED_SM75={int(cfg['pf_fused_sm75'])}"
        if (GPU_PROFILE.get("is_sm75") or cfg["sm75_perf"])
        else f"  通用内核开关 : ADAPT_OVERLAP={int(cfg['adapt_overlap'])}, BF16_TC={int(cfg['bf16_tc'])}"
    )
    banner_lines = [
        "============================================================",
        f" Strata ({raw_cfg.get('model_name', CONFIG_PATH.stem)} · UI 统一托管启动)",
        "------------------------------------------------------------",
        f"  目标显卡     : {gpu_desc}",
        f"  部署目录     : {STRATA_ROOT}",
        f"  配置文件     : {CONFIG_PATH}",
        f"  KV 精度      : {cfg['kv']}  (QSA_K8V4_TC={1 if cfg['qsa_k8v4_tc'] else 0})",
        f"  上下文上限   : {cfg['max_context']}  | Prefill 分块: {cfg['prefill']}",
        f"  显存预留     : {cfg['vram_reserve_mib']} MiB  | 内存保留: {cfg['ram_keep_gib']} GiB",
        f"  PLE I/O      : {cfg['ple_io']}  | 投机解码 (--spec): {cfg['spec']}",
        f"  异步专家交换 : adapt-async={cfg['adapt_async']}, every={cfg['adapt_every']}, swaps={cfg['adapt_swaps']}, decay={cfg['adapt_decay']}",
        f"  图像与分流   : vision={vis_txt}  | pcie-frac={cfg['pcie_frac']}",
        f"  思考模式     : thinking={cfg['thinking']}, effort={cfg['effort']}",
        kernel_line,
        f"  服务监听     : http://{host}:{port}  (局域网: http://{lan_ip}:{port})",
        "============================================================",
    ]
    _LOG_RING.extend(banner_lines)

    proc = subprocess.Popen(
        [str(PYTHON_EXE), "-u", str(STRATA_PY), "serve", "--profile", str(CONFIG_PATH), "--host", host, "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with _PROC_LOCK:
        _MANAGED_PROC = proc
    threading.Thread(target=_stream_reader, args=(proc,), daemon=True).start()
    return {"ok": True, "message": f"Strata 服务已由控制台统一托管启动（{host}:{port}），模型加载约需 15-25 秒。"}


def restart_strata_service() -> dict[str, Any]:
    """停止现有 Strata 推理进程并按最新配置文件以托管模式重启。"""
    return start_strata_service()


def _read_bench_history(limit: int = 30) -> list[dict[str, Any]]:
    """读取最近 N 条持久化性能测试历史记录。"""
    if not BENCH_HISTORY_FILE.is_file():
        return []
    items: list[dict[str, Any]] = []
    for ln in BENCH_HISTORY_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            items.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            continue
    return items[-limit:]


def _append_bench_history(record: dict[str, Any]) -> None:
    """追加一条结构化性能测试记录到本地 JSONL 文件。"""
    with _STATE_LOCK:
        with BENCH_HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _run_bench_worker() -> None:
    try:
        cfg_snap = read_config_summary()
        tmp_json = STRATA_ROOT / ".bench_last.json"
        if tmp_json.exists():
            tmp_json.unlink(missing_ok=True)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["STRATA_DATA_DIR"] = str(STRATA_ROOT)
        env["STRATA_ACTIVE_CONFIG"] = str(CONFIG_PATH)
        env["STRATA_BENCH_JSON_OUT"] = str(tmp_json)
        res = subprocess.run(
            [str(PYTHON_EXE), str(BENCH_SCRIPT), "ui_test", "--quick"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=180,
        )
        _BENCH_STATE["output"] = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        _BENCH_STATE["ok"] = res.returncode == 0
        if res.returncode == 0 and tmp_json.is_file():
            summary = json.loads(tmp_json.read_text(encoding="utf-8"))
            summary["profile"] = CONFIG_PATH.name
            summary["kv"] = cfg_snap["kv"]
            summary["max_context"] = cfg_snap["max_context"]
            summary["vram_reserve_mib"] = cfg_snap["vram_reserve_mib"]
            summary["vision_mode"] = cfg_snap["vision_mode"]
            _append_bench_history(summary)
            tmp_json.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        _BENCH_STATE["output"] = f"测试失败: {exc}"
        _BENCH_STATE["ok"] = False
    finally:
        _BENCH_STATE["running"] = False


class TunerHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html"):
            body = HTML_PATH.read_bytes()
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass
            return
        if self.path == "/api/state":
            managed_alive = _MANAGED_PROC is not None and _MANAGED_PROC.poll() is None
            self._send_json(
                HTTPStatus.OK,
                {
                    "config": read_config_summary(),
                    "profiles": _list_profiles(),
                    "models": _scan_models(),
                    "active_profile": CONFIG_PATH.name,
                    "status": query_hardware_status(),
                    "bench": dict(_BENCH_STATE),
                    "bench_history": _read_bench_history(30),
                    "autostart_enabled": is_autostart_enabled(),
                    "managed_alive": managed_alive,
                    "console_logs": "\n".join(_LOG_RING),
                },
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})

    def do_POST(self) -> None:  # noqa: N802
        try:
            if self.path == "/api/tuner/port":
                global TUNER_PORT, _RESTARTING_UI
                payload = self._read_json()
                new_port = int(payload.get("tuner_port", 0))
                if not (1024 <= new_port <= 65535):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "端口号必须在 1024–65535 之间"})
                    return
                if new_port == TUNER_PORT:
                    self._send_json(HTTPStatus.OK, {"ok": True, "tuner_port": new_port, "changed": False, "message": f"控制台已在端口 {new_port} 运行"})
                    return
                if not _is_port_free(new_port):
                    self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": f"端口 {new_port} 已被其他程序占用"})
                    return
                _save_tuner_port(new_port)
                TUNER_PORT = new_port
                new_url = f"http://127.0.0.1:{new_port}/"
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "tuner_port": new_port,
                        "changed": True,
                        "new_url": new_url,
                        "message": f"已保存控制台端口 {new_port}，正在切换监听并跳转至 {new_url}",
                    },
                )

                def _switch_port() -> None:
                    global _RESTARTING_UI
                    time.sleep(0.4)
                    _RESTARTING_UI = True
                    cmd = [sys.executable, str(Path(__file__).resolve()), str(new_port)]
                    subprocess.Popen(
                        cmd,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if "pythonw" in Path(sys.executable).name.lower() else 0,
                    )
                    if _HTTP_SERVER is not None:
                        _HTTP_SERVER.shutdown()

                threading.Thread(target=_switch_port, daemon=True).start()
                return
            if self.path == "/api/models/select":
                payload = self._read_json()
                cfg = select_model(str(payload.get("id", "")))
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "config": cfg,
                        "profiles": _list_profiles(),
                        "models": _scan_models(),
                        "active_profile": CONFIG_PATH.name,
                    },
                )
                return
            if self.path == "/api/profiles/select":
                payload = self._read_json()
                cfg = select_profile(str(payload.get("name", "")))
                self._send_json(HTTPStatus.OK, {"ok": True, "config": cfg, "profiles": _list_profiles(), "active_profile": CONFIG_PATH.name})
                return
            if self.path == "/api/profiles/save_as":
                payload = self._read_json()
                cfg = save_as_profile(str(payload.get("name", "")), payload.get("config") or {})
                self._send_json(HTTPStatus.OK, {"ok": True, "config": cfg, "profiles": _list_profiles(), "models": _scan_models(), "active_profile": CONFIG_PATH.name})
                return
            if self.path == "/api/save":
                payload = self._read_json()
                saved = write_config_summary(payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "config": saved})
                return
            if self.path == "/api/stop":
                res = stop_strata_service()
                self._send_json(HTTPStatus.OK, res)
                return
            if self.path == "/api/start":
                payload = self._read_json()
                if payload:
                    write_config_summary(payload)
                res = start_strata_service()
                self._send_json(HTTPStatus.OK, res)
                return
            if self.path == "/api/restart":
                payload = self._read_json()
                if payload:
                    write_config_summary(payload)
                res = restart_strata_service()
                self._send_json(HTTPStatus.OK, res)
                return
            if self.path == "/api/autostart/toggle":
                payload = self._read_json()
                res = set_autostart(bool(payload.get("enabled", False)))
                self._send_json(HTTPStatus.OK, res)
                return
            if self.path == "/api/bench/clear":
                with _STATE_LOCK:
                    if BENCH_HISTORY_FILE.exists():
                        BENCH_HISTORY_FILE.unlink()
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if self.path == "/api/bench":
                if _BENCH_STATE["running"]:
                    self._send_json(HTTPStatus.CONFLICT, {"ok": False, "message": "基准测试已在运行中"})
                    return
                _BENCH_STATE["running"] = True
                _BENCH_STATE["output"] = "正在执行测试（预热 + 短对话 + 1K + 2.6K），约需 15–30 秒..."
                _BENCH_STATE["ok"] = None
                threading.Thread(target=_run_bench_worker, daemon=True).start()
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def main() -> int:
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        print(
            "Strata 统一调优控制台 (对齐 Basalt 性能调优)\n"
            "用法:\n"
            "  strata_tuner_ui.bat [PORT] [--autostart] [--strata-root DIR]\n"
            "  strata_tuner_silent.bat [stop | --help]   无黑框后台静默启动/停止 (8081+8080)\n"
            "  python tuner_server.py [PORT] [--autostart] [--strata-root DIR]\n\n"
            "选项:\n"
            "  PORT              Web 控制台监听端口 (默认: 8081)\n"
            "  --autostart       启动控制台时自动拉起 Strata (8080) 模型服务\n"
            "  --strata-root DIR 手动指定 Strata 部署根目录 (默认自动探测)\n"
            "  -h, --help        显示本帮助信息并退出\n\n"
            "静默后台模式:\n"
            "  strata_tuner_silent.bat        后台无窗口启动 8081 中枢并自动托管 8080 模型\n"
            "  strata_tuner_silent.bat stop   停止后台静默运行的控制台与模型进程"
        )
        return 0
    global TUNER_PORT, _HTTP_SERVER
    port = TUNER_PORT
    autostart = "--autostart" in sys.argv[1:]
    for a in sys.argv[1:]:
        if a.isdigit():
            port = int(a)
            TUNER_PORT = port
            break
    lan_ip = _get_lan_ip()
    server = ThreadingHTTPServer(("0.0.0.0", port), TunerHandler)
    _HTTP_SERVER = server
    print(f"Strata 统一调优控制台已启动: http://127.0.0.1:{port} (局域网: http://{lan_ip}:{port})")
    print(f"自动匹配 Strata 根目录: {STRATA_ROOT}")
    print(f"自动匹配配置文件: {CONFIG_PATH}")
    if autostart:
        start_strata_service()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if not _RESTARTING_UI:
            _kill_all_strata()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
