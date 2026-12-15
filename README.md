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
