# Diagram-to-Editable-PPT

在 Windows 平台上，将 AI 生成的等轴测（Isometric）建筑场景图、分层系统架构图及科研论文示意图，精准还原为**语义分组清晰、元素不细碎、可在 PowerPoint 中直接拖拽改色的原生可编辑 `.pptx` 幻灯片**。

> **定位**：面向 AI 编程助手（Antigravity、Claude Code、Codex 等）的 **Agent Skill** 暨独立 Python 命令行工具链，底层通过 Windows PowerPoint COM（`ExecuteMso("SVGEdit")`）将分层矢量图转为原生形状。

[English](./README.md) | 简体中文

---

## 为什么需要这个项目？

用 AI 生图模型（Gemini、FLUX、Midjourney 等）为论文或技术汇报绘制等轴测示意图非常漂亮，**但输出是扁平位图**：一旦有错字、想挪动某个模块位置、微调配色或改变轨迹走线，基本只能抽卡重画。

反之，如果直接把整张位图丢进传统矢量化工具（如 `vtracer` 或 Illustrator 图像描摹）：
- 建筑和设备会被打碎成**上千个锯齿状零散色块**，根本没法在 PPT 里整块拖动编辑；
- 半透明数据流带和渐变区域会糊成一团或断层。

**`diagram-to-editable-ppt` 用「语义分层 + 结构化重建 + 原生 COM 转换」解决这一痛点：**

1. **像素测量与中位数采样（`sample_colors.py`）**：在参考图上叠加坐标网格，使用中位数 RGB 精确提取屋顶、左右侧壁、细节和丝带的 Hex 色值。
2. **结构化场景定义（`scene.json`）**：以统一 JSON 声明底板、建筑/机柜（支持标准 30° 等轴测，也支持带轻微透视的 `quad_faces` 四边形墙面及双线性窗户/条纹/门面板插值）、微细节（3D 立体圆盘 `iso_cylinders`、设备盒体、可选局部隔离 `vtracer`）、半透明开放式丝带（`open_edges: true` / `ribbon_dy`）、独立圆形节点、几何箭头与文本标注。
3. **按前后遮挡逐层输出干净 SVG（`generate_layers.py`）**：按从后到前 Z-order 生成各层 SVG（支持 `behind_base`、`behind_buildings` 以及任意自定义交错图层如 `01c_right_rack`、`02b_mid_ribbon`），并在每层底部自动注入 `fill-opacity="0.004"` 全画幅定位锚框（`canvas_frame`），彻底杜绝 PowerPoint `SVGEdit` 转换后跨图层缩放漂移。
4. **PowerPoint COM 原生转换与自动脱敏（`assemble_ppt.py`）**：依次插入每层 SVG 并调用 `ExecuteMso("SVGEdit")` 转为**原生可编辑 PPT 形状组**（校验 `unconverted_pictures: []`），保存后自动清理 `docProps/core.xml` 中的本机 Office 账户作者名；同时支持 `--from-pptx` **只读模式**，供你在 PPT 里手动精修后直接导出高清 PNG。
5. **Visual QA 像素差闭环（`visual_qa.py`）**：自动生成「参考原图 vs PPT 导出图 vs 3 倍放大差值图」三栏对比图及 `MAE` / `RMSE` 定量指标，一般 1–3 轮即可收敛到极高精度。

---

## 端到端实战基准案例（已收录于 `examples/`）

以下两个基准案例均由纯 AI 位图（`reference.png`）出发，完整重建为原生可编辑 `.pptx`（`0` 残留位图）：

### 1. 三层边缘-云系统架构（`examples/demo_edge_cloud`）
- **展示能力**：`layer: "behind_base"` 平台背面遮挡（橙/蓝双色弧形数据流带绕过三层等轴测平台背面）、`roof_inset` 顶面内框、`wall_panels` 设备面板与 `open_edges: true` 无封口双边丝带。
- **原生 PPT 形状**：共 `32` 个顶层可编辑形状/组（`unconverted_pictures: []`）。
- **Visual QA（`1376×768`）**：`MAE = 5.50`（`2.16%`），`RMSE = 22.02`。

![Edge-Cloud Visual QA Comparison](examples/demo_edge_cloud/qa_final.png)

