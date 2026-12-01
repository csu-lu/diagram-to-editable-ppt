#!/usr/bin/env python3
"""使用 Windows PowerPoint COM 将分层 SVG 插入幻灯片并转换为原生可编辑形状。

核心流程：
  1. 启动独立 PowerPoint COM 实例（Visible=True, ppViewNormal）。
  2. 按 manifest.json 比例创建空白幻灯片，依次在 (0, 0) 插入各层 SVG。
  3. 对每个插入的 SVG 调用 app.CommandBars.ExecuteMso("SVGEdit") 并等待其转为原生形状组。
  4. 保存 rebuilt.pptx 并导出 Slide 1 为 preview.png，打印每层形状转换校验结果。
"""

from __future__ import annotations

import argparse
import json
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import pythoncom
import win32com.client

# PowerPoint 常量
PP_LAYOUT_BLANK = 12
PP_VIEW_NORMAL = 9
MSO_PICTURE = 13
MSO_GROUP = 6


def _parse_svg_canvas(svg_path: Path) -> tuple[float, float]:
    """从 SVG viewBox 或 width/height 解析逻辑画布宽高。"""
    root = ET.parse(svg_path).getroot()
    vb = root.attrib.get("viewBox")
    if vb:
        nums = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[2], nums[3]
    w_str = re.sub(r"[^\d.]", "", root.attrib.get("width", "1280")) or "1280"
    h_str = re.sub(r"[^\d.]", "", root.attrib.get("height", "720")) or "720"
    return float(w_str), float(h_str)


def _discover_layers(
    layers_dir: Path, slide_width_pt: float | None
) -> tuple[list[Path], float, float]:
    """从 manifest.json 或目录 *.svg 加载有序图层列表与幻灯片尺寸（pt）。"""
    manifest_path = layers_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        svgs = [layers_dir / name for name in manifest["layers"]]
        cw = float(manifest["canvas_width"])
        ch = float(manifest["canvas_height"])
        sw = float(slide_width_pt or manifest.get("slide_width_pt", 960.0))
        sh = sw * ch / cw
        return svgs, sw, sh

    svgs = sorted(layers_dir.glob("*.svg"))
    if not svgs:
        raise FileNotFoundError(f"目录中未找到任何 SVG 文件: {layers_dir}")
    cw, ch = _parse_svg_canvas(svgs[0])
    sw = float(slide_width_pt or 960.0)
    sh = sw * ch / cw
    return svgs, sw, sh


def _snapshot_shapes(slide: Any) -> list[tuple[int, str, int]]:
    """采集当前幻灯片上所有顶层形状的 (Id, Name, Type)。"""
    res: list[tuple[int, str, int]] = []
    for i in range(1, slide.Shapes.Count + 1):
        sh = slide.Shapes(i)
        res.append((int(sh.Id), str(sh.Name), int(sh.Type)))
    return res


def _convert_svg_shape(
    app: Any,
    slide: Any,
    pic_shape: Any,
    layer_name: str,
    timeout_sec: float,
    strip_frame: bool,
) -> dict[str, Any]:
    """对刚插入的 SVG 形状执行 SVGEdit 并轮询直到转换完成。"""
    pic_id = int(pic_shape.Id)
    before_ids = {int(slide.Shapes(i).Id) for i in range(1, slide.Shapes.Count + 1)}

    def _trigger_svg_edit() -> None:
        slide.Select()
        pic_shape.Select()
        pythoncom.PumpWaitingMessages()
        time.sleep(0.15)
        app.CommandBars.ExecuteMso("SVGEdit")

    _trigger_svg_edit()

    deadline = time.monotonic() + timeout_sec
    retried = False
    converted = False

    while time.monotonic() < deadline:
        pythoncom.PumpWaitingMessages()
        time.sleep(0.25)
        snap = _snapshot_shapes(slide)
        pic_still_exists = any(sid == pic_id and stype == MSO_PICTURE for sid, _, stype in snap)
        if not pic_still_exists:
            converted = True
            break
        if not retried and (deadline - time.monotonic()) < timeout_sec * 0.45:
            retried = True
            try:
                _trigger_svg_edit()
            except Exception:
                pass

    snap_after = _snapshot_shapes(slide)
    new_shapes = [
        slide.Shapes(i)
        for i in range(1, slide.Shapes.Count + 1)
        if int(slide.Shapes(i).Id) not in before_ids or int(slide.Shapes(i).Type) != MSO_PICTURE
    ]

    # 查找本步新产生或替代原 pic_id 的形状
    target_shapes = [
        slide.Shapes(i)
        for i in range(1, slide.Shapes.Count + 1)
        if int(slide.Shapes(i).Id) not in (before_ids - {pic_id})
    ]

    if strip_frame and converted:
        slide_w = float(slide.Parent.PageSetup.SlideWidth)
        slide_h = float(slide.Parent.PageSetup.SlideHeight)
        for sh in target_shapes:
            if int(sh.Type) == MSO_GROUP:
                for idx in range(sh.GroupItems.Count, 0, -1):
                    item = sh.GroupItems(idx)
                    if (
                        abs(float(item.Left)) < 2.0
                        and abs(float(item.Top)) < 2.0
                        and abs(float(item.Width) - slide_w) < 4.0
                        and abs(float(item.Height) - slide_h) < 4.0
                    ):
                        item.Delete()
                        break

    info_list: list[dict[str, Any]] = []
    for idx, sh in enumerate(target_shapes):
        try:
            sh.Name = layer_name if len(target_shapes) == 1 else f"{layer_name}_{idx+1}"
        except Exception:
            pass
        item_count = int(sh.GroupItems.Count) if int(sh.Type) == MSO_GROUP else 1
        info_list.append(
            {
                "name": str(sh.Name),
                "type": int(sh.Type),
                "left": round(float(sh.Left), 2),
                "top": round(float(sh.Top), 2),
                "width": round(float(sh.Width), 2),
                "height": round(float(sh.Height), 2),
                "items": item_count,
            }
        )

    residual_pictures = sum(1 for _, _, st in snap_after if st == MSO_PICTURE)
    return {
        "layer": layer_name,
        "converted": converted,
        "residual_pictures": residual_pictures,
        "shapes": info_list,
    }


