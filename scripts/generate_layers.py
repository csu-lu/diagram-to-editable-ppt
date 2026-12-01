#!/usr/bin/env python3
"""从 scene.json 分层生成等轴测矢量 SVG 图层。

默认生成四层（按从后到前 Z-order 排序）：
  01_base.svg          底板、道路、辅助等轴测网格
  02_buildings.svg     等轴测建筑（严格 1 polygon/墙面，1 polygon/窗；支持透视四边形双线性插值）
  03_details.svg       微细节方块、立体椭圆盘、多边形及可选局部隔离 vtracer 追踪结果
  04_ribbon.svg        半透明三次贝塞尔丝带/轨迹（支持开放双边拆分）与独立 <circle> 节点

按需自动追加遮挡与标注图层（非空时自动写入 manifest.json）：
  00_back_ribbon.svg   位于底板之后的丝带/节点（layer: "behind_base"）
  01b_back_ribbon.svg  位于底板之上、建筑之后的丝带/节点（layer: "behind_buildings"）
  05_annotations.svg   纯几何矢量箭头与文本标注（arrows / labels）
  manifest.json        供 assemble_ppt.py 使用的有序图层清单与画布尺寸
"""

from __future__ import annotations

import argparse
import html
import json
import math
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PIL import Image


def resolve_color(val: str | None, palette: dict[str, str], default: str = "none") -> str:
    """解析 Hex 颜色或 '@palette_key' 引用。"""
    if val is None:
        return default
    s = str(val).strip()
    if not s:
        return default
    if s.startswith("@"):
        key = s[1:]
        if key not in palette:
            raise KeyError(f"调色板中未找到颜色键: '{key}'")
        return palette[key]
    return s


def iso_project(u: float, v: float, z: float, proj: dict[str, Any]) -> tuple[float, float]:
    """将 3D 等轴测逻辑坐标 (u, v, z) 投影为 2D 画布像素坐标 (sx, sy)。"""
    angle_deg = float(proj.get("angle_deg", 30.0))
    ox, oy = proj.get("origin", [640.0, 200.0])
    scale = float(proj.get("scale", 40.0))
    rad = math.radians(angle_deg)
    sx = float(ox) + (u - v) * math.cos(rad) * scale
    sy = float(oy) + (u + v) * math.sin(rad) * scale - z * scale
    return sx, sy


def _fmt_pts(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)


def _svg_attrs(**kwargs: Any) -> str:
    parts: list[str] = []
    for k, v in kwargs.items():
        if v is None:
            continue
        attr_name = k.replace("_", "-")
        if isinstance(v, float):
            val_str = f"{v:.4g}"
        else:
            val_str = html.escape(str(v), quote=True)
        parts.append(f'{attr_name}="{val_str}"')
    return " ".join(parts)


def _bilinear_quad_pt(
    quad: list[tuple[float, float]], s: float, t: float
) -> tuple[float, float]:
    """在 [TL, TR, BR, BL] 顺序的 2D 四边形内按比例 (s, t) ∈ [0,1]^2 双线性插值。

    s=0→1 从左边缘到右边缘，t=0→1 从顶边缘到底边缘。
    """
    tl, tr, br, bl = quad
    top_x = tl[0] + (tr[0] - tl[0]) * s
    top_y = tl[1] + (tr[1] - tl[1]) * s
    bot_x = bl[0] + (br[0] - bl[0]) * s
    bot_y = bl[1] + (br[1] - bl[1]) * s
    return (top_x + (bot_x - top_x) * t, top_y + (bot_y - top_y) * t)


def _quad_subrect(
    quad: list[tuple[float, float]], s0: float, s1: float, t0: float, t1: float
) -> list[tuple[float, float]]:
    """截取四边形内局部比例矩形 [s0, s1] × [t0, t1] 的四个顶点。"""
    return [
        _bilinear_quad_pt(quad, s0, t0),
        _bilinear_quad_pt(quad, s1, t0),
        _bilinear_quad_pt(quad, s1, t1),
        _bilinear_quad_pt(quad, s0, t1),
    ]


def _inset_quad(quad: list[tuple[float, float]], ratio: float) -> list[tuple[float, float]]:
    """向四边形中心按比例内缩生成女儿墙内框或面板内框。"""
    cx = sum(p[0] for p in quad) / 4.0
    cy = sum(p[1] for p in quad) / 4.0
    k = 1.0 - max(0.0, min(0.95, ratio))
    return [(cx + (p[0] - cx) * k, cy + (p[1] - cy) * k) for p in quad]


def make_iso_box_faces(
    u: float, v: float, z: float, du: float, dv: float, dz: float, proj: dict[str, Any]
) -> dict[str, list[tuple[float, float]]]:
    """计算等轴测盒体三个可见面（顶面、左前壁、右前壁）的 2D 四边形顶点。

    left_wall 与 right_wall 均返回 [TL, TR, BR, BL] 顺序以便统一做双线性子矩形插值。
    """
    p = lambda uu, vv, zz: iso_project(uu, vv, zz, proj)

    roof = [
        p(u, v, z + dz),
        p(u + du, v, z + dz),
        p(u + du, v + dv, z + dz),
        p(u, v + dv, z + dz),
    ]
    left_wall = [
        p(u, v + dv, z + dz),
        p(u + du, v + dv, z + dz),
        p(u + du, v + dv, z),
        p(u, v + dv, z),
    ]
    right_wall = [
        p(u + du, v + dv, z + dz),
        p(u + du, v, z + dz),
        p(u + du, v, z),
        p(u + du, v + dv, z),
    ]
    return {"roof": roof, "left_wall": left_wall, "right_wall": right_wall}


