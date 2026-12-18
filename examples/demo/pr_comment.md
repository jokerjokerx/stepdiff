<!-- stepdiff-report -->
## STEP-Diff · CAD-CI 审阅报告 · ❌ FAIL

**结论**：检测到模型变更 · **1 项门禁未通过**

- **Base**：`base.step` · AUTOMOTIVE_DESIGN · MM · sha256 bcc2633660b7
- **Head**：`head.step` · AUTOMOTIVE_DESIGN · MM · sha256 cd1cfbd09965
- **策略**：`.stepdiff.toml` 容差 0.1% 体积 / Hausdorff 0.05 mm 或 0.1% 特征尺寸

| 匹配 | 未变化 | 几何变更 | 位移 | 重命名 | 新增 | 删除 | 忽略 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 1 | 1 | 1 | 1 | 1 | 0 | 0 |

> 计数口径：「位移 / 重命名」是标记计数，可与「几何变更」重叠（同一零件可同时计入）；「未变化 / 几何变更」按零件状态互斥计数，因此各行之和可能大于匹配零件数。

### 门禁未通过原因

- surface distance on Bracket (Gearbox/SubAsm/Bracket): Hausdorff 2.9674 mm > tolerance 0.0604 mm (base→head 2.9674, head→base 2.9557)

### 变更零件

| 零件 | 路径 | 变化 | 匹配 | 超标指标 | 关键数值 |
| --- | --- | --- | --- | --- | --- |
| Bolt → Pin | `Gearbox/Pin` | 重命名 | L2 (1.00) | — | 重命名自 Gearbox/Bolt |
| Bracket | `Gearbox/SubAsm/Bracket` | 几何 | L1 (1.00) | obb_dims, principal_moments, hausdorff | OBB 尺寸超差；主惯性矩超差；Hausdorff 2.9674 mm > 容差 0.0604 mm |
| Cover | `Gearbox/SubAsm/Cover` | 位移 | L1 (1.00) | — | 位移 5.000 mm / 旋转 0.000° |

### BOM 变化

| 类型 | 路径 | 零件 | 策略判定 |
| --- | --- | --- | --- |
| 新增 | `Gearbox/Sensor` | Sensor | ✅ 规则允许 |

### 变更明细

<details><summary><b>Bracket · `Gearbox/SubAsm/Bracket`</b>（L1 匹配）</summary>

| 指标 | 基线 → 当前 | 变化量 | 相对变化 | 容差 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 体积 | 13928.7611 → 13928.7611 | -0.0000 | -0.000% | 13.9288 | ✓ |
| 表面积 | 6031.4159 → 6031.4159 | +0.0000 | +0.000% | 6.0314 | · |
| OBB 尺寸[1] | 60.4090 → 60.2430 | -0.1660 | -0.275% | 0.0604 | ⚠️ 超差（提示） |
| OBB 尺寸[2] | 40.6162 → 40.3654 | -0.2507 | -0.617% | 0.0500 | ⚠️ 超差（提示） |
| OBB 尺寸[3] | 6.0000 → 6.0000 | -0.0000 | -0.000% | 0.0500 | · |
| 主惯性矩[1] | 1946410.4618 → 1946572.2923 | +161.8305 | +0.008% | 1946.5723 | · |
| 主惯性矩[2] | 4310373.8826 → 4341391.6929 | +31017.8104 | +0.720% | 4341.3917 | ⚠️ 超差（提示） |
| 主惯性矩[3] | 6173211.7778 → 6204391.4186 | +31179.6408 | +0.505% | 6204.3914 | ⚠️ 超差（提示） |

表面距离：Hausdorff 2.9674 mm（base→head 2.9674 / head→base 2.9557），Chamfer 0.2461 mm，P95 1.3207 mm，容差 0.0604 mm（5460 个采样点）

</details>

<sub>stepdiff 0.1.0 · 生成于 2026-12-18T05:12:07Z · alignment 1.235 ms / parts 1054.233 ms / total 1055.467 ms · 完整明细见 report.json 与 diff_3d.html</sub>
