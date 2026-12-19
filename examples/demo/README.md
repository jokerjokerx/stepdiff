# 示例：Gearbox 装配体 PR 审阅

一组可复现的合成 STEP 文件，用来演示 `stepdiff compare` 的全部输出形态。全部几何由
OpenCASCADE XCAF 程序化生成（构造方式与 `tests/stepgen.py` 相同，无第三方 CAD 文件；
仓库未单独附带一次性生成脚本，文件已随库提交，可直接复现对比）。

| 文件 | 说明 |
| --- | --- |
| `base.step` | 变更前装配体（根节点 `Gearbox`，4 个实例） |
| `head.step` | 变更后装配体（5 个实例） |
| `.stepdiff.toml` | 本次审阅使用的门禁策略（唯一相对默认值的覆盖是 `allow_added = ["Sensor$"]`） |
| `report.json` | 机器可读完整报告（约 25 KB） |
| `pr_comment.md` | GitHub PR 评论摘要（带 `<!-- stepdiff-report -->` 标记，约 3 KB） |
| `diff_3d.html` | 单文件离线 Three.js 3D 热力图查看器（无需网络，约 0.68 MB） |

示例保留原 v0.1.0 的测量、门禁和顶点数据。只校正 Bracket 的显示矩阵：旧示例中的基线顶点已对齐，渲染时不再叠加同一个对齐变换。

## 场景与预期判定

| 零件 | base → head | 实际结果（`report.json`） |
| --- | --- | --- |
| `Gearbox/Housing` | 不变 | `unchanged`（L1 精确路径），changed/moved/renamed 均为 false |
| `Gearbox/SubAsm/Bracket` | 孔位 `hole_x` 20 → 24 mm（偏移 4 mm），实例世界矩阵不变（原位改形） | `changed`（L1）；超标指标 `obb_dims`、`principal_moments`（非门禁）、`hausdorff`；Hausdorff **2.9674 mm** > 容差 **0.0604 mm** → 门禁阻断。刚体平移/旋转为 0，**不**计 `moved` |
| `Gearbox/SubAsm/Cover` | 整体平移 5 mm | `moved`（L1，几何不变，L3 快路径跳过），`translation_mm = 5.0` |
| `Gearbox/Bolt` → `Gearbox/Pin` | 同形同位置、改名 | `renamed`（L2 刚体不变指纹匹配，cost 0）；位置不变，**不**计 `moved` |
| `Gearbox/Sensor` | 新增 6×6×6 盒体 | `added`，被 `allow_added = ["Sensor$"]` 放行（`allowed=true`、`gated=false`） |

`summary.counts`：`base_instances=4`、`head_instances=5`、`matched=4`（L1 3 / L2 1 / L3 0）、
`unchanged=1`、`changed=1`、`moved=1`、`renamed=1`、`added=1`、`removed=0`。

四个匹配零件恰好分属四种互斥主状态：Housing 未变化、Bracket 几何变更、Cover 位移、
Pin 重命名，因此本例 `unchanged + changed + moved + renamed = 4 = matched`；`added=1`
（Sensor）在 `matched` 之外，把新增列也算入后总列为 5。

> **计数口径与历史修正**：一般而言 `moved` / `renamed` 是可与 `changed` 共存的独立标记
> （一个零件若同时改形并移位，`status` 按 `changed > moved > renamed` 取主状态，而标记
> 计数会重复计），所以某些报告里各标记列之和可能大于 `matched`。本示例在 placement
> 质心漂移修复（审计 F2，见 [`docs/VERIFICATION.md`](../../docs/VERIFICATION.md) §10）
> 之后**不再有这种重叠**：旧版本曾把“原位改孔”的 Bracket 因体积质心漂移误报为
> `moved`（`moved=2`，并错误地与 `changed` 重叠），该假阳性已修复——位移改为在固定的
> 材料参考点（base 局部质心经两侧世界位姿变换）上度量，纯改形不再产生刚体位移。回归由
> `tests/test_audit_regressions.py` 锁定。

## 预期输出

该示例演示的是**变更触发门禁阻断**的典型路径，退出码为 **`2`**（`--allow-fail` 可强制返回 0）。
稳定的关键输出如下（完整终端输出含零件表、产物字节数与耗时，留档于
[`docs/verification/demo_compare_output.txt`](../../docs/verification/demo_compare_output.txt)；
字节数、耗时、`generated_at` 每次运行略有变化，但 counts、匹配级别、Hausdorff 与退出码确定）：

```text
✗ STEP-Diff 门禁未通过 · FAIL  base.step → head.step
  匹配 4 · 未变化 1 · 变更 1 · 位移 1 · 重命名 1 · 新增 1 · 删除 0 · 忽略 0
  …
  新增：Gearbox/Sensor  [允许]

门禁未通过原因（1 项）：
  ✗ surface distance on Bracket (Gearbox/SubAsm/Bracket): Hausdorff 2.9674 mm > tolerance 0.0604 mm (base→head 2.9674, head→base 2.9557)
```

把策略中的 `[gate] hausdorff = false` 或放宽 `[surface] max_hausdorff` 即可得到通过路径
（`status=pass`、退出码 0；Bracket 仍会因非门禁的 OBB / 主惯性矩超差标记为 `changed`）。

## 复现

在本目录下执行（在 PowerShell 中 `$LASTEXITCODE` 为 2）：

```bash
stepdiff compare base.step head.step \
  --policy .stepdiff.toml --json report.json --md pr_comment.md --html diff_3d.html
echo $?   # 2：Hausdorff 门禁未通过
```

或直接用浏览器打开 `diff_3d.html`（单文件离线，可断网）：

- 左侧「零件视图」：默认勾选「仅显示变化或门禁阻断」，可切换「显示全部」、偏差热力图（绿 → 黄 → 红）、
  叠加显示（叠加 / 仅当前 Head / 仅基线 Base）；点击零件行切换聚焦，双击视口适应视图。
- 视口操作：左键旋转、右键或 Shift+左键平移、滚轮缩放。热力图仅对几何变更零件按顶点着色，
  颜色表示该顶点到对侧三角网格表面的精确点—三角形距离（黄色对应容差，红色对应该零件最大偏差）。
- 右侧/下方面板列出汇总、门禁原因、零件明细与 BOM 变化；删除件只在 Base/叠加模式下显示。