### 2. AI 智算集群与双路光互连数据中心（`examples/demo_ai_cluster`）
- **展示能力**：跨 4 座 GPU 机柜塔的**多层次交错遮挡**（自动输出 11 个有序 SVG 图层）、`quad_faces` 密集刀片条纹与状态指示面板双线性插值、左侧两级 3D 立体液冷圆盘（`iso_cylinders`）、以及两根在机柜群间前穿后绕的 3D 垂直半透明数据总线（`ribbon_dy` + `open_edges: true`）。
- **原生 PPT 形状**：共 `42` 个顶层可编辑形状/组（`unconverted_pictures: []`）。
- **Visual QA（`1024×571`）**：`MAE = 9.13`（`3.58%`），`RMSE = 26.83`。

![AI Compute Cluster Visual QA Comparison](examples/demo_ai_cluster/qa_final.png)

> 更多内置能力（含纯几何矢量箭头 `arrows` 与文本标签 `labels`）详见字段规范：[references/scene_schema.md](./references/scene_schema.md)。

---

## 前置依赖与适用边界（使用前必读）

- **操作系统与 Office 要求**：必须运行在 **Windows** 且本地已安装桌面版 **Microsoft PowerPoint（2019 / 2021 / Microsoft 365）**（依赖 PowerPoint 专有 COM 命令 `ExecuteMso("SVGEdit")`）。**不支持** Linux、macOS、无头服务器及 WPS Office。
- **Python 环境**：Python 3.10+，安装 `requirements.txt` 中的 `Pillow`、`numpy`、`pywin32`。仅当你需要在 `details.traced_crops` 中追踪极少数不规则复杂小图标时，才需额外安装 `vtracer`（`pip install vtracer` 或 CLI）。
- **项目定位**：本仓库是一个 **Agent Skill（供 AI 编程助手看图测量、编写 `scene.json` 并驱动脚本迭代校准）**，**不是**脱离 AI 的“一键全自动位图转 PPT 黑盒识别软件”。
- **适用图类**：等轴测建筑/园区/数据中心场景图、多层系统架构图、轨迹/数据流走廊图、扁平几何科研示意图；不适合写实摄影照片或水彩/手绘风生物细胞插图。

---

## 安装与快速开始

### 作为 Agent Skill 安装
将本仓库克隆到你的全局或工作区 Skills 目录并安装依赖：

```powershell
git clone https://github.com/csu-lu/diagram-to-editable-ppt.git "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt"
pip install -r "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\requirements.txt"
```

### 命令行快速复现内置基准案例

```powershell
# 1. 从 scene.json 分层编译输出 Z-order SVG
python scripts/generate_layers.py --scene examples/demo_ai_cluster/scene.json --out-dir examples/demo_ai_cluster/layers

# 2. 通过 PowerPoint COM 组装为原生可编辑 PPT 并导出预览图
python scripts/assemble_ppt.py --layers-dir examples/demo_ai_cluster/layers --out-pptx examples/demo_ai_cluster/rebuilt.pptx --preview examples/demo_ai_cluster/preview.png --export-width 1024

# 3. 生成 Visual QA 三栏对比图与像素误差指标
python scripts/visual_qa.py --reference examples/demo_ai_cluster/reference.png --preview examples/demo_ai_cluster/preview.png --out examples/demo_ai_cluster/qa_final.png --diff

# 4. （可选）在 PowerPoint 中手动拖改微调 rebuilt.pptx 后，以只读模式导出 2K 高清图
python scripts/assemble_ppt.py --from-pptx examples/demo_ai_cluster/rebuilt.pptx --preview examples/demo_ai_cluster/preview_edited.png --export-width 2048
```

---

## 仓库目录结构

```text
diagram-to-editable-ppt/
├── SKILL.md                        # Agent Skill 工作流指令
├── README.md                       # 英文项目说明
├── README_zh.md                    # 简体中文完整项目说明
├── LICENSE                         # MIT 开源协议
├── requirements.txt                # Python 依赖清单
├── references/
│   ├── scene_schema.md             # scene.json 完整结构与字段规范
│   └── windows_com_pitfalls.md     # Windows PowerPoint COM 与 SVGEdit 实战排坑指南
├── scripts/
│   ├── sample_colors.py            # 坐标网格叠加与中位数 RGB Hex 采色器
│   ├── generate_layers.py          # scene.json 编译器 -> 分层 Z-order SVG
│   ├── assemble_ppt.py             # PowerPoint COM SVGEdit 组装、元数据脱敏与只读导出
│   └── visual_qa.py                # 并排视觉对比与 MAE/RMSE 指标评估
└── examples/
    ├── sample_scene.json           # 标准 30° 等轴测最小通用模板
    ├── demo_edge_cloud/            # 三层边缘-云架构基准案例（含原图、配置、PPT 与 QA）
    └── demo_ai_cluster/            # AI 智算集群交错遮挡基准案例（含原图、配置、PPT 与 QA）
```