def _sanitize_pptx_metadata(pptx_path: Path, author: str = "diagram-to-editable-ppt") -> None:
    """移除 PPTX docProps/core.xml 中由本地 Office 自动写入的个人作者与修改者信息。"""
    tmp_path = pptx_path.with_suffix(".pptx.tmp")
    with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/core.xml":
                xml_text = data.decode("utf-8", errors="ignore")
                xml_text = re.sub(
                    r"<dc:creator>.*?</dc:creator>",
                    f"<dc:creator>{author}</dc:creator>",
                    xml_text,
                    flags=re.DOTALL,
                )
                xml_text = re.sub(
                    r"<cp:lastModifiedBy>.*?</cp:lastModifiedBy>",
                    f"<cp:lastModifiedBy>{author}</cp:lastModifiedBy>",
                    xml_text,
                    flags=re.DOTALL,
                )
                data = xml_text.encode("utf-8")
            zout.writestr(item, data)
    tmp_path.replace(pptx_path)


def assemble_ppt(
    layers_dir: Path,
    out_pptx: Path,
    preview_png: Path,
    slide_width_pt: float | None = None,
    export_width: int = 1920,
    timeout_sec: float = 8.0,
    strip_frame: bool = False,
    keep_open: bool = False,
) -> dict[str, Any]:
    """执行 PowerPoint COM 自动化组装与导出。"""
    svgs, sw, sh = _discover_layers(layers_dir, slide_width_pt)
    for svg in svgs:
        if not svg.exists():
            raise FileNotFoundError(f"找不到图层 SVG: {svg}")

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    preview_png.parent.mkdir(parents=True, exist_ok=True)
    export_height = max(1, int(round(export_width * sh / sw)))

    pythoncom.CoInitialize()
    app = None
    pres = None
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        app.Visible = True
        pres = app.Presentations.Add(WithWindow=True)
        pres.PageSetup.SlideWidth = sw
        pres.PageSetup.SlideHeight = sh

        slide = pres.Slides.Add(1, PP_LAYOUT_BLANK)
        if app.ActiveWindow is not None:
            app.ActiveWindow.ViewType = PP_VIEW_NORMAL
        slide.Select()

        layer_reports: list[dict[str, Any]] = []
        for svg in svgs:
            pic = slide.Shapes.AddPicture(
                FileName=str(svg.resolve()),
                LinkToFile=False,
                SaveWithDocument=True,
                Left=0,
                Top=0,
                Width=sw,
                Height=sh,
            )
            rep = _convert_svg_shape(
                app=app,
                slide=slide,
                pic_shape=pic,
                layer_name=svg.stem,
                timeout_sec=timeout_sec,
                strip_frame=strip_frame,
            )
            layer_reports.append(rep)

        pres.SaveAs(str(out_pptx.resolve()))
        slide.Export(str(preview_png.resolve()), "PNG", export_width, export_height)

        final_snap = _snapshot_shapes(slide)
        unconverted = [name for _, name, stype in final_snap if stype == MSO_PICTURE]

    finally:
        if not keep_open:
            if pres is not None:
                try:
                    pres.Close()
                except Exception:
                    pass
            if app is not None:
                try:
                    app.Quit()
                except Exception:
                    pass
        pythoncom.CoUninitialize()

    if not keep_open and out_pptx.exists():
        _sanitize_pptx_metadata(out_pptx)

    return {
        "pptx": str(out_pptx.resolve()),
        "preview_png": str(preview_png.resolve()),
        "slide_size_pt": [round(sw, 2), round(sh, 2)],
        "export_size_px": [export_width, export_height],
        "total_top_shapes": len(final_snap),
        "unconverted_pictures": unconverted,
        "layers": layer_reports,
    }


