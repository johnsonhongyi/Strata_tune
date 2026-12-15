"""Strata 通用性能评估脚本（自动探测当前部署路径、端口、模型名与引擎日志）。"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


def _build_runtime(cfg_path: Path) -> tuple[str, str, Path, str]:
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    port = int(cfg.get("port", 8080))
    cfg_host = str(cfg.get("host", "127.0.0.1")).strip()
    probe_host = "127.0.0.1" if cfg_host in ("", "0.0.0.0", "::") else cfg_host
    model_id = str(cfg.get("model_name", cfg_path.stem))
    log_path = Path(cfg["log"]) if cfg.get("log") else cfg_path.with_suffix(".engine.log")
    api_key = str(cfg.get("api_key", "")).strip()
    return f"http://{probe_host}:{port}/v1/chat/completions", model_id, log_path, api_key


def _detect_runtime() -> tuple[str, str, Path, str]:
    """从环境变量或相对/系统目录的 launch/*.json 自动读取 API URL、模型 ID、日志路径与 API Key。"""
    active_cfg = os.environ.get("STRATA_ACTIVE_CONFIG", "").strip()
    if active_cfg and Path(active_cfg).is_file():
        return _build_runtime(Path(active_cfg))
    here = Path(__file__).resolve().parent
    roots = [
        Path(os.environ["STRATA_DATA_DIR"]) if os.environ.get("STRATA_DATA_DIR") else None,
        here,
        here.parent / "Strata",
    ]
    last_name = ""
    for r in roots:
        if r and (r / "active_profile.txt").is_file():
            last_name = (r / "active_profile.txt").read_text(encoding="utf-8").strip()
            if last_name:
                break
    launch_dirs: list[Path] = []
    for r in roots:
        if r and r.exists():
            launch_dirs.append(r / "LocalAppData" / "Strata" / "launch")
    if os.environ.get("LOCALAPPDATA"):
        launch_dirs.append(Path(os.environ["LOCALAPPDATA"]) / "Strata" / "launch")
    for ldir in launch_dirs:
        if not ldir.exists():
            continue
        if last_name and (ldir / last_name).is_file():
            return _build_runtime(ldir / last_name)
        jsons = sorted(
            p for p in ldir.glob("*.json")
            if not p.name.endswith(".choices.json") and not p.name.endswith(".tmp")
        )
        if jsons:
            cfg_path = next((p for p in jsons if p.name.startswith("compact-")), jsons[0])
            return _build_runtime(cfg_path)
    return (
        "http://127.0.0.1:8080/v1/chat/completions",
        "qwen4-35b-a3b-compact",
        here / "LocalAppData" / "Strata" / "launch" / "compact-32k.engine.log",
        "",
    )


API_URL, MODEL_ID, LOG_PATH, API_KEY = _detect_runtime()


def run_stream_request(
    prompt: str,
    max_tokens: int = 128,
    enable_thinking: bool = False,
    messages: list[dict] | None = None,
) -> dict:
    """发送单次流式对话请求并返回 TTFT、总耗时与服务端 usage。"""
    payload = {
        "model": MODEL_ID,
        "messages": messages or [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": enable_thinking},
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(
        API_URL,
        data=data,
        headers=headers,
        method="POST",
    )

    t0 = time.perf_counter()
    first_token_time: float | None = None
    chunks = 0
    text_parts: list[str] = []
    usage: dict = {}

    with urllib.request.urlopen(req, timeout=300) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                break
            obj = json.loads(body)
            if obj.get("usage"):
                usage = obj["usage"]
            choices = obj.get("choices") or []
            if choices:
                delta = choices[0].get("delta") or {}
                content = delta.get("content") or delta.get("reasoning_content") or ""
                if content:
                    if first_token_time is None:
                        first_token_time = time.perf_counter()
                    chunks += 1
                    text_parts.append(content)

    t1 = time.perf_counter()
    ttft = (first_token_time - t0) if first_token_time else (t1 - t0)
    gen_time = (t1 - first_token_time) if first_token_time and t1 > first_token_time else (t1 - t0)
    comp_tokens = int(usage.get("completion_tokens") or chunks)
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    decode_tps = (comp_tokens - 1) / gen_time if comp_tokens > 1 and gen_time > 0 else comp_tokens / max(gen_time, 1e-6)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": comp_tokens,
        "ttft_s": round(ttft, 3),
        "total_s": round(t1 - t0, 3),
        "api_decode_tps": round(decode_tps, 2),
        "sample": "".join(text_parts)[:80].replace("\n", " "),
    }


def read_tail_engine_metrics(prev_lines: int) -> list[str]:
    if not LOG_PATH.exists():
        return []
    lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    new_lines = lines[prev_lines:]
    return [ln for ln in new_lines if "prompt " in ln or "expert cache hit rate" in ln]


def main() -> int:
    label = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    quick = "--quick" in sys.argv[2:]
    prev_lines = len(LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()) if LOG_PATH.exists() else 0

    print(f"=== Strata Benchmark: {label} (model={MODEL_ID}) ===")
    warm = run_stream_request("Hi, reply with OK only.", max_tokens=16)
    print(f"[Warmup] prompt={warm['prompt_tokens']} comp={warm['completion_tokens']} ttft={warm['ttft_s']}s")

    short_prompt = "请用中文简要解释什么是 Mixture-of-Experts (MoE) 架构及其在显存受限设备上的优势，列出3点即可。"
    short_res = run_stream_request(short_prompt, max_tokens=128)
    print(f"[Short-Decode] {json.dumps(short_res, ensure_ascii=False)}")

    para = (
        "Mixture-of-Experts (MoE) models route each token to a small subset of expert feed-forward networks, "
        "decoupling total parameter capacity from active FLOPs per token. On consumer GPUs with limited VRAM, "
        "keeping dense attention layers and hot experts resident in GPU memory while streaming cold experts from "
        "host RAM enables running 35B-class models interactively. "
    )
    med_prompt = "Summarize the key points in 2 sentences:\n\n" + (para * 13)
    med_res = run_stream_request(med_prompt, max_tokens=64)
    print(f"[Med-Prefill-1K] {json.dumps(med_res, ensure_ascii=False)}")

    long_prompt = "Read the following technical notes carefully and summarize the key takeaway in 2 sentences:\n\n" + (para * 35)
    long_res = run_stream_request(long_prompt, max_tokens=64)
    print(f"[Long-Prefill-2.6K] {json.dumps(long_res, ensure_ascii=False)}")

    if not quick:
        reuse_msgs = [
            {"role": "user", "content": long_prompt},
            {"role": "assistant", "content": long_res["sample"]},
            {"role": "user", "content": "Based on the same notes above, list 2 hardware bottlenecks in one sentence."},
        ]
        reuse_res = run_stream_request("", max_tokens=64, messages=reuse_msgs)
        print(f"[KV-Reuse-MultiTurn] {json.dumps(reuse_res, ensure_ascii=False)}")

        xlong_prompt = "Read the full context and extract the core architectural constraint:\n\n" + (para * 85)
        xlong_res = run_stream_request(xlong_prompt, max_tokens=64)
        print(f"[XLong-Prefill-6K] {json.dumps(xlong_res, ensure_ascii=False)}")

        think_res = run_stream_request("计算 17 * 24 + 35 的结果并简述步骤。", max_tokens=256, enable_thinking=True)
        print(f"[Thinking-ON] {json.dumps(think_res, ensure_ascii=False)}")

    print("--- Engine Log Metrics ---")
    for ln in read_tail_engine_metrics(prev_lines):
        print(ln)

    print("\n=== 中文性能汇总 ===")
    print(f"· 短对话 (53 tok)   : TTFT {short_res['ttft_s']}s | Decode {short_res['api_decode_tps']} tok/s | 总耗时 {short_res['total_s']}s")
    print(f"· 中上下文 (1K tok) : TTFT {med_res['ttft_s']}s | Decode {med_res['api_decode_tps']} tok/s | 总耗时 {med_res['total_s']}s")
    print(f"· 长文本 (2.6K tok) : TTFT {long_res['ttft_s']}s | Decode {long_res['api_decode_tps']} tok/s | 总耗时 {long_res['total_s']}s")

    json_out = os.environ.get("STRATA_BENCH_JSON_OUT", "").strip()
    if json_out:
        summary = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label,
            "model": MODEL_ID,
            "short_ttft": short_res["ttft_s"],
            "short_decode": short_res["api_decode_tps"],
            "med_ttft": med_res["ttft_s"],
            "med_decode": med_res["api_decode_tps"],
            "long_ttft": long_res["ttft_s"],
            "long_decode": long_res["api_decode_tps"],
        }
        Path(json_out).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
