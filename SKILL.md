---
name: diagram-to-editable-ppt
description: >-
  Use this skill on Windows when converting an AI-generated isometric diagram, system architecture illustration,
  or scientific schematic into a fully editable native PowerPoint (.pptx) slide. Never vectorize the
  whole raster image at once; decompose into semantic layers (base, buildings, details, translucent
  ribbons/nodes), generate clean SVG primitives from a structured scene.json, convert each SVG layer
  to native PPT shapes via Windows PowerPoint COM ExecuteMso("SVGEdit"), run visual QA comparison
  loops, or re-export a manually edited .pptx to high-resolution PNG.
---

# Diagram-to-Editable-PPT (Windows)

## Core Principle

**NEVER** vectorize an entire raster image in one pass, and **NEVER** run raster-to-vector tracing on translucent gradients or trajectory ribbons. Always decompose the reference image into semantic layers and reconstruct each layer with clean vector primitives:
1. `01_base.svg` — background, slab polygons, roads, and isometric grid lines.
2. `02_buildings.svg` — back-to-front Z-ordered buildings (`1 <polygon>` per wall/roof/window).
3. `03_details.svg` — rooftop HVAC boxes/skewed shapes via code (or isolated `vtracer` on cropped irregular icons only).
4. `04_ribbon.svg` — smooth cubic Bezier `<path>` ribbons with explicit `fill-opacity` and separate `<circle>` nodes.

## Prerequisites

- **OS & Office**: Windows with Microsoft PowerPoint (2019 / 2021 / Microsoft 365) supporting `SVGEdit`.
- **Python**: `Pillow`, `numpy`, `pywin32` (`win32com.client`, `pythoncom`).
- **Optional (`traced_crops` only)**: `vtracer` CLI or `pip install vtracer`.

## Workflow

All helper scripts live in `./scripts/` relative to this skill directory (`~/.agents/skills/diagram-to-editable-ppt/scripts/`).

### Step 1: Analyze & Extract (`scene.json`)

1. Overlay a coordinate grid (and optional 30° isometric guide lines) on the reference image using [sample_colors.py](./scripts/sample_colors.py) to measure origin, scale, Z-order (back-to-front), and anchor coordinates:
   ```powershell
   python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\sample_colors.py" grid `
     --image reference.png --out measure_grid.png --step 50 --iso-step 0
   ```
2. Sample exact Hex colors using median RGB over patches/boxes:
   ```powershell
   python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\sample_colors.py" sample `
     --image reference.png --points bg=20,20 roof=460,175 wall_l=410,240 wall_r=500,250 `
     --out palette.json --palette-only
   ```
3. Author `scene.json` following [scene_schema.md](./references/scene_schema.md) (see [sample_scene.json](./examples/sample_scene.json), [demo_edge_cloud/scene.json](./examples/demo_edge_cloud/scene.json), and [demo_ai_cluster/scene.json](./examples/demo_ai_cluster/scene.json)).
   - For AI-generated images with slight perspective distortion, measure per-building corners and use `quad_faces` — `generate_layers.py` automatically performs bilinear interpolation for windows and wall panels (`roof_inset`, `wall_panels`).
   - For ribbons or nodes occluded by platforms or racks, use `layer: "behind_base"`, `layer: "behind_buildings"`, or custom ordered layer names (e.g., `"01c_right_rack"`, `"02b_mid_ribbon"`) across buildings, details, ribbons, and nodes; enable `"open_edges": true` to avoid end-cap strokes on translucent bands, and use `ribbon_dy` for vertical 3D ribbon thickness in `points_2d`.
   - For helipads or circular bases, use `details.iso_cylinders`; for vector arrows/text, use `arrows` and `labels`.

### Step 2: Layer-by-Layer Vector Generation

Generate the four aligned SVG layers and `manifest.json` using [generate_layers.py](./scripts/generate_layers.py) (each SVG shares identical `width`, `height`, `viewBox`, and a `fill-opacity="0.004"` `canvas_frame` anchor to prevent PowerPoint bounding-box drift):

```powershell
python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\generate_layers.py" `
  --scene scene.json --out-dir layers/
```

Verify that `layers/` contains `01_base.svg`, `02_buildings.svg`, `03_details.svg`, `04_ribbon.svg`, and `manifest.json`.

### Step 3: Assemble in PowerPoint (Windows COM)

Using [assemble_ppt.py](./scripts/assemble_ppt.py), insert each SVG at `(0, 0)` with identical slide dimensions, invoke `app.CommandBars.ExecuteMso("SVGEdit")` to convert each layer into native editable PPT shapes, save `rebuilt.pptx`, and export `preview.png`:

```powershell
python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\assemble_ppt.py" `
  --layers-dir layers/ --out-pptx rebuilt.pptx --preview preview.png --export-width 1920
```

- **Success check**: Confirm `unconverted_pictures` is `[]` and `residual_pictures` is `0` in the JSON output.
- **Re-export after manual PowerPoint edits** (read-only; never overwrites the `.pptx`):
  ```powershell
  python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\assemble_ppt.py" `
    --from-pptx rebuilt.pptx --preview preview.png --export-width 2048
  ```
- Review [windows_com_pitfalls.md](./references/windows_com_pitfalls.md) before troubleshooting COM or alignment issues.

### Step 4: Visual QA Loop (Max 3 Iterations)

Generate a side-by-side comparison with a 3x amplified absolute-difference panel using [visual_qa.py](./scripts/visual_qa.py):

```powershell
python "$env:USERPROFILE\.agents\skills\diagram-to-editable-ppt\scripts\visual_qa.py" `
  --reference reference.png --preview preview.png --out comparison.png --diff
```

1. Inspect `comparison.png` visually: check alignment, proportions, Z-order occlusion, ribbon smoothness, and color fidelity.
2. Adjust parameters in `scene.json` and re-run Steps 2–3.
3. Repeat for at most 3 iterations until `preview.png` matches `reference.png`.

## References & Examples

- Schema definition: [scene_schema.md](./references/scene_schema.md)
- PowerPoint COM & `SVGEdit` guide: [windows_com_pitfalls.md](./references/windows_com_pitfalls.md)
- Complete example scene: [sample_scene.json](./examples/sample_scene.json)