def _render_wall_windows_on_quad(
    quad: list[tuple[float, float]],
    win_cfg: dict[str, Any],
    bldg_id: str,
    side: str,
    palette: dict[str, str],
) -> list[str]:
    """在任意四边形墙面 [TL, TR, BR, BL] 内双线性插值生成规则窗户/装饰条纹。"""
    rows = int(win_cfg.get("rows", 1))
    cols = int(win_cfg.get("cols", 1))
    if rows <= 0 or cols <= 0:
        return []

    margin_h = float(win_cfg.get("margin_h", 0.15))
    margin_left = float(win_cfg.get("margin_left", margin_h))
    margin_right = float(win_cfg.get("margin_right", margin_h))
    margin_z = float(win_cfg.get("margin_z", 0.15))
    margin_top = float(win_cfg.get("margin_top", margin_z))
    margin_bot = float(win_cfg.get("margin_bottom", margin_z))
    gap_h = float(win_cfg.get("gap_h", 0.12))
    gap_z = float(win_cfg.get("gap_z", 0.12))

    avail_h = 1.0 - margin_left - margin_right - max(0, cols - 1) * gap_h
    avail_z = 1.0 - margin_top - margin_bot - max(0, rows - 1) * gap_z
    if avail_h <= 0 or avail_z <= 0:
        raise ValueError(f"建筑 '{bldg_id}' 的 {side} 窗户边距与间隙之和超过 1.0")

    win_h_frac = avail_h / cols
    win_z_frac = avail_z / rows

    fill = resolve_color(win_cfg.get("color", "@window"), palette, "#4A678C")
    fill_opacity = float(win_cfg.get("fill_opacity", 1.0))
    stroke = resolve_color(win_cfg.get("stroke"), palette, "none")
    stroke_width = float(win_cfg.get("stroke_width", 0.0))

    elems: list[str] = []
    for r in range(rows):
        t0 = margin_top + r * (win_z_frac + gap_z)
        t1 = t0 + win_z_frac
        for c in range(cols):
            s0 = margin_left + c * (win_h_frac + gap_h)
            s1 = s0 + win_h_frac
            pts = _quad_subrect(quad, s0, s1, t0, t1)
            attrs = _svg_attrs(
                points=_fmt_pts(pts),
                fill=fill,
                fill_opacity=fill_opacity if fill_opacity < 1.0 else None,
                stroke=stroke if stroke != "none" else None,
                stroke_width=stroke_width if stroke != "none" and stroke_width > 0 else None,
                stroke_linejoin="round" if stroke != "none" and stroke_width > 0 else None,
            )
            elems.append(f"    <polygon {attrs} />")
    return elems


def _render_wall_panels_on_quad(
    quad: list[tuple[float, float]],
    panels: list[dict[str, Any]],
    palette: dict[str, str],
) -> list[str]:
    """在四边形墙面内按归一化比例 [s0, s1, t0, t1] 绘制门、饰条或局部面板。"""
    elems: list[str] = []
    for p in panels:
        s0, s1, t0, t1 = (float(x) for x in p["rect"])
        pts = _quad_subrect(quad, s0, s1, t0, t1)
        fill = resolve_color(p.get("fill"), palette, "#4A678C")
        f_op = float(p.get("fill_opacity", 1.0))
        stroke = resolve_color(p.get("stroke"), palette, "none")
        sw = float(p.get("stroke_width", 0.0))
        attrs = _svg_attrs(
            points=_fmt_pts(pts),
            fill=fill,
            fill_opacity=f_op if f_op < 1.0 else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_linejoin="round" if stroke != "none" and sw > 0 else None,
        )
        elems.append(f"    <polygon {attrs} />")
        if p.get("split_mid"):
            mid_top = _bilinear_quad_pt(quad, (s0 + s1) * 0.5, t0)
            mid_bot = _bilinear_quad_pt(quad, (s0 + s1) * 0.5, t1)
            l_stroke = stroke if stroke != "none" else "#1F2937"
            l_sw = sw if sw > 0 else 1.0
            elems.append(
                f'    <line x1="{mid_top[0]:.2f}" y1="{mid_top[1]:.2f}" '
                f'x2="{mid_bot[0]:.2f}" y2="{mid_bot[1]:.2f}" '
                f'stroke="{html.escape(l_stroke, quote=True)}" stroke-width="{l_sw:.4g}" />'
            )
    return elems


def make_wall_windows(
    bldg: dict[str, Any], side: str, proj: dict[str, Any], palette: dict[str, str]
) -> list[str]:
    """按参数化行列配置生成建筑墙面窗户（严格 1 polygon/扇窗）。"""
    win_cfg = (bldg.get("windows") or {}).get(side)
    if not win_cfg:
        return []
    faces = _get_box_faces(bldg, proj)
    return _render_wall_windows_on_quad(
        faces[side], win_cfg, str(bldg.get("id", "?")), side, palette
    )


def _get_box_faces(
    box: dict[str, Any], proj: dict[str, Any]
) -> dict[str, list[tuple[float, float]]]:
    """获取建筑/盒体的三个可见面顶点（支持 quad_faces 透视实测或 3D 投影）。"""
    qf = box.get("quad_faces")
    if qf:
        return {
            name: [(float(pt[0]), float(pt[1])) for pt in qf[name]]
            for name in ("roof", "left_wall", "right_wall")
            if name in qf
        }
    return make_iso_box_faces(
        float(box["u"]),
        float(box["v"]),
        float(box["z"]),
        float(box["du"]),
        float(box["dv"]),
        float(box["dz"]),
        proj,
    )


def _z_sort_key(item: dict[str, Any]) -> tuple[float, float, float]:
    """画家算法 Z-order 排序键：优先显式 z_order，其次按中心深度 (u+v) 和 z 升序。"""
    if "z_order" in item and item["z_order"] is not None:
        return (0.0, float(item["z_order"]), float(item.get("z", 0.0)))
    cu = float(item.get("u", 0.0)) + float(item.get("du", 0.0)) * 0.5
    cv = float(item.get("v", 0.0)) + float(item.get("dv", 0.0)) * 0.5
    return (1.0, cu + cv, float(item.get("z", 0.0)))


