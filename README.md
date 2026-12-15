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

### v1.6.7 (2026-12-15)
- **模型元数据真·自适应提取（去硬编码）**：`tuner_server.py` 内置零依赖 GGUF 文件头解析器与 `chat_template.jinja` 能力探测，直接从新老模型自身读取官方名称、架构层数、MoE 专家数（如 `256选10` / `256选8`）、原生最大上下文（`256K` / `1M`）、量化来源、标签与能力（深度思考 / 工具调用 / 图像视觉 / MTP 投机），新模型无需改代码即可自动生成完整简介。

### v1.6.6 (2026-12-15)
- **模型与配置文件层级解耦**：修复多套配置文件导致同一模型在「当前模型」下拉框重复显示的 Bug；现按物理模型去重展示（显示关联配置套数），且「配置文件 (Profile)」下拉框自动按当前选中模型过滤，仅展示适配该模型的配置。

### v1.6.5 (2026-12-15)
- **取消自动弹窗并支持 UI 端口自定义（避让 Basalt）**：`strata_tuner_ui.bat` 启动后仅在控制台打印本地与局域网访问链接，不再自动弹出浏览器标签页；调优 UI「速度与网络服务」栏新增「控制台端口 (UI)」配置与「应用并切换端口」按钮，支持将端口持久化保存至 `tuner_settings.json` 并热切换监听（不中断运行中的 8080 模型）。

### v1.6.4 (2026-12-15)
- **另存为配置智能命名**：点击「另存为新配置」时，不再使用固定占位符 `compact-16k-fast`，而是根据当前模型前缀、上下文长度、KV 精度、显存预留与视觉模式自动生成唯一文件名（如 `iq1_m-128k-k8v4-r512m-cpu`），重名时自动递增 `-v2`/`-v3`。

### v1.6.3 (2026-12-15)
- **模型体积统计与悬浮简介卡**：`tuner_server.py` 自动统计每个模型的去重磁盘占用（GiB）、量化等级、支持模态（文本 / 图像 Vision）及擅长领域简介；调优 UI 在「当前模型」栏实时显示统计摘要，并提供带自动换行样式的「ⓘ 简介 / 擅长领域」悬浮提示卡片。

### v1.6.2 (2026-12-15)
- **多模型扫描与一键切换**：`tuner_server.py` 自动扫描 `launch/*.json` 与 `models/packs/*` 下已准备好的模型包；调优 UI 顶部新增「当前模型 (Model)」下拉框，切换至尚未生成配置的模型包时自动按当前显卡显存分档生成启动配置并匹配 GGUF / PLE / MMProj / 专家热力图路径。

### v1.6.1 (2026-12-15)
- **Web 服务快捷入口与 API Key 一键复制**：调优 UI 顶部状态栏新增「↗ 打开 Strata 页面 (8080)」快捷跳转按钮（自动适配当前配置端口与监听地址）与局域网地址提示，并支持直接查看（默认脱敏可切换显示）与一键复制当前激活配置中的 `api_key`。

### v1.6.0 (2026-12-15)
- **显卡显存分档推荐与一键最优预设**：结合 Strata 引擎官方显存容量模型（`qwen4_fit` 专家槽位与 KV 字节开销）及 WDDM 显存安全余量最佳实践，在 `tuner_server.py` 与 `tuner_ui.html` 中内置 **8GB / 12GB / 16GB / 24GB+** 四档自动识别引擎。
- **动态场景预设与一键最优按钮**：根据本机实测显存与算力架构（`sm_75` vs `sm_80+`）自动生成「★ 本卡一键最优」「日常稳态 / 外接屏」「长上下文优先」三套方案，并在 UI 顶部新增「★ 一键最优预设」快捷按钮与分档徽章。

### v1.5.0 (2026-12-15)
- **环境路径全自适应（去硬编码）**：移除 `tuner_server.py` 硬编码路径，支持 Strata 直接部署在盘符下级目录（如 `D:\Strata`）时将脚本统一安装于目标目录内、避免污染盘符根目录；`start_strata.ps1`、`tuner_server.py` 与 `bench_eval.py` 全面兼容 `%LOCALAPPDATA%\Strata\launch`、`active_profile.txt` 记忆恢复与 `STRATA_HOME` 路径隔离。
- **GPU 算力架构自适应**：安装脚本、`start_strata.ps1`、`tuner_server.py` 与前端 UI 均通过 `nvidia-smi` 自动探测显卡型号、`compute_cap` 与显存容量；仅在 Turing（`sm_75`）架构默认启用 `STRATA_SM75_*` 优化开关，在 Ampere / Ada Lovelace（如 RTX 4060 `sm_89`）/ Blackwell 等新架构自动切换通用最优预设且不污染配置。
- **API Key 鉴权与动态地址适配**：`tuner_server.py` 健康检查与 `bench_eval.py` 压测请求自动读取配置文件中的 `host` 与 `api_key`（`Bearer` 鉴权）。
- **上下文上限扩展至 1M + 自定义**：调优 UI 将原 128K 硬编码上限扩展为 `8K / 16K / 32K / 64K / 128K / 256K / 512K / 1M` 下拉选项，并在末尾保留「自定义」选项（选中后展开数字输入框）。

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
- [x] 全面去除路径与显卡架构硬编码，支持多代 NVIDIA GPU 自适应与 1M 上下文配置（已在 `v1.5.0` 完成）。
- [x] 根据不同显卡显存容量（8GB / 12GB / 16GB / 24GB+）自动生成分档推荐参数与一键最优预设（已在 `v1.6.0` 完成）。
- [ ] 探索模型目录自动扫描与多卡 / 混合分流参数向导。

