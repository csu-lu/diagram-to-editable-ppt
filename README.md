# Diagram-to-Editable-PPT

Convert AI-generated isometric illustrations, system architecture diagrams, and research schematics into **clean, semantically grouped, natively editable PowerPoint (`.pptx`) slides** on Windows — without turning your figure into thousands of fragmented vector shards.

> **An Agent Skill** designed for AI coding assistants (Antigravity, Claude Code, Codex, etc.) plus standalone Python CLI tools powered by Windows PowerPoint COM (`ExecuteMso("SVGEdit")`).

English | [简体中文](./README_zh.md)

---

## Why This Exists

AI image generators (Gemini, FLUX, Midjourney, etc.) produce great-looking isometric diagrams for academic papers and technical slides, **but they are flat raster bitmaps**: you cannot fix a typo, move a building, change a color palette, or adjust a trajectory ribbon.

On the other hand, feeding the whole raster image into an auto-tracer (`vtracer` / Illustrator Image Trace) produces **thousands of tiny jagged polygons**, destroys smooth translucent gradients, and makes PowerPoint editing a nightmare.

**`diagram-to-editable-ppt` solves this with semantic decomposition:**

1. **Sample & Analyze (`sample_colors.py`)**: Overlay a coordinate measurement grid and sample exact Hex colors via median RGB.
2. **Structured Scene (`scene.json`)**: Describe slabs, buildings (standard 30° isometric or slight-perspective `quad_faces` with bilinear window/panel interpolation), micro-details (`iso_cylinders`, rooftop boxes, optional isolated `traced_crops`), translucent open-edged ribbons (`open_edges: true`), nodes, arrows, and labels.
3. **Layer-by-Layer Vector SVGs (`generate_layers.py`)**: Emit clean, Z-ordered SVG layers (`00b_back_ribbon`, `01_base`, `01b_back_ribbon`, custom interleaved `01c_*` / `02a_*` layers, `03_details`, `04_ribbon`, `05_annotations`) anchored by a full-canvas `fill-opacity="0.004"` positioning frame (`canvas_frame`) so PowerPoint never drifts or crops layer alignment.
4. **Native PowerPoint Shapes (`assemble_ppt.py`)**: Insert each SVG via Windows PowerPoint COM and invoke `ExecuteMso("SVGEdit")` to convert every layer into **native editable PowerPoint groups and shapes** (`unconverted_pictures: []`), while automatically sanitizing local Office author metadata (`docProps/core.xml`). Also supports `--from-pptx` read-only high-DPI re-export after manual PowerPoint edits.
5. **Visual QA Loop (`visual_qa.py`)**: Generate side-by-side comparisons (`reference` vs `PPT preview` vs `3x amplified diff`) with pixel MAE/RMSE metrics.

---

## End-to-End Benchmarks (Included in `examples/`)

Both demos below were generated from AI raster illustrations (`reference.png`) and reconstructed into natively editable `.pptx` slides (`rebuilt.pptx`, `0` residual raster pictures):

### 1. Three-Tier Edge-Cloud Architecture (`examples/demo_edge_cloud`)
- Demonstrates `layer: "behind_base"` occlusion (orange & blue data ribbons passing behind three stacked isometric slabs), `roof_inset`, `wall_panels`, and `open_edges: true` split ribbons.
- **Native PPT Shapes**: `32` top-level editable shapes/groups (`unconverted_pictures: []`).
- **Visual QA (`1376×768`)**: `MAE = 5.50` (`2.16%`), `RMSE = 22.02`.

![Edge-Cloud Visual QA Comparison](examples/demo_edge_cloud/qa_final.png)

### 2. AI Compute Cluster & Dual Optical Interconnect (`examples/demo_ai_cluster`)
- Demonstrates **multi-layer interleaved occlusion** across 4 GPU server rack towers (11 ordered SVG layers), dense bilinear server-blade stripes & LED status panels (`quad_faces` + `windows` + `wall_panels`), a two-tier 3D cylindrical liquid-cooling manifold (`iso_cylinders`), and dual translucent 3D vertical ribbons (`ribbon_dy` + `open_edges: true`) weaving behind and in front of different racks.
- **Native PPT Shapes**: `42` top-level editable shapes/groups (`unconverted_pictures: []`).
- **Visual QA (`1024×571`)**: `MAE = 9.13` (`3.58%`), `RMSE = 26.83`.