def _render_iso_box_svg(
    box: dict[str, Any], proj: dict[str, Any], palette: dict[str, str], with_windows: bool = False
) -> list[str]:
    """生成单个等轴测或透视盒体（含屋顶内框、窗户与门/面板）的 SVG <g> 元素列表。"""
    faces = _get_box_faces(box, proj)
    stroke = resolve_color(box.get("stroke"), palette, "none")
    stroke_width = float(box.get("stroke_width", 0.0))
    stroke_join = "round" if stroke != "none" and stroke_width > 0 else None

    face_colors = {
        "roof": resolve_color(box.get("roof_color"), palette, "#DCE7F5"),
        "left_wall": resolve_color(box.get("left_color"), palette, "#B5C9E2"),
        "right_wall": resolve_color(box.get("right_color"), palette, "#8EAAD0"),
    }

    lines: list[str] = []
    box_id = html.escape(str(box.get("id", "box")), quote=True)
    lines.append(f'  <g id="{box_id}">')
    for face_name in ("left_wall", "right_wall", "roof"):
        if face_name not in faces:
            continue
        attrs = _svg_attrs(
            points=_fmt_pts(faces[face_name]),
            fill=face_colors[face_name],
            stroke=stroke if stroke != "none" else None,
            stroke_width=stroke_width if stroke != "none" and stroke_width > 0 else None,
            stroke_linejoin=stroke_join,
        )
        lines.append(f"    <polygon {attrs} />")

    roof_inset = box.get("roof_inset")
    if roof_inset and "roof" in faces:
        in_pts = _inset_quad(faces["roof"], float(roof_inset.get("ratio", 0.12)))
        in_fill = resolve_color(roof_inset.get("fill"), palette, face_colors["roof"])
        in_stroke = resolve_color(roof_inset.get("stroke"), palette, stroke)
        in_sw = float(roof_inset.get("stroke_width", max(0.8, stroke_width * 0.8)))
        attrs = _svg_attrs(
            points=_fmt_pts(in_pts),
            fill=in_fill,
            stroke=in_stroke if in_stroke != "none" else None,
            stroke_width=in_sw if in_stroke != "none" and in_sw > 0 else None,
            stroke_linejoin="round" if in_stroke != "none" and in_sw > 0 else None,
        )
        lines.append(f"    <polygon {attrs} />")

    if with_windows or box.get("windows") or box.get("wall_panels"):
        for side in ("left_wall", "right_wall"):
            if side not in faces:
                continue
            win_cfg = (box.get("windows") or {}).get(side)
            if win_cfg:
                lines.extend(
                    _render_wall_windows_on_quad(
                        faces[side], win_cfg, str(box.get("id", "?")), side, palette
                    )
                )
            panels_cfg = (box.get("wall_panels") or {}).get(side)
            if panels_cfg:
                lines.extend(_render_wall_panels_on_quad(faces[side], panels_cfg, palette))

    lines.append("  </g>")
    return lines


def _render_iso_cylinder_svg(
    cyl: dict[str, Any], proj: dict[str, Any], palette: dict[str, str]
) -> list[str]:
    """生成等轴测立体圆盘/圆柱（侧壁裙边 path + 顶面 ellipse + 可选标识）。"""
    if "iso_pos" in cyl:
        cx, cy = iso_project(
            float(cyl["iso_pos"][0]),
            float(cyl["iso_pos"][1]),
            float(cyl["iso_pos"][2]),
            proj,
        )
    else:
        cx, cy = float(cyl["cx"]), float(cyl["cy"])
    rx = float(cyl["rx"])
    ry = float(cyl["ry"])
    h = float(cyl.get("height_px", 10.0))

    top_fill = resolve_color(cyl.get("top_fill"), palette, "#68A86C")
    side_fill = resolve_color(cyl.get("side_fill"), palette, "#46814B")
    stroke = resolve_color(cyl.get("stroke"), palette, "#1F2937")
    sw = float(cyl.get("stroke_width", 1.2))
    cid = html.escape(str(cyl.get("id", "cylinder")), quote=True)

    lines: list[str] = [f'  <g id="{cid}">']
    if h > 0:
        side_d = (
            f"M {cx - rx:.2f},{cy:.2f} "
            f"L {cx - rx:.2f},{cy + h:.2f} "
            f"A {rx:.2f},{ry:.2f} 0 0 0 {cx + rx:.2f},{cy + h:.2f} "
            f"L {cx + rx:.2f},{cy:.2f} "
            f"A {rx:.2f},{ry:.2f} 0 0 1 {cx - rx:.2f},{cy:.2f} Z"
        )
        side_attrs = _svg_attrs(
            d=side_d,
            fill=side_fill,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_linejoin="round" if stroke != "none" else None,
        )
        lines.append(f"    <path {side_attrs} />")

    top_attrs = _svg_attrs(
        cx=f"{cx:.2f}",
        cy=f"{cy:.2f}",
        rx=f"{rx:.2f}",
        ry=f"{ry:.2f}",
        fill=top_fill,
        stroke=stroke if stroke != "none" else None,
        stroke_width=sw if stroke != "none" and sw > 0 else None,
    )
    lines.append(f"    <ellipse {top_attrs} />")

    ring_ratio = cyl.get("inner_ring_ratio")
    if ring_ratio:
        rr = float(ring_ratio)
        ring_attrs = _svg_attrs(
            cx=f"{cx:.2f}",
            cy=f"{cy:.2f}",
            rx=f"{rx * rr:.2f}",
            ry=f"{ry * rr:.2f}",
            fill="none",
            stroke=resolve_color(cyl.get("ring_stroke"), palette, "#FFFFFF"),
            stroke_width=float(cyl.get("ring_stroke_width", 2.0)),
        )
        lines.append(f"    <ellipse {ring_attrs} />")

    for poly in cyl.get("top_polygons", []):
        pts = [(float(x), float(y)) for x, y in poly["points"]]
        p_attrs = _svg_attrs(
            points=_fmt_pts(pts),
            fill=resolve_color(poly.get("fill"), palette, "#FFFFFF"),
            stroke=resolve_color(poly.get("stroke"), palette, "none")
            if poly.get("stroke")
            else None,
            stroke_width=poly.get("stroke_width") if poly.get("stroke") else None,
        )
        lines.append(f"    <polygon {p_attrs} />")

    lines.append("  </g>")
    return lines


