# Windows PowerPoint COM 与 `SVGEdit` 关键坑点及对策

在 Windows 下使用 `pywin32` 自动化将分层 SVG 转换为 PowerPoint 原生可编辑形状时，存在若干与 Office COM 状态和 SVG 解析器相关的隐蔽陷阱。本文件汇总常见坑点及脚本内置的对策。

---

## 1. 多图层对齐飘移（最常见陷阱）

**现象**：`01_base.svg`、`02_buildings.svg`、`04_ribbon.svg` 虽然在 `AddPicture` 时都传入了 `Left=0, Top=0, Width=slide_w, Height=slide_h`，但转换或插入后各图层内容大小和位置对不上。

**根因**：PowerPoint 插入或 `SVGEdit` 拆组时，如果 SVG 画布四周存在大量留白且没有跨越整个 `viewBox` 的可见/锚定元素，某些版本或转换步骤可能依据非空图形的紧凑包围盒（tight bounding box）重新缩放，导致局部图层被撑满整张幻灯片。

**对策**：
1. 所有分层 SVG 必须声明完全一致的 `width`、`height` 和 `viewBox="0 0 W H"`。
2. `generate_layers.py` 在每一层 SVG 的最底层注入一个全画幅定位锚框：
   ```xml
   <rect id="canvas_frame" x="0" y="0" width="1280" height="720" fill="#FFFFFF" fill-opacity="0" stroke="none" />
   ```
   （若特定 Office 版本剥离 `fill-opacity="0"` 节点，可改用 `--frame-opacity 0.004`；在 `assemble_ppt.py` 中也可通过 `--strip-canvas-frame` 在转换完成后清理组内全幅辅助框。）

---

## 2. `ExecuteMso("SVGEdit")` 前置状态与报错

**现象**：调用 `app.CommandBars.ExecuteMso("SVGEdit")` 抛出 `COM Error (-2147467259)` 或无任何反应。

**必要前置条件**（`assemble_ppt.py` 已全部自动满足）：
1. **窗口必须可见**：`app.Visible = True`。隐藏实例下命令栏 Ribbon 控件未激活，`ExecuteMso` 会失败。
2. **视图必须为普通视图**：`app.ActiveWindow.ViewType = 9`（`ppViewNormal`）。
3. **幻灯片与目标图形必须显式选中**：先调用 `slide.Select()`，再调用 `shape.Select()`，并短暂等待 UI 事件循环就绪。
4. **仅对单个 SVG 图片形状调用**：`shape.Type` 应为 `13`（`msoPicture`）或未转换的 SVG 图形对象。

---

## 3. `SVGEdit` 异步完成与状态轮询

**现象**：`ExecuteMso("SVGEdit")` 返回非常快，紧接着立刻操作刚选中的 `shape` 会报错“对象已断开连接”或“找不到成员”。

**根因**：`ExecuteMso("SVGEdit")` 向 PowerPoint UI 队列投递转换命令后异步销毁原 `msoPicture` 形状，并替换为新的 `msoGroup`（`Type=6`）或单个 `msoFreeform`（`Type=5`）。

**对策**：
- 记录转换前幻灯片上的形状引用/名称和总数。
- 调用 `ExecuteMso("SVGEdit")` 后，轮询等待原图片对象失效或新生成的非 `msoPicture` 形状出现（同时泵送少量等待时间），避免硬编码死等或未转换完就继续下一步。
- 若超过超时阈值仍未转换，重选并重试一次 `ExecuteMso("SVGEdit")`，仍失败则打印明确告警。

---

## 4. 半透明与复杂 SVG 特性兼容性

PowerPoint 内置 SVG 解析器对以下特性的支持有限：
- **支持良好**：`<polygon>`、`<path>`（含三次贝塞尔 `C`/`c`）、`<circle>`、`<rect>`、`<line>`、显式 `fill` + `fill-opacity`、`stroke` + `stroke-width` + `stroke-opacity`、`<g transform="...">`。
- **易失效或栅格化**：`<filter>`（高斯模糊/阴影）、复杂 `<linearGradient>` 叠加透明蒙版、`rgba(...)` 字符串（部分版本 Office 忽略 alpha 分量，必须拆成 `fill="#RRGGBB" fill-opacity="0.35"`）、CSS `<style>` 复杂选择器。

---

## 5. COM 进程生命周期与弹窗

- 使用 `win32com.client.DispatchEx("PowerPoint.Application")` 启动独立进程实例，并在 `finally` 中仅关闭本脚本打开的 `Presentation` 再 `app.Quit()`，避免误关用户正在编辑的 PPT。
- 首次在某台机器上对 SVG 执行 `SVGEdit` 时，PowerPoint 可能会短暂显示“将此图片转换为 Microsoft Office 图形对象”或启用提示；如遇到弹窗阻塞，可在交互式窗口确认一次后再重跑脚本。
- 若使用 `vtracer` 处理不规则微细节裁剪，请确认已安装 `vtracer` CLI（`cargo install vtracer` 或官网预编译二进制放入 `PATH`）或 Python 包（`pip install vtracer`）。

---

## 6. 实战校准记录（已在本机验证）

1. **透明全画幅锚框的实测最优值**：将每层底部的 `canvas_frame` `<rect>` 设为 `fill="#FFFFFF" fill-opacity="0.004"`，可确保 PowerPoint `SVGEdit` 转换后保留 `0, 0, SlideWidth, SlideHeight` 边界对象而不被裁切，多图层对齐误差为 0。
2. **半透明开放式丝带的正确拆法**：若仅用单条闭合 `<path>` 同时设置 `fill-opacity` 与 `stroke`，起止端切口会出现多余封口边框线。正确做法是拆为 1 个无描边半透明填充闭合 `<path>` + 上下 2 条开放边界曲线 `<path>`（`fill="none"`），可在 PPT 中保持柔和起止端并支持独立选中调色。
3. **带轻微透视的 AI / 伪等轴测图处理**：当参考图并非单一全局刚性 30° 投影（存在微弱透视或局部斜率偏移）时，应按单栋建筑实测顶面/底面角点，并在各墙面四边形内做双线性参数插值生成窗户与门，而非强行套用全局刚性矩阵。
4. **手动精修后的只读重导出**：用户在 PowerPoint 中手动拖拽调整节点或形状后，使用 `assemble_ppt.py --from-pptx rebuilt.pptx --preview preview.png --export-width 2048` 以只读模式重新导出高清 PNG，再配合 `visual_qa.py` 复核，绝不覆盖用户修改过的 `.pptx`。
