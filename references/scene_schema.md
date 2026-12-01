# `scene.json` 结构规范

`scene.json` 是连接“参考图分析采样”与“分层 SVG 矢量重建”的唯一事实来源（Single Source of Truth）。所有坐标、色值、Z-order 遮挡关系与贝塞尔控制点均在此结构化声明。

---

## 顶层字段

```json
{
  "canvas": { ... },
  "projection": { ... },
  "palette": { ... },
  "base": { ... },
  "buildings": [ ... ],
  "details": { ... },
  "ribbons": [ ... ],
  "nodes": [ ... ],
  "arrows": [ ... ],
  "labels": [ ... ]
}
```

### 1. `canvas`（画布与幻灯片映射）

| 字段 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `width` | int/float | `1280` | SVG 画布逻辑宽度（px） |
| `height` | int/float | `720` | SVG 画布逻辑高度（px） |
| `background` | string | `"#F7F9FC"` | 底图背景 Hex 色值（在 `01_base.svg` 绘制全幅背景 `<rect>`） |
| `slide_width_pt` | float | `960.0` | 目标 PPT 幻灯片宽度（pt，16:9 标准为 `960.0` × `540.0`） |

### 2. `projection`（等轴测投影参数）

| 字段 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `angle_deg` | float | `30.0` | 等轴测 X/Y 轴相对水平线的倾角（度），标准等轴测为 `30.0` |
| `origin` | `[ox, oy]` | `[640, 200]` | 3D 原点 `(u=0, v=0, z=0)` 对应的 2D 画布像素坐标 |
| `scale` | float | `40.0` | 每个 3D 逻辑单位对应的屏幕像素比例 |

**投影公式**：

```text
rad = radians(angle_deg)
sx = ox + (u - v) * cos(rad) * scale
sy = oy + (u + v) * sin(rad) * scale - z * scale
```

- `+u` 方向向**右下**延伸（形成盒体的**右前壁**朝向，法线偏右）。
- `+v` 方向向**左下**延伸（形成盒体的**左前壁**朝向，法线偏左）。
- `+z` 方向**垂直向上**（屏幕 `sy` 减小）。

**画家算法（Painter's Algorithm）Z-order 排序**：

对于具有三维包围 `[u, u+du] × [v, v+dv] × [z, z+dz]` 的体素对象，按以下顺序由远及近绘制：
1. 若存在显式 `z_order`（数值），优先按 `z_order` 升序排列；
2. 否则按中心深度 `(u + du / 2) + (v + dv / 2)` 升序排列，若深度相同再按底面高度 `z` 升序排列。

### 3. `palette`（调色板）

命名 Hex 颜色字典（由 `sample_colors.py sample` 从参考图采样得到）：

```json
"palette": {
  "bg": "#F4F7FB",
  "ground_top": "#E6EDF6",
  "roof_blue": "#DCE7F5",
  "left_blue": "#B5C9E2",
  "right_blue": "#8EAAD0",
  "window_dark": "#4A678C",
  "ribbon_teal": "#2EB8A6"
}
```

其他图层中的所有颜色字段均支持直接写 `#RRGGBB` 或写 `"@palette_key"` 引用调色板。

### 4. `base`（底层：`01_base.svg`）

包含地面板、道路块、网格线或纯 2D 多边形底图：

- `draw_background` (bool, 默认 `true`): 是否绘制全画布 `canvas.background` 矩形。
- `iso_boxes` (list): 等轴测基座盒体列表（字段同建筑简版：`u, v, z, du, dv, dz, roof_color, left_color, right_color, stroke, stroke_width, z_order`）。
- `iso_tiles` (list): 等轴测平铺菱形块列表（`u, v, z, du, dv, fill, fill_opacity, stroke, stroke_width, z_order`）。
- `grid` (object, 可选): 等轴测辅助网格线（`u_range: [u0, u1]`, `v_range: [v0, v1]`, `step`, `z`, `stroke`, `stroke_width`, `stroke_opacity`）。
- `polygons` (list): 纯 2D 多边形列表（`points: [[x, y], ...]`, `fill`, `fill_opacity`, `stroke`, `stroke_width`）。

### 5. `buildings`（建筑层：`02_buildings.svg`）

列表中的每栋建筑生成严格 `1 个 <polygon>/墙面`（顶面、左前壁、右前壁共 3 个 `<polygon>`）以及参数化窗户（严格 `1 个 <polygon>/扇窗`）。

支持两种几何定义方式：
1. **标准 3D 等轴测盒体**：提供 `u, v, z, du, dv, dz`；
2. **轻微透视四边形盒体（`quad_faces`）**：当 AI 参考图存在透视畸变时，直接记录实测四边形角点 `{"roof": [[x,y]x4], "left_wall": [TL,TR,BR,BL], "right_wall": [TL,TR,BR,BL]}`，窗户与面板会自动在对应四边形内执行双线性插值。

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | string | 建筑标识 |
| `u, v, z, du, dv, dz` | float | 3D 最小角点与三轴尺寸（未提供 `quad_faces` 时必填） |
| `quad_faces` | object | 可选 2D 实测面角点，替代 3D 投影 |
| `roof_color` | string | 顶面颜色（Hex 或 `@key`） |
| `left_color` | string | 左前壁颜色 |
| `right_color` | string | 右前壁颜色 |
| `roof_inset` | object | 可选女儿墙内缩框（`ratio`, `fill`, `stroke`, `stroke_width`） |
| `stroke` | string | 可选描边颜色（默认 `"none"`） |
| `stroke_width` | float | 可选描边宽度（默认 `0`） |
| `z_order` | float | 可选显式绘制顺序覆盖 |
| `windows` | object | 可选窗户定义，支持 `left_wall` 与 `right_wall` 两个子对象 |
| `wall_panels` | object | 可选门、装饰槽、面板块列表（按 `[s0, s1, t0, t1]` 比例矩形，支持 `split_mid: true` 绘制双开门中缝） |