def catmull_rom_to_cubic_beziers(
    points: list[tuple[float, float]], tension: float = 0.5
) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """将 2D 点列转换为平滑三次贝塞尔段列表 [(c1, c2, end), ...]。"""
    n = len(points)
    if n < 2:
        return []
    if n == 2:
        p0, p1 = points[0], points[1]
        c1 = (p0[0] + (p1[0] - p0[0]) / 3.0, p0[1] + (p1[1] - p0[1]) / 3.0)
        c2 = (p0[0] + 2.0 * (p1[0] - p0[0]) / 3.0, p0[1] + 2.0 * (p1[1] - p0[1]) / 3.0)
        return [(c1, c2, p1)]

    padded = [
        (2 * points[0][0] - points[1][0], 2 * points[0][1] - points[1][1]),
        *points,
        (2 * points[-1][0] - points[-2][0], 2 * points[-1][1] - points[-2][1]),
    ]
    segments: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    factor = float(tension) / 3.0
    for i in range(1, n):
        p_prev = padded[i - 1]
        p_curr = padded[i]
        p_next = padded[i + 1]
        p_next2 = padded[i + 2]
        c1 = (
            p_curr[0] + (p_next[0] - p_prev[0]) * factor,
            p_curr[1] + (p_next[1] - p_prev[1]) * factor,
        )
        c2 = (
            p_next[0] - (p_next2[0] - p_curr[0]) * factor,
            p_next[1] - (p_next2[1] - p_curr[1]) * factor,
        )
        segments.append((c1, c2, p_next))
    return segments


def _pts_to_open_path_d(pts: list[tuple[float, float]], tension: float = 0.5) -> str:
    segs = catmull_rom_to_cubic_beziers(pts, tension)
    cmds = [f"M {pts[0][0]:.2f},{pts[0][1]:.2f}"]
    for c1, c2, end in segs:
        cmds.append(f"C {c1[0]:.2f},{c1[1]:.2f} {c2[0]:.2f},{c2[1]:.2f} {end[0]:.2f},{end[1]:.2f}")
    return " ".join(cmds)


def _pair_to_closed_path_d(
    edge_a: list[tuple[float, float]],
    edge_b: list[tuple[float, float]],
    tension: float = 0.5,
) -> str:
    b_rev = list(reversed(edge_b))
    segs_a = catmull_rom_to_cubic_beziers(edge_a, tension)
    segs_b = catmull_rom_to_cubic_beziers(b_rev, tension)
    cmds = [f"M {edge_a[0][0]:.2f},{edge_a[0][1]:.2f}"]
    for c1, c2, end in segs_a:
        cmds.append(f"C {c1[0]:.2f},{c1[1]:.2f} {c2[0]:.2f},{c2[1]:.2f} {end[0]:.2f},{end[1]:.2f}")
    cmds.append(f"L {b_rev[0][0]:.2f},{b_rev[0][1]:.2f}")
    for c1, c2, end in segs_b:
        cmds.append(f"C {c1[0]:.2f},{c1[1]:.2f} {c2[0]:.2f},{c2[1]:.2f} {end[0]:.2f},{end[1]:.2f}")
    cmds.append("Z")
    return " ".join(cmds)


