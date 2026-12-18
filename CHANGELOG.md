# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-17

首个公开版本（stepdiff 0.1.0，MIT 许可，Python >= 3.11）。

### Added

- **XCAF 装配 ingest 与单位统一**：读取 STEP 装配层级、实例路径与世界变换；统一到毫米并支持英寸 STEP；共享底层形状按原型缓存，重复实例只计算一次。
- **三级 BOM 对齐**：L1 归一化实例路径精确匹配；L2 刚体不变指纹（体积、排序 OBB 尺寸、排序主惯性矩）匹配重命名 / 移动后的零件；L3 以世界 OBB IoU 兜底匹配并接入表面比较。
- **L1/L2/L3 几何与拓扑指标**：体积、表面积（绝对 + 相对双门限）、OBB 尺寸、主惯性矩、拓扑计数（Face / Edge / Shell / Solid / Vertex），以及位移与重命名标记。
- **双向表面偏差**：Hausdorff / Chamfer / P95 / RMS；基于精确点—三角距离与 BVH（不是 cKDTree 近似），输出逐顶点偏差热力图所需数据。
- **`.stepdiff.toml` 策略与门禁**：`volume` / `surface_area` / `topology` / `hausdorff` / `added` / `removed` / `placement` / `renamed` 门禁开关；绝对 / 相对容差；`allow_added` / `allow_removed` / `ignore_patterns` 正则规则；`stepdiff validate` 校验。
- **CLI**：`stepdiff compare BASE.step HEAD.step --policy .stepdiff.toml --json r.json --md r.md --html r.html`；退出码 `0` 通过 / `2` 门禁失败 / `3` 错误；`--allow-fail` 强制返回 `0`（报告仍如实记录门禁失败）；另有 `stepdiff init` 与 `stepdiff validate`。
- **单边空基线比较**：`python -m stepdiff.reporters.empty_baseline added|removed FILE.step`，用于新增 / 删除文件与空模型比较。
- **三件套报告**：`report.json`（`summary.status`、`summary.counts`、`summary.gate.reasons`、`parts[]` 等）；Markdown（首行 `<!-- stepdiff-report -->` 标记，供 PR 评论 upsert）；单文件离线 HTML 3D 查看器（内嵌 Three.js，绿 → 黄 → 红偏差热力图）。
- **GitHub Actions 工作流模板**：PR 中变更的 STEP 逐一比较（新增 / 删除走空基线），上传 JSON / Markdown / HTML 报告 artifacts，upsert PR 评论，门禁失败时阻断检查。
- **测试与合成 STEP demo**：105 项 pytest 用例；`examples/demo/` 提供合成 Gearbox（4 → 5 个实例）及其报告与离线 3D 查看器。

`examples/demo` 基线行为：`matched=4`（L1=3、L2=1），`unchanged=1`、`changed=1`、`moved=1`、`renamed=1`、`added=1`、`removed=0`。Bracket 为原位改孔（`changed=true`、`moved=false`），Hausdorff `2.9674 mm > tolerance 0.0604 mm` 触发唯一门禁；Cover 位移 5 mm；Pin 重命名且不重叠 moved；Sensor 新增并由 `allow_added` 放行；demo `compare` **按设计返回退出码 2**。

### Known limitations

- **跨 CAD 假阳性未外部验证**：仅在内部合成重导出与英寸单位往返上验证；SolidWorks / NX / Creo / Fusion 等真实跨 CAD 导出的假阳性情况未测试，不应据此宣称跨软件“零误报”。
- **L3 表面对齐为启发式**：对称 / 退化枚举加抽样参考点局部精修，无全局最优证明，可能落入局部极小。
- **实测环境有限**：仅 Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1；Python 3.11、ubuntu-latest / GitHub Actions runner 与真实 GitHub Actions 工作流均未实跑。
- L2 同形歧义、手性签名对无顶点形状退化等更多细节见 `README.md` 与 `docs/VERIFICATION.md`。

[Unreleased]: https://github.com/jokerjokerx/stepdiff/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/jokerjokerx/stepdiff/releases/tag/v0.1.0