`windows.left_wall` / `windows.right_wall` 参数：
- `rows` (int), `cols` (int): 窗户行列数
- `margin_h` (float, 0~0.45) 或独立 `margin_left` / `margin_right`
- `margin_z` (float, 0~0.45) 或独立 `margin_top` / `margin_bottom`
- `gap_h` (float), `gap_z` (float): 同行/同列窗户间隙比例
- `color` (string), `fill_opacity` (float), `stroke` (string), `stroke_width` (float)

### 6. `details`（微细节层：`03_details.svg`）

包含屋顶设备、立式机柜、停机坪、树木基座等小型几何体，以及极少数不规则图标的隔离 `vtracer` 追踪裁剪：

- `iso_boxes` (list): 小型等轴测或 `quad_faces` 盒体（支持 `roof_inset` / `windows` / `wall_panels`，按 Z-order 排序）。
- `iso_cylinders` (list): 立体等轴测圆盘/圆柱（`cx, cy` 或 `iso_pos`, `rx, ry, height_px, top_fill, side_fill, stroke, inner_ring_ratio, top_polygons`），适合停机坪、传感器基座。
- `polygons` (list): 2D 多边形（`points, fill, fill_opacity, stroke, stroke_width`）。
- `ellipses` (list): 2D 椭圆（`cx, cy, rx, ry, fill, stroke`）。
- `traced_crops` (list, 可选): 仅对复杂不规则微元素执行局部裁剪矢量化：
  - `id`: 唯一标识
  - `source_image`: 源位图路径（绝对路径或相对 `scene.json` 的路径）
  - `crop_box`: `[x1, y1, x2, y2]` 原图裁剪框
  - `dest_box`: `[x, y, w, h]` 目标画布放置位置与尺寸
  - `filter_speckle`: int，默认 `8`

### 7. `ribbons`（半透明丝带/轨迹层：支持前后遮挡分层）

**禁止**对半透明渐变轨迹使用位图矢量化。每条丝带生成平滑三次贝塞尔 `<path>`，必须使用显式 `fill-opacity`（或 `stroke-opacity`）。

- `layer` (string, 默认 `"front"`):
  - `"behind_base"` → 输出至 `00b_back_ribbon.svg`（位于背景之上、底板之前，适合绕行在分层平台背后的连线/数据流）。
  - `"behind_buildings"`（或 `"back"`）→ 输出至 `01b_back_ribbon.svg`（位于底板之上、建筑之前，适合绕到楼体背面的航路）。
  - `"front"` → 输出至 `04_ribbon.svg`（位于前景最上方）。
  - **自定义有序图层名**（例如 `"01c_right_rack"`, `"01d_cyan_upper"`, `"02a_tall_rack"`）：`buildings`、`details`、`ribbons`、`nodes` 均支持自定义数字前缀层名，按字典序（`00_` → `01_` → `02_` → `03_` → `04_` → `05_`）输出并写入 `manifest.json`，用于复杂的前后交错遮挡场景。
- `open_edges` (bool, 默认 `false`): 设为 `true` 时，自动将闭合填充丝带拆分为 **1 个无描边半透明填充 `<path>` + 上/下 2 条开放边界 `<path>`**，彻底消除起止端封口黑线！
- `draw_centerline` (bool, 默认 `false`): 自动绘制中线开放路径（可配 `centerline_stroke`, `centerline_width`, `centerline_dasharray`）。

支持四种路径定义方式：
1. **显式 2D 控制点模式**（`bezier_segments`）：`start: [x, y]`, `cubics: [[c1x,c1y,c2x,c2y,ex,ey], ...]`, `closed: bool`
2. **双边界配对模式**（`band_pair`）：`outer` / `inner`（或 `iso_outer` / `iso_inner`）及可选 `centerline`
3. **3D 等轴测航路点模式**（`iso_waypoints`）：`[[u, v, z], ...]`, `tension`, `ribbon_dz` 或 `ribbon_width`
4. **2D 航路点模式**（`points_2d`）：`[[x, y], ...]`, `tension`, `ribbon_dy`（竖直厚度偏移，适合 3D 垂直光带）或 `ribbon_width`（法向带宽偏移）

### 8. `nodes`（轨迹节点：默认 `04_ribbon.svg`，支持 `layer` 同步遮挡分层）

独立于丝带路径生成的 `<circle>` 节点（支持 `layer: "behind_base" / "behind_buildings" / "front"`），确保在 PPT 中可单独选中与编辑。

### 9. `arrows` & `labels`（可选标注层：`05_annotations.svg`）

- `arrows`: 纯几何矢量箭头（`points: [[x,y], ...]`, `stroke`, `stroke_width`, `head_len`, `head_width`），规避 PowerPoint `SVGEdit` 对 `<marker>` 兼容性差的问题。
- `labels`: 矢量文本标签（`pos: [x,y]`, `text`, `color`, `font_size`, `font_family`, `font_weight`, `text_anchor`）。

- `id`: string
- `pos`: `[x, y]`（2D 坐标）或 `iso_pos`: `[u, v, z]`（3D 等轴测坐标，自动投影）
- `r`: float（半径，px）
- `fill`: string（Hex 或 `@key`）
- `fill_opacity`: float（默认 `1.0`）
- `stroke`: string（可选，默认 `"#FFFFFF"`）
- `stroke_width`: float（可选，默认 `2.0`）