def _offset_2d_polyline(
    pts: list[tuple[float, float]], half_w: float
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """沿 2D 折线各点法向计算左右偏移边界点列。"""
    n = len(pts)
    upper: list[tuple[float, float]] = []
    lower: list[tuple[float, float]] = []
    for i in range(n):
        if i == 0:
            dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
        elif i == n - 1:
            dx, dy = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
        else:
            dx, dy = pts[i + 1][0] - pts[i - 1][0], pts[i + 1][1] - pts[i - 1][1]
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length, dx / length
        upper.append((pts[i][0] + nx * half_w, pts[i][1] + ny * half_w))
        lower.append((pts[i][0] - nx * half_w, pts[i][1] - ny * half_w))
    return upper, lower


def render_ribbon_svg_elements(
    rib: dict[str, Any], proj: dict[str, Any], palette: dict[str, str]
) -> list[str]:
    """生成单条丝带对应的 SVG 元素（支持 open_edges 拆分防止起止端封口线）。"""
    tension = float(rib.get("tension", 0.5))
    fill = resolve_color(rib.get("fill"), palette, "#14B8A6")
    fill_op = float(rib.get("fill_opacity", 0.35))
    stroke = resolve_color(rib.get("stroke"), palette, "none")
    sw = float(rib.get("stroke_width", 0.0))
    s_op = float(rib.get("stroke_opacity", 1.0))
    open_edges = bool(rib.get("open_edges", False))
    rid = rib.get("id", "ribbon")

    edge_a: list[tuple[float, float]] | None = None
    edge_b: list[tuple[float, float]] | None = None
    center_pts: list[tuple[float, float]] | None = None

    if "raw_path" in rib:
        d_str = str(rib["raw_path"])
        is_closed = bool(rib.get("closed", True))
        attrs = _svg_attrs(
            id=rid,
            d=d_str,
            fill=fill if is_closed else "none",
            fill_opacity=fill_op if is_closed else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_opacity=s_op if stroke != "none" and s_op < 1.0 else None,
            stroke_linecap="round" if stroke != "none" else None,
            stroke_linejoin="round" if stroke != "none" else None,
        )
        return [f"  <path {attrs} />"]

    if "band_pair" in rib:
        bp = rib["band_pair"]
        if "iso_outer" in bp:
            edge_a = [iso_project(float(u), float(v), float(z), proj) for u, v, z in bp["iso_outer"]]
            edge_b = [iso_project(float(u), float(v), float(z), proj) for u, v, z in bp["iso_inner"]]
        else:
            edge_a = [(float(p[0]), float(p[1])) for p in bp["outer"]]
            edge_b = [(float(p[0]), float(p[1])) for p in bp["inner"]]
        if "centerline" in bp:
            center_pts = [(float(p[0]), float(p[1])) for p in bp["centerline"]]
        elif "iso_centerline" in bp:
            center_pts = [
                iso_project(float(u), float(v), float(z), proj)
                for u, v, z in bp["iso_centerline"]
            ]
        closed_d = _pair_to_closed_path_d(edge_a, edge_b, tension)
        is_closed = True
    elif "bezier_segments" in rib:
        spec = rib["bezier_segments"]
        sx, sy = spec["start"]
        cmds = [f"M {sx:.2f},{sy:.2f}"]
        for c1x, c1y, c2x, c2y, ex, ey in spec["cubics"]:
            cmds.append(f"C {c1x:.2f},{c1y:.2f} {c2x:.2f},{c2y:.2f} {ex:.2f},{ey:.2f}")
        is_closed = bool(spec.get("closed", False))
        if is_closed:
            cmds.append("Z")
        closed_d = " ".join(cmds)
    else:
        waypoints = rib.get("iso_waypoints", [])
        pts_2d = rib.get("points_2d")
        if pts_2d is not None:
            pts = [(float(p[0]), float(p[1])) for p in pts_2d]
        else:
            if len(waypoints) < 2:
                raise ValueError(f"丝带 '{rid}' 至少需要 2 个航路点")
            pts = [iso_project(float(u), float(v), float(z), proj) for u, v, z in waypoints]

        if rib.get("ribbon_dz") is not None and pts_2d is None:
            dz = float(rib["ribbon_dz"])
            edge_a = [iso_project(float(u), float(v), float(z) + dz * 0.5, proj) for u, v, z in waypoints]
            edge_b = [iso_project(float(u), float(v), float(z) - dz * 0.5, proj) for u, v, z in waypoints]
            closed_d = _pair_to_closed_path_d(edge_a, edge_b, tension)
            is_closed = True
        elif rib.get("ribbon_dy") is not None:
            dy = float(rib["ribbon_dy"])
            edge_a = [(p[0], p[1] - dy * 0.5) for p in pts]
            edge_b = [(p[0], p[1] + dy * 0.5) for p in pts]
            closed_d = _pair_to_closed_path_d(edge_a, edge_b, tension)
            is_closed = True
        elif rib.get("ribbon_width") is not None:
            half_w = float(rib["ribbon_width"]) * 0.5
            edge_a, edge_b = _offset_2d_polyline(pts, half_w)
            center_pts = pts if rib.get("draw_centerline") else None
            closed_d = _pair_to_closed_path_d(edge_a, edge_b, tension)
            is_closed = True
        else:
            closed_d = _pts_to_open_path_d(pts, tension)
            is_closed = False

    out: list[str] = []
    if is_closed and open_edges and edge_a is not None and edge_b is not None:
        fill_attrs = _svg_attrs(
            id=f"{rid}_fill",
            d=closed_d,
            fill=fill,
            fill_opacity=fill_op,
            stroke="none",
        )
        out.append(f"  <path {fill_attrs} />")
        if stroke != "none" and sw > 0:
            for suffix, edge_pts in (("edge_a", edge_a), ("edge_b", edge_b)):
                e_attrs = _svg_attrs(
                    id=f"{rid}_{suffix}",
                    d=_pts_to_open_path_d(edge_pts, tension),
                    fill="none",
                    stroke=stroke,
                    stroke_width=sw,
                    stroke_opacity=s_op if s_op < 1.0 else None,
                    stroke_linecap="round",
                    stroke_linejoin="round",
                )
                out.append(f"  <path {e_attrs} />")
    else:
        attrs = _svg_attrs(
            id=rid,
            d=closed_d,
            fill=fill if is_closed else "none",
            fill_opacity=fill_op if is_closed else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_opacity=s_op if stroke != "none" and s_op < 1.0 else None,
            stroke_linecap="round" if stroke != "none" else None,
            stroke_linejoin="round" if stroke != "none" else None,
        )
        out.append(f"  <path {attrs} />")

    if center_pts is not None:
        c_stroke = resolve_color(rib.get("centerline_stroke"), palette, stroke if stroke != "none" else "#0F766E")
        c_sw = float(rib.get("centerline_width", max(1.2, sw)))
        c_op = float(rib.get("centerline_opacity", s_op))
        c_dash = rib.get("centerline_dasharray")
        c_attrs = _svg_attrs(
            id=f"{rid}_center",
            d=_pts_to_open_path_d(center_pts, tension),
            fill="none",
            stroke=c_stroke,
            stroke_width=c_sw,
            stroke_opacity=c_op if c_op < 1.0 else None,
            stroke_dasharray=c_dash,
            stroke_linecap="round",
        )
        out.append(f"  <path {c_attrs} />")

    return out


def render_node_svg_element(
    node: dict[str, Any], proj: dict[str, Any], palette: dict[str, str]
) -> str:
    if "iso_pos" in node:
        cx, cy = iso_project(
            float(node["iso_pos"][0]),
            float(node["iso_pos"][1]),
            float(node["iso_pos"][2]),
            proj,
        )
    else:
        cx, cy = float(node["pos"][0]), float(node["pos"][1])
    r = float(node.get("r", 7.0))
    fill = resolve_color(node.get("fill"), palette, "#F97316")
    f_op = float(node.get("fill_opacity", 1.0))
    stroke = resolve_color(node.get("stroke"), palette, "#FFFFFF")
    sw = float(node.get("stroke_width", 2.0))
    attrs = _svg_attrs(
        id=node.get("id"),
        cx=f"{cx:.2f}",
        cy=f"{cy:.2f}",
        r=f"{r:.2f}",
        fill=fill,
        fill_opacity=f_op if f_op < 1.0 else None,
        stroke=stroke if stroke != "none" else None,
        stroke_width=sw if stroke != "none" and sw > 0 else None,
    )
    return f"  <circle {attrs} />"


def _render_arrow_svg_elements(arrow: dict[str, Any], palette: dict[str, str]) -> list[str]:
    """生成纯几何矢量箭头（直线/折线 + 三角形头部，规避 SVGEdit 对 <marker> 的兼容性问题）。"""
    pts = [(float(p[0]), float(p[1])) for p in arrow["points"]]
    if len(pts) < 2:
        return []
    stroke = resolve_color(arrow.get("stroke"), palette, "#1E293B")
    sw = float(arrow.get("stroke_width", 2.0))
    head_len = float(arrow.get("head_len", max(8.0, sw * 4.0)))
    head_w = float(arrow.get("head_width", head_len * 0.7))

    p_prev, p_end = pts[-2], pts[-1]
    dx, dy = p_end[0] - p_prev[0], p_end[1] - p_prev[1]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux

    shaft_end = (p_end[0] - ux * (head_len * 0.8), p_end[1] - uy * (head_len * 0.8))
    shaft_pts = [*pts[:-1], shaft_end]
    d_cmd = f"M {shaft_pts[0][0]:.2f},{shaft_pts[0][1]:.2f} " + " ".join(
        f"L {p[0]:.2f},{p[1]:.2f}" for p in shaft_pts[1:]
    )
    base_pt = (p_end[0] - ux * head_len, p_end[1] - uy * head_len)
    tri_pts = [
        p_end,
        (base_pt[0] + nx * (head_w * 0.5), base_pt[1] + ny * (head_w * 0.5)),
        (base_pt[0] - nx * (head_w * 0.5), base_pt[1] - ny * (head_w * 0.5)),
    ]
    aid = html.escape(str(arrow.get("id", "arrow")), quote=True)
    return [
        f'  <g id="{aid}">',
        f'    <path d="{d_cmd}" fill="none" stroke="{html.escape(stroke, quote=True)}" '
        f'stroke-width="{sw:.4g}" stroke-linecap="round" stroke-linejoin="round" />',
        f'    <polygon points="{_fmt_pts(tri_pts)}" fill="{html.escape(stroke, quote=True)}" />',
        "  </g>",
    ]


def _render_label_svg_element(label: dict[str, Any], palette: dict[str, str]) -> str:
    x, y = float(label["pos"][0]), float(label["pos"][1])
    text_val = html.escape(str(label["text"]))
    fill = resolve_color(label.get("color"), palette, "#1E293B")
    font_size = float(label.get("font_size", 18.0))
    font_family = str(label.get("font_family", "Segoe UI, Microsoft YaHei, sans-serif"))
    font_weight = str(label.get("font_weight", "600"))
    anchor = str(label.get("text_anchor", "middle"))
    attrs = _svg_attrs(
        id=label.get("id"),
        x=f"{x:.2f}",
        y=f"{y:.2f}",
        fill=fill,
        font_size=font_size,
        font_family=font_family,
        font_weight=font_weight,
        text_anchor=anchor,
    )
    return f"  <text {attrs}>{text_val}</text>"


def trace_crop_with_vtracer(crop_cfg: dict[str, Any], scene_dir: Path) -> str:
    """仅对隔离裁剪的复杂微元素运行 vtracer，并返回包装后的 SVG <g> 片段。"""
    src_raw = Path(crop_cfg["source_image"])
    src_path = src_raw if src_raw.is_absolute() else (scene_dir / src_raw)
    if not src_path.exists():
        raise FileNotFoundError(f"traced_crops 源图片不存在: {src_path}")

    x1, y1, x2, y2 = (int(v) for v in crop_cfg["crop_box"])
    dx, dy, dw, dh = (float(v) for v in crop_cfg["dest_box"])
    filter_speckle = int(crop_cfg.get("filter_speckle", 8))
    crop_w = max(1, x2 - x1)
    crop_h = max(1, y2 - y1)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_png = Path(tmpdir) / "crop.png"
        tmp_svg = Path(tmpdir) / "crop.svg"
        Image.open(src_path).crop((x1, y1, x2, y2)).save(tmp_png)

        vtracer_bin = shutil.which("vtracer")
        if vtracer_bin:
            subprocess.run(
                [
                    vtracer_bin,
                    "--input",
                    str(tmp_png),
                    "--output",
                    str(tmp_svg),
                    "--colormode",
                    "color",
                    "--mode",
                    "polygon",
                    "--filter_speckle",
                    str(filter_speckle),
                ],
                check=True,
            )
        else:
            try:
                import vtracer  # type: ignore

                vtracer.convert_image_to_svg_py(
                    str(tmp_png),
                    str(tmp_svg),
                    colormode="color",
                    mode="polygon",
                    filter_speckle=filter_speckle,
                )
            except ImportError as exc:
                raise RuntimeError(
                    "场景包含 details.traced_crops，但本机未安装 vtracer CLI 或 Python vtracer 包。"
                    "请运行 `pip install vtracer` 或安装 vtracer CLI 后重试。"
                ) from exc

        tree = ET.parse(tmp_svg)
        root = tree.getroot()
        inner_elems: list[str] = []
        for elem in root:
            tag = elem.tag.split("}")[-1]
            if tag in {"path", "polygon", "rect", "circle"}:
                elem.tag = tag
                for child in elem.iter():
                    child.tag = child.tag.split("}")[-1]
                inner_elems.append("    " + ET.tostring(elem, encoding="unicode"))

    sx = dw / crop_w
    sy = dh / crop_h
    gid = html.escape(str(crop_cfg.get("id", "traced_crop")), quote=True)
    return (
        f'  <g id="{gid}" transform="translate({dx:.2f}, {dy:.2f}) scale({sx:.4f}, {sy:.4f})">\n'
        + "\n".join(inner_elems)
        + "\n  </g>"
    )


def wrap_svg(
    width: float,
    height: float,
    body_lines: list[str],
    frame_opacity: float = 0.004,
) -> str:
    """包装完整 SVG 文档并注入全画幅透明定位锚框防止 PowerPoint 缩放错位。"""
    frame_line = (
        f'  <rect id="canvas_frame" x="0" y="0" width="{width:.2f}" height="{height:.2f}" '
        f'fill="#FFFFFF" fill-opacity="{frame_opacity:.4g}" stroke="none" />'
    )
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{width:.2f}" height="{height:.2f}" '
            f'viewBox="0 0 {width:.2f} {height:.2f}">'
        ),
        frame_line,
        *body_lines,
        "</svg>",
        "",
    ]
    return "\n".join(parts)


