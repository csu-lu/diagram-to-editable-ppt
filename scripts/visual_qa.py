#!/usr/bin/env python3
"""Visual QA 对比脚本：生成 reference.png vs preview.png 并排图并计算像素差指标。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


def _draw_header(width: int, height: int, label: str) -> Image.Image:
    bar = Image.new("RGB", (width, height), (30, 41, 59))
    draw = ImageDraw.Draw(bar)
    draw.text((16, max(4, (height - 12) // 2)), label, fill=(248, 250, 252))
    return bar


def _draw_grid_overlay(img: Image.Image, step: int) -> Image.Image:
    if step <= 0:
        return img
    out = img.copy()
    draw = ImageDraw.Draw(out)
    w, h = out.size
    for x in range(step, w, step):
        draw.line([(x, 0), (x, h)], fill=(239, 68, 68), width=1)
    for y in range(step, h, step):
        draw.line([(0, y), (w, y)], fill=(239, 68, 68), width=1)
    return out


def compare_images(
    reference_path: Path,
    preview_path: Path,
    out_path: Path,
    include_diff: bool = False,
    grid_step: int = 0,
) -> dict[str, Any]:
    """生成并排视觉对比图并计算基础误差指标。"""
    ref = Image.open(reference_path).convert("RGB")
    prv = Image.open(preview_path).convert("RGB")
    if prv.size != ref.size:
        prv = prv.resize(ref.size, Image.Resampling.LANCZOS)

    w, h = ref.size
    ref_arr = np.asarray(ref, dtype=np.float32)
    prv_arr = np.asarray(prv, dtype=np.float32)
    abs_diff = np.abs(ref_arr - prv_arr)

    mae_rgb = float(abs_diff.mean())
    rmse_rgb = float(np.sqrt(np.mean((ref_arr - prv_arr) ** 2)))
    max_diff = float(abs_diff.max())

    ref_vis = _draw_grid_overlay(ref, grid_step)
    prv_vis = _draw_grid_overlay(prv, grid_step)

    panels: list[tuple[str, Image.Image]] = [
        (f"Reference ({w}x{h})", ref_vis),
        ("PPT Preview (SVGEdit Native)", prv_vis),
    ]
    if include_diff:
        diff_vis_arr = np.clip(abs_diff * 3.0, 0, 255).astype(np.uint8)
        diff_img = Image.fromarray(diff_vis_arr, mode="RGB")
        panels.append((f"Abs Diff x3 (MAE={mae_rgb:.2f})", diff_img))

    gap = 12
    bar_h = 32
    total_w = w * len(panels) + gap * (len(panels) - 1)
    total_h = h + bar_h
    canvas = Image.new("RGB", (total_w, total_h), (203, 213, 225))

    for idx, (title, panel_img) in enumerate(panels):
        x_off = idx * (w + gap)
        canvas.paste(_draw_header(w, bar_h, title), (x_off, 0))
        canvas.paste(panel_img, (x_off, bar_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)

    return {
        "reference": str(reference_path),
        "preview": str(preview_path),
        "comparison": str(out_path),
        "size": [w, h],
        "mae_rgb": round(mae_rgb, 4),
        "rmse_rgb": round(rmse_rgb, 4),
        "mean_abs_diff_pct": round(mae_rgb / 255.0 * 100.0, 4),
        "max_channel_diff": round(max_diff, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="生成 reference.png 与 preview.png 的 Visual QA 并排对比图"
    )
    parser.add_argument("--reference", required=True, help="参考原图路径")
    parser.add_argument("--preview", required=True, help="PPT 导出预览图路径")
    parser.add_argument("--out", required=True, help="输出对比图路径")
    parser.add_argument(
        "--diff",
        action="store_true",
        help="追加第 3 栏 3 倍放大绝对差值图",
    )
    parser.add_argument(
        "--grid-step",
        type=int,
        default=0,
        help="若大于 0 则在左右对比图上叠加红色像素网格",
    )
    parser.add_argument("--metrics-out", help="可选 JSON 指标输出路径")
    args = parser.parse_args()

    metrics = compare_images(
        reference_path=Path(args.reference).resolve(),
        preview_path=Path(args.preview).resolve(),
        out_path=Path(args.out).resolve(),
        include_diff=args.diff,
        grid_step=args.grid_step,
    )
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    if args.metrics_out:
        m_path = Path(args.metrics_out).resolve()
        m_path.parent.mkdir(parents=True, exist_ok=True)
        m_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