def export_existing_pptx(
    pptx_path: Path,
    preview_png: Path,
    export_width: int = 2048,
    slide_index: int = 1,
) -> dict[str, Any]:
    """以只读方式打开现有 PPTX 并导出指定幻灯片为高清 PNG（绝不修改原文件）。"""
    if not pptx_path.exists():
        raise FileNotFoundError(f"找不到 PPTX 文件: {pptx_path}")
    preview_png.parent.mkdir(parents=True, exist_ok=True)

    pythoncom.CoInitialize()
    app = None
    pres = None
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        abs_pptx = str(pptx_path.resolve())
        try:
            pres = app.Presentations.Open(
                FileName=abs_pptx, ReadOnly=True, Untitled=False, WithWindow=False
            )
        except Exception:
            app.Visible = True
            pres = app.Presentations.Open(
                FileName=abs_pptx, ReadOnly=True, Untitled=False, WithWindow=True
            )

        sw = float(pres.PageSetup.SlideWidth)
        sh = float(pres.PageSetup.SlideHeight)
        export_height = max(1, int(round(export_width * sh / sw)))

        slide = pres.Slides(slide_index)
        slide.Export(str(preview_png.resolve()), "PNG", export_width, export_height)
        snap = _snapshot_shapes(slide)
        return {
            "mode": "export_only_readonly",
            "pptx": abs_pptx,
            "slide_index": slide_index,
            "preview_png": str(preview_png.resolve()),
            "slide_size_pt": [round(sw, 2), round(sh, 2)],
            "export_size_px": [export_width, export_height],
            "total_top_shapes": len(snap),
        }
    finally:
        if pres is not None:
            try:
                pres.Close()
            except Exception:
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="将分层 SVG 组装到 PowerPoint 并通过 SVGEdit 转为原生可编辑形状，或只读重导出已有 PPTX"
    )
    parser.add_argument("--layers-dir", help="分层 SVG 所在目录（组装模式必填）")
    parser.add_argument("--out-pptx", help="输出 rebuilt.pptx 路径（组装模式必填）")
    parser.add_argument(
        "--from-pptx",
        help="只读模式：从现有 PPTX 重新导出预览 PNG（绝不修改或保存原文件）",
    )
    parser.add_argument(
        "--slide-index",
        type=int,
        default=1,
        help="配合 --from-pptx 导出的幻灯片序号（默认 1）",
    )
    parser.add_argument("--preview", required=True, help="输出预览 PNG 路径")
    parser.add_argument(
        "--slide-width-pt",
        type=float,
        default=None,
        help="幻灯片宽度 (pt)，默认读取 manifest.json 或 960.0",
    )
    parser.add_argument(
        "--export-width",
        type=int,
        default=1920,
        help="导出预览 PNG 的宽度像素 (默认 1920)",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=8.0,
        help="每层等待 SVGEdit 完成的超时秒数 (默认 8.0)",
    )
    parser.add_argument(
        "--strip-canvas-frame",
        action="store_true",
        help="SVGEdit 转换后删除各层组内全画幅透明锚框",
    )
    parser.add_argument(
        "--keep-open",
        action="store_true",
        help="调试模式：完成后保留 PowerPoint 窗口不关闭",
    )
    args = parser.parse_args()

    if args.from_pptx:
        report = export_existing_pptx(
            pptx_path=Path(args.from_pptx).resolve(),
            preview_png=Path(args.preview).resolve(),
            export_width=args.export_width,
            slide_index=args.slide_index,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if not args.layers_dir or not args.out_pptx:
        parser.error("组装模式必须同时提供 --layers-dir 与 --out-pptx（或使用 --from-pptx 进行只读导出）")

    report = assemble_ppt(
        layers_dir=Path(args.layers_dir).resolve(),
        out_pptx=Path(args.out_pptx).resolve(),
        preview_png=Path(args.preview).resolve(),
        slide_width_pt=args.slide_width_pt,
        export_width=args.export_width,
        timeout_sec=args.timeout_sec,
        strip_frame=args.strip_canvas_frame,
        keep_open=args.keep_open,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["unconverted_pictures"]:
        print(
            f"警告：以下图层未能转换为原生形状: {report['unconverted_pictures']}",
            flush=True,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