def generate_all_layers(
    scene_path: Path, out_dir: Path, frame_opacity: float = 0.004
) -> dict[str, Any]:
    """解析 scene.json 并按遮挡顺序输出分层 SVG 与 manifest.json。"""
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene_dir = scene_path.parent

    canvas = scene.get("canvas", {})
    width = float(canvas.get("width", 1280))
    height = float(canvas.get("height", 720))
    bg_hex = str(canvas.get("background", "#FFFFFF"))
    slide_width_pt = float(canvas.get("slide_width_pt", 960.0))

    proj = scene.get("projection", {})
    palette: dict[str, str] = scene.get("palette", {})

    out_dir.mkdir(parents=True, exist_ok=True)

    # 层名映射与自定义有序图层桶（兼容旧固定名及任意前缀数字自定义层名，如 02a_rear_racks）
    alias_map = {
        "behind_base": "00b_back_ribbon",
        "behind_buildings": "01b_back_ribbon",
        "back": "01b_back_ribbon",
        "front": "04_ribbon",
    }

    def _norm_layer(raw: str | None, default_name: str) -> str:
        if not raw:
            return default_name
        return alias_map.get(str(raw), str(raw))

    custom_buckets: dict[str, list[str]] = {}

    def _add_to_bucket(layer_name: str, elems: list[str]) -> None:
        if not elems:
            return
        custom_buckets.setdefault(layer_name, []).extend(elems)

    base = scene.get("base", {})
    has_behind_base = any(
        _norm_layer(item.get("layer"), "04_ribbon") == "00b_back_ribbon"
        for item in (*scene.get("ribbons", []), *scene.get("nodes", []))
    )

    # --- 00_background (仅在存在 behind_base 元素时单独析出) ---
    if has_behind_base and base.get("draw_background", True):
        _add_to_bucket(
            "00_background",
            [
                f'  <rect id="background" x="0" y="0" width="{width:.2f}" height="{height:.2f}" '
                f'fill="{resolve_color(bg_hex, palette, "#FFFFFF")}" stroke="none" />'
            ],
        )

    # --- 01_base ---
    base_lines: list[str] = []
    if not has_behind_base and base.get("draw_background", True):
        base_lines.append(
            f'  <rect id="background" x="0" y="0" width="{width:.2f}" height="{height:.2f}" '
            f'fill="{resolve_color(bg_hex, palette, "#FFFFFF")}" stroke="none" />'
        )
    for box in sorted(base.get("iso_boxes", []), key=_z_sort_key):
        base_lines.extend(_render_iso_box_svg(box, proj, palette, with_windows=False))
    for tile in sorted(base.get("iso_tiles", []), key=_z_sort_key):
        u, v, z = float(tile["u"]), float(tile["v"]), float(tile.get("z", 0.0))
        du, dv = float(tile["du"]), float(tile["dv"])
        pts = [
            iso_project(u, v, z, proj),
            iso_project(u + du, v, z, proj),
            iso_project(u + du, v + dv, z, proj),
            iso_project(u, v + dv, z, proj),
        ]
        fill = resolve_color(tile.get("fill"), palette, "#DCE5F2")
        f_op = float(tile.get("fill_opacity", 1.0))
        stroke = resolve_color(tile.get("stroke"), palette, "none")
        sw = float(tile.get("stroke_width", 0.0))
        attrs = _svg_attrs(
            id=tile.get("id"),
            points=_fmt_pts(pts),
            fill=fill,
            fill_opacity=f_op if f_op < 1.0 else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
        )
        base_lines.append(f"  <polygon {attrs} />")

    grid = base.get("grid")
    if grid:
        u0, u1 = (float(x) for x in grid["u_range"])
        v0, v1 = (float(x) for x in grid["v_range"])
        step = float(grid.get("step", 1.0))
        gz = float(grid.get("z", 0.0))
        g_stroke = resolve_color(grid.get("stroke"), palette, "#CBD5E1")
        g_sw = float(grid.get("stroke_width", 0.8))
        g_op = float(grid.get("stroke_opacity", 0.6))
        base_lines.append('  <g id="iso_grid">')
        u_val = u0
        while u_val <= u1 + 1e-6:
            x_a, y_a = iso_project(u_val, v0, gz, proj)
            x_b, y_b = iso_project(u_val, v1, gz, proj)
            attrs = _svg_attrs(
                x1=f"{x_a:.2f}",
                y1=f"{y_a:.2f}",
                x2=f"{x_b:.2f}",
                y2=f"{y_b:.2f}",
                stroke=g_stroke,
                stroke_width=g_sw,
                stroke_opacity=g_op if g_op < 1.0 else None,
            )
            base_lines.append(f"    <line {attrs} />")
            u_val += step
        v_val = v0
        while v_val <= v1 + 1e-6:
            x_a, y_a = iso_project(u0, v_val, gz, proj)
            x_b, y_b = iso_project(u1, v_val, gz, proj)
            attrs = _svg_attrs(
                x1=f"{x_a:.2f}",
                y1=f"{y_a:.2f}",
                x2=f"{x_b:.2f}",
                y2=f"{y_b:.2f}",
                stroke=g_stroke,
                stroke_width=g_sw,
                stroke_opacity=g_op if g_op < 1.0 else None,
            )
            base_lines.append(f"    <line {attrs} />")
            v_val += step
        base_lines.append("  </g>")

    for poly in base.get("polygons", []):
        pts = [(float(x), float(y)) for x, y in poly["points"]]
        fill = resolve_color(poly.get("fill"), palette, "#DCE5F2")
        f_op = float(poly.get("fill_opacity", 1.0))
        stroke = resolve_color(poly.get("stroke"), palette, "none")
        sw = float(poly.get("stroke_width", 0.0))
        attrs = _svg_attrs(
            id=poly.get("id"),
            points=_fmt_pts(pts),
            fill=fill,
            fill_opacity=f_op if f_op < 1.0 else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_linejoin="round" if stroke != "none" and sw > 0 else None,
        )
        base_lines.append(f"  <polygon {attrs} />")
    custom_buckets["01_base"] = base_lines

    # --- 02_buildings (支持自定义 layer 与 Z-order) ---
    custom_buckets.setdefault("02_buildings", [])
    for bldg in sorted(scene.get("buildings", []), key=_z_sort_key):
        lname = _norm_layer(bldg.get("layer"), "02_buildings")
        _add_to_bucket(lname, _render_iso_box_svg(bldg, proj, palette, with_windows=True))

    # --- 03_details (支持自定义 layer) ---
    custom_buckets.setdefault("03_details", [])
    details = scene.get("details", {})
    for box in sorted(details.get("iso_boxes", []), key=_z_sort_key):
        lname = _norm_layer(box.get("layer"), "03_details")
        _add_to_bucket(lname, _render_iso_box_svg(box, proj, palette, with_windows=False))
    for cyl in sorted(details.get("iso_cylinders", []), key=_z_sort_key):
        lname = _norm_layer(cyl.get("layer"), "03_details")
        _add_to_bucket(lname, _render_iso_cylinder_svg(cyl, proj, palette))
    for poly in details.get("polygons", []):
        pts = [(float(x), float(y)) for x, y in poly["points"]]
        fill = resolve_color(poly.get("fill"), palette, "#94A3B8")
        f_op = float(poly.get("fill_opacity", 1.0))
        stroke = resolve_color(poly.get("stroke"), palette, "none")
        sw = float(poly.get("stroke_width", 0.0))
        attrs = _svg_attrs(
            id=poly.get("id"),
            points=_fmt_pts(pts),
            fill=fill,
            fill_opacity=f_op if f_op < 1.0 else None,
            stroke=stroke if stroke != "none" else None,
            stroke_width=sw if stroke != "none" and sw > 0 else None,
            stroke_linejoin="round" if stroke != "none" and sw > 0 else None,
        )
        _add_to_bucket(_norm_layer(poly.get("layer"), "03_details"), [f"  <polygon {attrs} />"])
    for ell in details.get("ellipses", []):
        attrs = _svg_attrs(
            id=ell.get("id"),
            cx=f"{float(ell['cx']):.2f}",
            cy=f"{float(ell['cy']):.2f}",
            rx=f"{float(ell['rx']):.2f}",
            ry=f"{float(ell['ry']):.2f}",
            fill=resolve_color(ell.get("fill"), palette, "#68A86C"),
            fill_opacity=ell.get("fill_opacity"),
            stroke=resolve_color(ell.get("stroke"), palette, "none") if ell.get("stroke") else None,
            stroke_width=ell.get("stroke_width") if ell.get("stroke") else None,
        )
        _add_to_bucket(_norm_layer(ell.get("layer"), "03_details"), [f"  <ellipse {attrs} />"])
    for crop_cfg in details.get("traced_crops", []):
        _add_to_bucket(
            _norm_layer(crop_cfg.get("layer"), "03_details"),
            [trace_crop_with_vtracer(crop_cfg, scene_dir)],
        )

    # --- 04_ribbon & 跨层丝带/节点 ---
    custom_buckets.setdefault("04_ribbon", [])
    for rib in scene.get("ribbons", []):
        lname = _norm_layer(rib.get("layer"), "04_ribbon")
        _add_to_bucket(lname, render_ribbon_svg_elements(rib, proj, palette))
    for node in scene.get("nodes", []):
        lname = _norm_layer(node.get("layer"), "04_ribbon")
        _add_to_bucket(lname, [render_node_svg_element(node, proj, palette)])

    # --- 可选 05_annotations ---
    for arr in scene.get("arrows", []):
        _add_to_bucket(
            _norm_layer(arr.get("layer"), "05_annotations"),
            _render_arrow_svg_elements(arr, palette),
        )
    for lbl in scene.get("labels", []):
        _add_to_bucket(
            _norm_layer(lbl.get("layer"), "05_annotations"),
            [_render_label_svg_element(lbl, palette)],
        )

    # 按字典序排列（00_ < 00b_ < 01_ < 01b_ < 02_ < 02a_ < ... < 03_ < 04_ < 05_）
    # 始终保留核心图层；若用户显式使用了自定义 02* 分层（如 02a_...），则跳过空的 02_buildings
    has_custom_buildings = any(
        k.startswith("02") and k != "02_buildings" and v for k, v in custom_buckets.items()
    )
    core_layers = {"01_base", "03_details", "04_ribbon"}
    if not has_custom_buildings:
        core_layers.add("02_buildings")
    ordered_names = sorted(
        k for k, v in custom_buckets.items() if v or k in core_layers
    )
    generated_files: list[str] = []
    for lname in ordered_names:
        fname = f"{lname}.svg"
        (out_dir / fname).write_text(
            wrap_svg(width, height, custom_buckets[lname], frame_opacity), encoding="utf-8"
        )
        generated_files.append(fname)

    manifest = {
        "canvas_width": width,
        "canvas_height": height,
        "slide_width_pt": slide_width_pt,
        "slide_height_pt": round(slide_width_pt * height / width, 4),
        "layers": generated_files,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="从 scene.json 生成分层等轴测矢量 SVG 图层"
    )
    parser.add_argument("--scene", required=True, help="输入 scene.json 路径")
    parser.add_argument("--out-dir", required=True, help="输出 SVG 图层目录")
    parser.add_argument(
        "--frame-opacity",
        type=float,
        default=0.004,
        help="全画幅定位锚框 fill-opacity (默认 0.004，可防止 PowerPoint SVGEdit 裁切留白)",
    )
    args = parser.parse_args()

    manifest = generate_all_layers(
        Path(args.scene).resolve(),
        Path(args.out_dir).resolve(),
        frame_opacity=args.frame_opacity,
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
