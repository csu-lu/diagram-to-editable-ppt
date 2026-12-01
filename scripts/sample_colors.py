#!/usr/bin/env python3
"""参考图辅助分析与精确 Hex 颜色采样工具。

子命令:
  grid   在参考图上叠加像素坐标网格及可选 30° 等轴测参考线，便于读取角点与比例。
  sample 使用 Pillow + NumPy 从指定坐标或区域采样中位数 RGB，输出精确 Hex 色值。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


def _parse_point_arg(expr: str) -> tuple[str, int, int]:
    """解析 'name=x,y' 格式的点坐标参数。"""
    if "=" not in expr:
        raise ValueError(f"无效的点参数 '{expr}'，应为 name=x,y")
    name, coords = expr.split("=", 1)
    parts = [p.strip() for p in coords.split(",")]
    if len(parts) != 2:
        raise ValueError(f"无效的点坐标 '{expr}'，应为 name=x,y")
    return name.strip(), int(float(parts[0])), int(float(parts[1]))


def _parse_box_arg(expr: str) -> tuple[str, int, int, int, int]:
    """解析 'name=x,y,w,h' 格式的矩形区域参数。"""
    if "=" not in expr:
        raise ValueError(f"无效的区域参数 '{expr}'，应为 name=x,y,w,h")
    name, coords = expr.split("=", 1)
    parts = [p.strip() for p in coords.split(",")]
    if len(parts) != 4:
        raise ValueError(f"无效的区域坐标 '{expr}'，应为 name=x,y,w,h")
    return (
        name.strip(),
        int(float(parts[0])),
        int(float(parts[1])),
        int(float(parts[2])),
        int(float(parts[3])),
    )


def _rgb_to_hex(rgb: np.ndarray) -> str:
    """将长度为 3 的 RGB 数值转换为标准大写 Hex 字符串。"""
    r, g, b = (int(np.clip(round(float(v)), 0, 255)) for v in rgb[:3])
    return f"#{r:02X}{g:02X}{b:02X}"


def sample_patch_hex(
    arr: np.ndarray, x: int, y: int, radius: int = 3
) -> tuple[str, dict[str, Any]]:
    """采样点 (x, y) 周围方形邻域的中位数 RGB 与标准差。"""
    h, w = arr.shape[:2]
    x0 = max(0, x - radius)
    x1 = min(w, x + radius + 1)
    y0 = max(0, y - radius)
    y1 = min(h, y + radius + 1)
    if x0 >= x1 or y0 >= y1:
        raise ValueError(f"采样坐标越界: ({x}, {y}) 超出图像尺寸 ({w}, {h})")
    patch = arr[y0:y1, x0:x1, :3].reshape(-1, 3)
    med = np.median(patch, axis=0)
    std = float(np.std(patch, axis=0).mean())
    hex_code = _rgb_to_hex(med)
    return hex_code, {
        "center": [x, y],
        "radius": radius,
        "pixels": int(patch.shape[0]),
        "std_mean": round(std, 2),
    }


def sample_box_hex(
    arr: np.ndarray, x: int, y: int, bw: int, bh: int
) -> tuple[str, dict[str, Any]]:
    """采样矩形区域 [x, y, x+bw, y+bh] 内的中位数 RGB。"""
    h, w = arr.shape[:2]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(w, x + bw)
    y1 = min(h, y + bh)
    if x0 >= x1 or y0 >= y1:
        raise ValueError(f"采样矩形越界: [{x}, {y}, {bw}, {bh}] 超出 ({w}, {h})")
    patch = arr[y0:y1, x0:x1, :3].reshape(-1, 3)
    med = np.median(patch, axis=0)
    std = float(np.std(patch, axis=0).mean())
    hex_code = _rgb_to_hex(med)
    return hex_code, {
        "box": [x, y, bw, bh],
        "pixels": int(patch.shape[0]),
        "std_mean": round(std, 2),
    }


def cmd_grid(args: argparse.Namespace) -> int:
    """在图像上绘制像素网格与可选等轴测引导线。"""
    img = Image.open(args.image).convert("RGBA")
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    step = max(20, int(args.step))
    line_color = (220, 38, 38, 120)
    text_bg = (255, 255, 255, 200)
    text_fg = (185, 28, 28, 255)

    for x in range(0, w, step):
        draw.line([(x, 0), (x, h)], fill=line_color, width=1)
        label = str(x)
        draw.rectangle([x + 2, 2, x + 2 + len(label) * 7 + 4, 16], fill=text_bg)
        draw.text((x + 4, 3), label, fill=text_fg)

    for y in range(0, h, step):
        draw.line([(0, y), (w, y)], fill=line_color, width=1)
        if y > 0:
            label = str(y)
            draw.rectangle([2, y + 2, 2 + len(label) * 7 + 4, y + 16], fill=text_bg)
            draw.text((4, y + 3), label, fill=text_fg)

    if args.iso_step > 0:
        rad = math.radians(args.iso_angle)
        tan_a = math.tan(rad)
        iso_color = (37, 99, 235, 95)
        span = w + int(h / max(tan_a, 1e-3))
        for x0 in range(-span, span, int(args.iso_step)):
            dx = h / max(tan_a, 1e-6)
            draw.line([(x0, 0), (x0 + dx, h)], fill=iso_color, width=1)
            draw.line([(x0, 0), (x0 - dx, h)], fill=iso_color, width=1)

    out_img = Image.alpha_composite(img, overlay).convert("RGB")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(out_path)
    print(f"已生成坐标网格叠加图: {out_path} ({w}x{h})")
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    """从参考图批量采样精确 Hex 调色板。"""
    img = Image.open(args.image).convert("RGB")
    arr = np.asarray(img)
    w, h = img.size

    points: dict[str, tuple[int, int]] = {}
    boxes: dict[str, tuple[int, int, int, int]] = {}

    if args.spec:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        for k, v in spec.get("points", {}).items():
            points[k] = (int(v[0]), int(v[1]))
        for k, v in spec.get("boxes", {}).items():
            boxes[k] = (int(v[0]), int(v[1]), int(v[2]), int(v[3]))

    for p_expr in args.points or []:
        name, px, py = _parse_point_arg(p_expr)
        points[name] = (px, py)

    for b_expr in args.boxes or []:
        name, bx, by, bw, bh = _parse_box_arg(b_expr)
        boxes[name] = (bx, by, bw, bh)

    if not points and not boxes:
        raise SystemExit("未提供任何采样点或采样框，请使用 --points / --boxes / --spec。")

    palette: dict[str, str] = {}
    details: dict[str, Any] = {}

    for name, (px, py) in points.items():
        hx, meta = sample_patch_hex(arr, px, py, radius=args.radius)
        palette[name] = hx
        details[name] = meta

    for name, (bx, by, bw, bh) in boxes.items():
        hx, meta = sample_box_hex(arr, bx, by, bw, bh)
        palette[name] = hx
        details[name] = meta

    result = {
        "image_size": [w, h],
        "palette": palette,
        "details": details,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(palette if args.palette_only else result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"调色板已保存至: {out_path}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Diagram-to-Editable-PPT 参考图网格叠加与 Hex 颜色采样工具"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_grid = sub.add_parser("grid", help="叠加像素坐标网格与可选等轴测参考线")
    p_grid.add_argument("--image", required=True, help="输入参考图路径")
    p_grid.add_argument("--out", required=True, help="输出网格图路径")
    p_grid.add_argument("--step", type=int, default=100, help="像素网格步长 (默认 100)")
    p_grid.add_argument("--iso-angle", type=float, default=30.0, help="等轴测倾角 (默认 30.0)")
    p_grid.add_argument(
        "--iso-step",
        type=int,
        default=0,
        help="若大于 0 则叠加该水平步长的等轴测斜线 (默认 0 关闭)",
    )
    p_grid.set_defaults(func=cmd_grid)

    p_sample = sub.add_parser("sample", help="采样精确 Hex 颜色")
    p_sample.add_argument("--image", required=True, help="输入参考图路径")
    p_sample.add_argument(
        "--points",
        nargs="*",
        help="采样点列表，格式: name=x,y (例如 roof=320,180)",
    )
    p_sample.add_argument(
        "--boxes",
        nargs="*",
        help="采样矩形列表，格式: name=x,y,w,h",
    )
    p_sample.add_argument("--spec", help="JSON 采样配置路径，含 points 与 boxes 键")
    p_sample.add_argument("--radius", type=int, default=3, help="点采样半边长像素 (默认 3)")
    p_sample.add_argument("--out", help="输出 JSON 文件路径")
    p_sample.add_argument(
        "--palette-only",
        action="store_true",
        help="写出 JSON 时仅保留 palette 键值字典",
    )
    p_sample.set_defaults(func=cmd_sample)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