![AI Compute Cluster Visual QA Comparison](examples/demo_ai_cluster/qa_final.png)

> All features supported in [generate_layers.py](scripts/generate_layers.py) — including geometric `arrows` and `labels` — are documented in [references/scene_schema.md](references/scene_schema.md).

---

## Prerequisites & Scope Boundaries

Please read carefully before using:

- **OS & PowerPoint Required**: **Windows** with desktop **Microsoft PowerPoint (2019 / 2021 / Microsoft 365)** installed (`ExecuteMso("SVGEdit")` is a PowerPoint COM command). **Not supported** on Linux, macOS, headless servers without Office, or WPS Office.
- **Python**: Python 3.10+ with packages in `requirements.txt` (`Pillow`, `numpy`, `pywin32`). Optional `vtracer` (`pip install vtracer` or CLI) is only needed if your `scene.json` uses `details.traced_crops`.
- **Designed as an Agent Skill**: This repository is **not** a zero-AI one-click raster-to-PPT black box. It provides the structured schema, geometry/SVG compiler, COM assembler, and Visual QA tools so an AI coding agent (or a developer) can reconstruct clean diagrams in 1–3 iterations.
- **Best Suited Diagrams**: Isometric city/campus/system illustrations, layered platform architectures, trajectory/corridor diagrams, and flat-shaded geometric schematics. Not intended for photorealistic images or organic hand-drawn artwork.

---

## Installation

### As an Agent Skill
Clone this repository into your global or workspace skills folder:

```powershell
git clone https://github.com/csu-lu/diagram-to-editable-ppt.git "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt"
pip install -r "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\requirements.txt"
```

### Quick Start (Run Included Benchmark)

```powershell
# 1. Generate layered SVGs from scene.json
python scripts/generate_layers.py --scene examples/demo_edge_cloud/scene.json --out-dir examples/demo_edge_cloud/layers

# 2. Assemble into native editable PowerPoint (.pptx) and export PNG preview
python scripts/assemble_ppt.py --layers-dir examples/demo_edge_cloud/layers --out-pptx examples/demo_edge_cloud/rebuilt.pptx --preview examples/demo_edge_cloud/preview.png --export-width 1376

# 3. Run Visual QA comparison
python scripts/visual_qa.py --reference examples/demo_edge_cloud/reference.png --preview examples/demo_edge_cloud/preview.png --out examples/demo_edge_cloud/qa_final.png --diff

# 4. (Optional) Re-export at high resolution after editing rebuilt.pptx manually in PowerPoint (read-only)
python scripts/assemble_ppt.py --from-pptx examples/demo_edge_cloud/rebuilt.pptx --preview examples/demo_edge_cloud/preview_edited.png --export-width 2048
```

---

## Repository Structure

```text
diagram-to-editable-ppt/
├── SKILL.md                        # Agent skill workflow instructions
├── README.md                       # English documentation
├── README_zh.md                    # Simplified Chinese documentation (简体中文完整说明)
├── LICENSE                         # MIT License
├── requirements.txt                # Python dependencies
├── references/
│   ├── scene_schema.md             # Full scene.json specification
│   └── windows_com_pitfalls.md     # PowerPoint COM & SVGEdit engineering notes
├── scripts/
│   ├── sample_colors.py            # Coordinate grid overlay & median RGB Hex sampler
│   ├── generate_layers.py          # Scene compiler -> layered Z-ordered SVGs
│   ├── assemble_ppt.py             # Windows PowerPoint COM SVGEdit assembler & read-only exporter
│   └── visual_qa.py                # Side-by-side comparison & MAE/RMSE evaluator
└── examples/
    ├── sample_scene.json           # Minimal standard 30° isometric template
    ├── demo_edge_cloud/            # Three-tier edge-cloud benchmark (reference + scene + pptx + QA)
    └── demo_ai_cluster/            # AI compute cluster interleaved occlusion benchmark (reference + scene + pptx + QA)
```

---

## 中文文档

完整简体中文版说明（含核心原理、两套端到端对比图、环境依赖、安装与快速开始命令及完整目录结构）请直接阅读：**[README_zh.md](./README_zh.md)**。

详细规范另见 [references/scene_schema.md](./references/scene_schema.md) 与 [references/windows_com_pitfalls.md](./references/windows_com_pitfalls.md)。
