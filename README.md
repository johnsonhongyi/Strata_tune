# Strata_tune 可移植调优与启动套件

本目录完整保留了适配 **NVIDIA RTX 20 系（Turing `sm_75`）** 及 **混合推理调优 UI（对齐 Basalt）** 的全部自定义改动，无路径硬编码，可直接迁移至任何已部署好的 Strata 项目目录中自动适配运行。

## 目录结构

```text
Strata_tune/
├── install_to_strata.bat        # 双击一键迁移到目标 Strata 项目（并自动合并 20 系优化开关）
├── install_to_strata.ps1        # PowerShell 迁移脚本（支持 -TargetRoot 指定目标路径）
├── start_strata.bat             # 双击启动 Strata（含参数回显与局域网监听）
├── start_strata.ps1             # 自动探测部署目录、launch/*.json 与本机局域网 IP
├── strata_tuner_ui.bat          # 双击启动 Basalt 风格性能调优 Web UI（端口 8081）
├── Strata/
│   ├── tuner_server.py          # 自动探测 Strata 根目录与配置文件，含 WDDM 日志告警解析
│   ├── tuner_ui.html            # 调优界面（预设推荐、参数编辑、写入保存、重启、测速）
│   ├── bench_eval.py            # 通用压测脚本（自动读取端口、模型名与日志路径）
│   └── LocalAppData/Strata/launch/
│       └── compact-32k.template.json   # 调优参数参考模板
└── system/
    └── prolasso_fixed.ini       # Process Lasso 排除 strata*.exe 与全核调度参考配置
```

## 快速迁移使用方法

1. 将整个 `Strata_tune` 文件夹复制到目标机器的任意路径（建议放在与 `Strata\` 同级的目录下）。
2. 双击运行 **`install_to_strata.bat`**（或在 PowerShell 执行 `.\install_to_strata.ps1 -TargetRoot "你的路径" -ApplyOptimalParams`）。
3. 迁移完成后，在目标目录：
   - 双击 **`start_strata.bat`** 启动模型推理服务（自动回显所有核心参数与局域网地址）。
   - 双击 **`strata_tuner_ui.bat`** 打开 **`http://127.0.0.1:8081/`** 进行可视化调参、WDDM 告警检测与一键测速。

## 版本更新记录

### v1.4.0 (2026-12-15)
- **Windows 静默后台驻留与开机自启**：新增 `strata_tuner_silent.bat`（基于 `pythonw.exe` 无黑框静默运行 8081+8080，支持 `strata_tuner_silent.bat stop` 一键停止）。
- **UI 一键开机自启控制**：调优 UI 顶部新增「开机静默自启」开关按钮（免管理员权限在当前用户 Startup 目录创建/清理 `StrataTunerSilent.vbs`），并自动将 `pythonw` 模式日志重定向至 `tuner_service.log`。

### v1.3.0 (2026-12-15)
- **测速历史持久化与趋势对比图**：`bench_eval.py` 与 `tuner_server.py` 自动记录每次测速的参数快照（Profile、KV、上下文、显存预留、Vision）及短/中/长上下文的 `Decode tok/s` 与 `TTFT` 至 `bench_history.jsonl`。
- **纯原生 SVG 对比趋势图**：调优 UI 新增「性能趋势对比 (历史)」标签页，内置三曲线交互式 SVG 折线图、明细对比表及清空历史功能，零第三方依赖。

### v1.2.0 (2026-12-15)
- **多配置（Profile）管理**：支持扫描 `launch/*.json` 展示各配置核心参数摘要，支持在调优 UI 顶部一键切换激活 Profile，以及将当前调优参数「另存为新配置」（自动生成独立日志路径并与测速脚本联动）。

### v1.1.0 (2026-12-15)
- **统一进程托管与远端控制**：`tuner_server.py`（8081）接管 Strata（8080）完整启停与重启生命周期，支持 `--autostart` 与网页端「停止模型 / 保存并启动重启」，彻底解决双终端启动端口冲突。
- **实时控制台与完整配置回显**：通过 `python -u strata.py` 实时捕获推理控制台日志至网页双标签页，并在启动日志顶部打印完整参数卡片。
- **图像识别（Vision）自适应对齐**：UI 支持 `off / cpu / gpu` 切换，自动定位 `strata-vision.exe`，若仅有 `Vision.strata` 则自动转换为 `mmproj.gguf` 并补全 `vision.model` 与 `--vision` 开关。
- **WDDM 告警检测与防打断交互**：自动解析引擎日志 `LOW` / `< 1024 MiB` 告警并提供一键修复按钮；修复轮询打断鼠标选中复制及 `ConnectionAbortedError` 控制台噪音；修复 `.bat` UTF-8 乱码与 `--help` 参数支持。

## 后续规划任务
- [x] 增加多配置文件（Profile）切换与新建/另存为预设管理（已在 `v1.2.0` 完成）。
- [x] 支持将当前调优参数与历史测速结果（TTFT / Prefill / Decode）持久化对比趋势图表（已在 `v1.3.0` 完成）。
- [x] 探索 Windows 计划任务 / 系统托盘驻留模式，实现开机静默托管启动（已在 `v1.4.0` 完成）。

