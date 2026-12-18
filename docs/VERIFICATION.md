# STEP-Diff 验证报告

本文档由 docs-qa 在代码冻结（2026-12-17，America/Los_Angeles）后整理，所有数字都标注来源：**[实测]** = docs-qa 本机实际运行并落盘日志；**[引用]** = 引用仓库内已有的基准/报告文件；**[转述]** = 引用 lead / 队友在协作消息中报告、未由 docs-qa 重新测得的数字。原始输出见 `docs/verification/`。

## 1. 环境

| 项 | 值 | 来源 |
| --- | --- | --- |
| 操作系统 | Windows 11 专业工作站版 Insider Preview，NT 10.0.26320.0（x64） | 实测查询 |
| Python | 3.14.3，`C:\Python314\python.exe`（64-bit AMD64） | 实测查询 |
| stepdiff | 0.1.0，editable 安装（项目根），控制台脚本 `C:\Users\1\AppData\Roaming\Python\Python314\Scripts\stepdiff.exe` | `pip show stepdiff` / `Test-Path` |
| cadquery-ocp | 8.0.1.1 | 安装/环境记录 |
| numpy / scipy | 2.5.0 / 1.18.1 | 同上 |
| typer / rich | 27.1 / 13.9.4 | `pip show`（实测查询） |
| pytest | 9.2.0 | `pip show` |
| playwright | 1.64.1（浏览器用例可选依赖） | `pip show` |
| anyio | 4.14.1（pytest warning 来源，外部插件） | `pip show` + pytest 输出 |
| 项目根 | `C:\Users\1\.gemini\antigravity\scratch\github-opportunity-research\projects\01-step-diff-cad-ci` | 当前工作区 |
| 日期 | 2026-12-17（报告时间戳为 UTC，如 `2026-12-17T12:04:28Z`） | 实测 |

说明：项目根当前**没有 `.git` 目录**（`Get-ChildItem -Force` 未发现 `.git`），因此 git 相关行为（如 `.gitignore` 生效范围）只能按文件内容判断，见第 8 节。

## 2. 本轮复核使用的命令

```powershell
& "C:\Python314\python.exe" -m pytest -q
& "C:\Python314\python.exe" benchmarks\bench_200_parts.py
& "C:\Python314\python.exe" -m stepdiff compare examples\demo\base.step examples\demo\head.step `
  --policy examples\demo\.stepdiff.toml `
  --json examples\demo\report.json --md examples\demo\pr_comment.md --html examples\demo\diff_3d.html
```

日志文件（均位于 `docs/verification/`，由 docs-qa 落盘）：

| 文件 | 内容 |
| --- | --- |
| `pytest_final.txt` | `pytest -q` 的末尾输出（含 102 passed、warning、stderr 中的 OCP 解析错误行） |
| `bench_200_parts_final.txt` | `benchmarks/bench_200_parts.py` 的完整输出（两个场景的 ingest、compare、timing_ms、gate 原因） |
| `demo_compare_output.txt` | `stepdiff compare` 演示的终端输出（退出码 2） |

`examples/demo/report.json`、`pr_comment.md`、`diff_3d.html` 已用最终代码重新生成（报告 `generated_at = 2026-12-17T12:04:28Z`），内容与 `examples/demo/README.md` 一致。

## 3. pytest 结果

命令：`& "C:\Python314\python.exe" -m pytest -q`（工作目录 = 项目根）。**[实测]** 退出码 0，输出见 `pytest_final.txt`（完整文件共 14 行）：

```text
........................................................................ [ 70%]
..............................                                           [100%]
============================== warnings summary ===============================
..\..\..\..\..\..\AppData\Roaming\Python\Python314\site-packages\anyio\pytest_plugin.py:14
  C:\Users\1\AppData\Roaming\Python\Python314\site-packages\anyio\pytest_plugin.py:14: PytestRemovedIn10Warning: _pytest.python.CallSpec2 has been renamed to CallSpec.
  The CallSpec2 alias will be removed in pytest 10.
  Update imports to use CallSpec instead.
  See https://docs.pytest.org/en/stable/deprecations.html#callspec2-renamed
    from _pytest.python import CallSpec2

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
102 passed, 1 warning in 42.23s
**** ERR StepFile : Undefined Parsing: Line 2: Incorrect syntax: unexpected TYPE, expecting STEP    ****
```

要点：

- **102 passed**，1 个 warning（来自外部 `anyio` 插件对 pytest 10 的弃用提示，非项目代码）；pytest 自身报告的耗时 42.23 s，docs-qa 观测到的进程 wall 约 43.95 s。
- 最后一行 `**** ERR StepFile …` 是 `tests/test_ingest_perf.py`（及解析错误场景）**故意输入坏 STEP** 时 OCP 写到 stderr 的解析器日志；对应测试断言了错误退出码，属于预期噪声，不是失败。有效输入的 quiet 路径另有测试断言 stdout 干净。
- **开发期与冻结后**：surface-opt 收尾期间的一次中途运行只观察到 91 passed（当时 surface-opt 改动尚未全部落地，用例数量未到最终值），早期 `benchmarks/pytest_after.txt` 记录 ingest 优化阶段的 79 passed / 13.17 s；这些都不是最终代码。代码冻结后：lead/surface-opt 侧报告 102 passed / 47.18 s **[转述]**，docs-qa 最终复跑 102 passed / 42.23 s **[实测]**。两次独立运行均无失败用例，差异为机器负载波动。

按测试文件收集数量（与 `pytest --collect-only` 的 102 项对应；因参数化，函数数量与收集数量不同）：

| 测试文件 | 收集数 | 主要覆盖 |
| --- | ---: | --- |
| `tests/test_scenarios.py` | 12 | 12 类合成场景端到端 |
| `tests/test_surface_hardening.py` | 11 | 精确点—三角查询分块/早停与暴力对照、空/退化/单三角网格、查询缓存、变换与采样确定性、矩退化分类、SO(3) 覆盖、cube/cylinder/sphere 对齐、bracket swap 对称、deflection 变更无假阳性 |
| `tests/test_policy.py` | 18 | 6 个测试函数（参数化展开）：默认值、TOML 往返、双门限取大、覆盖与匹配 helper、非法策略、缺失文件 |
| `tests/test_reporters_cli.py` | 16 | JSON/Markdown/HTML 合同、CLI version/退出码/quiet/错误 3、init+validate、empty_baseline（参数化）、工作流 YAML/资产同步、脚本加固、评论 upsert 与门禁 |
| `tests/test_ingest_perf.py` | 10 | Part21 快扫与参考实现一致、字符串/注释处理、canonical hash 与不变性、线性缩放、静默 OCP、CLI 启动不导入 OCP/scipy、quiet stdout |
| `tests/test_part21.py` | 6 | 转义解码、头/schema/单位/实体剖析、告警、Unicode 头、canonical hash 不变性 |
| `tests/test_ingest_xcaf.py` | 5 | 嵌套装配世界变换与共享原型、重名后缀、英寸换算、错误输入、单件/顶层组件 |
| `tests/test_diff_hardening.py` | 5 | 自动后缀重名交换、字面 `#n` 名、镜像手性、表面异常 fail-closed、非门禁指标漂移 changed 不失败 |
| `tests/test_geometry.py` | 13 | OBB/IoU、嵌套、旋转、点—三角最近点、暴力对照、空网格、Rodrigues、带符号置换划分、最远点采样 |
| `tests/test_metrics.py` | 4 | 盒/圆柱/带孔板闭式解、刚体不变性 |
| `tests/test_viewer_browser.py` | 2 | 真浏览器加载、离线无网络、WebGL、过滤与热力图、nochange/empty 页面；无浏览器可 skip |
| **合计** | **102** | |

## 4. 12 类合成测试与 `tests` 文件映射

12 类场景全部定义在 `tests/test_scenarios.py`；合成 STEP 夹具由 `tests/stepgen.py` 生成（OCP 建模 + `Node` 装配树 + `emit_step` 写文件），共享夹具/策略辅助在 `tests/conftest.py`。下表“场景”编号与测试函数一一对应（函数名均以 `test_` 开头，后跟场景描述）：

| # | 合成场景 | 预期真值 | `tests/test_scenarios.py` 中的测试 | 支撑测试（其他文件） |
| ---: | --- | --- | --- | --- |
| 01 | 相同模型重导出（普通单位） | 零假阳性：无门禁失败、无 `changed`，相同零件走 identical 快路径 | `test_01_identical_reimport_has_zero_false_positives` | `test_diff_hardening.py`、`test_ingest_xcaf.py` |
| 02 | 零件整体平移 | 平移被识别（`moved`），刚体不变量不变，不误判几何变化 | `test_02_translation_only_is_not_a_geometry_change` | `test_geometry.py`、`test_metrics.py` |
| 03 | 零件整体旋转 | 旋转下刚体不变量不变，不误判几何变化 | `test_03_rotation_only_is_rigid_invariant` | `test_metrics.py`、`test_surface_hardening.py` |
| 04 | 圆角半径改动 | 体积与表面积超差；体积门禁触发失败 | `test_04_fillet_radius_tweak_fails_volume_and_surface` | `test_metrics.py`、`test_surface_hardening.py` |
| 05 | 孔位置偏移 | 体积不变（在容差内），表面 Hausdorff 超差导致失败 | `test_05_hole_position_offset_keeps_volume_but_fails_surface` | `test_surface_hardening.py`、`test_diff_hardening.py` |
| 06 | 孔半径改变 | 体积与 Hausdorff 均失败 | `test_06_hole_radius_change_fails_volume_and_hausdorff` | `test_metrics.py`、`test_surface_hardening.py` |
| 07 | 厚度微小漂移（容差内） | 所有门禁通过（`pass`） | `test_07_thickness_micro_drift_within_tolerance_passes` | `test_policy.py` |
| 08 | 新增零件 | 默认失败；配置 `allow_added` 允许后通过 | `test_08_added_part_fails_then_allow_rule_passes` | `test_policy.py`、`test_reporters_cli.py`（empty_baseline） |
| 09 | 删除零件 | 默认失败；配置 `allow_removed` 允许后通过 | `test_09_removed_part_fails_then_allow_rule_passes` | `test_policy.py`、`test_reporters_cli.py`（empty_baseline） |
| 10 | 改名 + 平移零件 | 经 L2 刚体不变指纹匹配；`renamed` / `moved` 标记正确，不误报几何变化 | `test_10_renamed_and_moved_part_matches_by_l2_fingerprint` | `test_diff_hardening.py`、`test_geometry.py` |
| 11 | 英寸单位重导出 | 单位换算后零假阳性 | `test_11_reexport_in_inch_units_has_zero_false_positives` | `test_ingest_xcaf.py`、`test_part21.py` |
| 12 | 改名 + 大几何改动（OBB 仍部分重叠） | 经 L3 OBB IoU 匹配；几何变更门禁失败 | `test_12_rename_with_large_geometry_change_matches_by_l3_obb_iou` | `test_geometry.py`（OBB/IoU）、`test_diff_hardening.py` |

场景之外，硬性行为由下列测试固定：自动后缀重名、字面 `#n` 名称、镜像手性不误跳快路径、表面异常 fail-closed、非门禁漂移 `changed` 但不失败（`test_diff_hardening.py`）；精确查询、退化/对称对齐、缓存与交换对称（`test_surface_hardening.py`）；解析与哈希（`test_part21.py`、`test_ingest_perf.py`）；装配展开（`test_ingest_xcaf.py`）；策略与报告/CLI/工作流（`test_policy.py`、`test_reporters_cli.py`）。

## 5. 基准摘要与性能目标对照

基准脚本 `benchmarks/bench_200_parts.py` **[引用 + 实测]**：夹具为 200 实例（10 模块 × 每模块 20 零件：10 Bracket + 10 Plate，20 个唯一原型），3 个 STEP 文件各约 0.52 MB（每文件 10,610 实体，脚本输出生成耗时 0.57 s）；场景 A 为“identical re-export”（base/head 数值一致），场景 B 为“one prototype changed”（移动一个原型上孔 8 mm，影响 10 个实例，L3 每原型对只计算一次）。脚本自身用 `time.perf_counter` 计 `ingest + compare`，预算检查 `5.00s`。

**最终代码实测（`docs/verification/bench_200_parts_final.txt`）**：

```text
=== identical re-export ===
instances base=200 head=200 prototypes base=20 head=20
ingest base 0.61s + head 0.54s, compare 0.12s, total 1.27s  (spec budget 5.00s)
status=pass counts={"base_instances":200,"head_instances":200,"ignored_base":0,"ignored_head":0,"matched":200,"l1_matches":200,"l2_matches":0,"l3_matches":0,"unchanged":200,"changed":0,"moved":0,"renamed":0,"added":0,"removed":0} gate_failed=0
engine timing_ms={"alignment": 15.919, "parts": 97.407, "total": 113.326}

=== one prototype changed (10 instances) ===
instances base=200 head=200 prototypes base=20 head=20
ingest base 0.51s + head 0.61s, compare 1.02s, total 2.13s  (spec budget 5.00s)
status=fail counts={...,"matched":200,"l1_matches":200,...,"unchanged":190,"changed":10,"moved":10,"renamed":0,"added":0,"removed":0} gate_failed=10
engine timing_ms={"alignment": 12.693, "parts": 995.397, "total": 1008.091}
first gate reason: surface distance on Bracket (TopAsm/Module_00/Bracket#1): Hausdorff 4.6417 mm > tolerance 0.0806 mm (base→head 3.9324, head→base 4.6417)
```

（上面第二段 counts 为节选省略；完整原始行见日志文件。）这次运行的进程 wall 约 6.34 s（含 Python/OCP 导入、夹具生成等脚本外开销）；两个场景脚本内合计分别 1.27 s 与 2.13 s。**[转述]** surface-opt 侧报告：identical 0.55 + 0.52 + compare 0.11 = 1.19 s；one changed 0.97 s compare、总 2.07 s（旧总耗时约 2.6–3.2 s）；单原型对齐约 0.73–0.78 s。

历史文件（**不代表最终代码**）：`benchmarks/baseline_bench.txt`（L3 精修与 ingest 优化前）与 `benchmarks/after_bench.txt`（ingest 优化后、surface-opt 之前）：

| 场景/阶段 | ingest base | ingest head | compare | 总计 |
| --- | ---: | ---: | ---: | ---: |
| identical · baseline_bench.txt **[引用]** | 1.27 s | 1.20 s | 0.07 s | 2.55 s |
| identical · after_bench.txt **[引用]** | 0.44 s | 0.47 s | 0.05 s | 0.96 s |
| identical · 最终（本机实测）**[实测]** | 0.61 s | 0.54 s | 0.12 s | 1.27 s |
| identical · 最终（surface-opt 侧）**[转述]** | 0.55 s | 0.52 s | 0.11 s | 1.19 s |
| one changed · baseline_bench.txt **[引用]** | 1.19 s | 1.24 s | 0.73 s | 3.16 s |
| one changed · after_bench.txt **[引用]** | 0.37 s | 0.43 s | 0.58 s | 1.39 s |
| one changed · 最终（本机实测）**[实测]** | 0.51 s | 0.61 s | 1.02 s | 2.13 s |
| one changed · 最终（surface-opt 侧）**[转述]** | — | — | 0.97 s | 2.07 s |

**性能目标对照**：

| 目标 | 证据 | 结论 |
| --- | --- | --- |
| 支持 ≤ 200 零件装配 | 200 实例夹具（10×20）运行成功、正确匹配 200/200 | 在 200 实例上限内已验证；>200 未测 |
| 单次比较 < 5 s | 最终实测 1.27 s / 2.13 s；转述 1.19 s / 2.07 s；脚本自带 5.00 s 预算检查通过 | 本机满足；仅单机单次运行 |
| 重导出 0 假阳性（自动化测试） | 场景 01、11 通过；identical 基准 0 门禁失败、200 全部 unchanged | 自动化层面通过；**仅 OCP 重导出与英寸往返**，未在 SolidWorks/NX/Creo/Fusion 实测 |
| 旧版对比 | ingest 优化后 compare 0.58 s（one changed）→ 最终 1.02 s（surface-opt 报告旧基线约 0.64 s） | 单原型 L3 变慢（对称/退化枚举 + 精确点—面精修），整装配总耗时仍低于 5 s；identical 快路径不受影响 |

## 6. 浏览器证据

`tests/test_viewer_browser.py` 在 Playwright + 本机自动发现的 Chrome/Edge（带 WebGL，SwiftShader 参数，CLI `STEPDIFF_BROWSER` 可覆盖可执行路径）中加载生成的 `diff_3d.html`。**[实测]** 最终两轮 pytest 均实际执行该 2 个用例（非 skip），截图位于 `tests/evidence/viewer/`（文件存在性、大小已核对）：

| 文件 | 大小 | 对应页面/操作 |
| --- | ---: | --- |
| `01_overview.png` | 217,830 B | 演示报告默认打开：叠加视图、默认勾选“仅显示变化零件”、标题与计数 |
| `02_selected_bracket.png` | 259,991 B | 选中并隔离 `Gearbox/SubAsm/Bracket`，显示偏差热力图（绿→黄→红）与零件信息 |
| `03_head_only.png` | 215,472 B | 叠加模式切换为“仅当前 (Head)” |
| `04_base_only.png` | 215,874 B | 叠加模式切换为“仅基准 (Base)” |
| `05_all_parts.png` | 223,722 B | 取消“仅显示变化零件”，显示全部零件（含未变化件） |
| `06_nochange.png` | 133,067 B | 无变化报告：自动取消仅变化过滤，提示未检测到零件级变化 |
| `07_empty_scene.png` | 106,243 B | 空场景（无零件）：不渲染几何，仅提示文字 |

测试断言包括：通过 `viewer.state` 检查 `onlyChanged`/`heat`/`overlayMode`/`selected`，`viewer.records()` 检查 visible/transparent/opacity/vertexCount/firstColor/colorSpread，`viewer.orbit()` 检查视角变化，`viewer.snapshot()` 检查画布尺寸、非背景像素覆盖率、包围盒、平均色与 `contextLost=false`；并隔离网络断言**没有 http(s) 请求**（Three.js 内嵌、数据内联），无差异页自动关闭仅变化过滤、空场景无可见记录。具体浏览器名称/版本未写入日志（自动发现，本机安装的 Chrome/Edge 或 ms-playwright 缓存 Chromium 均可）；在默认无浏览器的 CI 环境该用例会自动 skip。

## 7. Demo 预期输出（基于 `examples/demo/report.json`）

命令与退出码：执行 `stepdiff compare examples/demo/base.step examples/demo/head.step --policy examples/demo/.stepdiff.toml --json ... --md ... --html ...` 返回 **2**（门禁未通过）。终端摘要（`docs/verification/demo_compare_output.txt` 摘录，PowerShell 下为彩色输出）：

```text
✗ STEP-Diff 门禁未通过 · FAIL  base.step → head.step
  匹配 4 · 未变化 1 · 变更 1 · 位移 1 · 重命名 1 · 新增 1 · 删除 0 · 忽略 0
  耗时 1123.0 ms（对齐 0.8 ms / 零件 1122.2 ms）
零件     路径                    变化         匹配  超标指标
Pin      Gearbox/Pin             重命名       L2    —
Bracket  Gearbox/SubAsm/Bracket  几何  L1    obb_dims, principal_moments, hausdorff
Cover    Gearbox/SubAsm/Cover    位移         L1    —
  新增：Gearbox/Sensor  [允许]

门禁未通过原因（1 项）：
  ✗ surface distance on Bracket (Gearbox/SubAsm/Bracket): Hausdorff 2.9674 mm > tolerance 0.0604 mm (base→head 2.9674, head→base 2.9557)
  ✓ JSON: examples\demo\report.json
  ✓ Markdown: examples\demo\pr_comment.md
  ✓ HTML: examples\demo\diff_3d.html
  总耗时约 1.0–1.3 s（产物字节数与耗时随机器负载 / 重新生成略有变化；确定性 counts、Hausdorff 与退出码不变，完整留档见 docs/verification/demo_compare_output.txt）
```

报告事实（均来自当前 `examples/demo/report.json`，lead 审计修复后已重新生成；`generated_at` 为每次生成的时间戳，随重生成变化），schema 1.0，tool `stepdiff 0.1.0`）：

- `summary.status = fail`、`has_changes = true`、`summary.gate.failed = true`、`failed_count = 1`。
- `summary.counts`：`base_instances 4`、`head_instances 5`、`ignored_base 0`、`ignored_head 0`、`matched 4`、`l1_matches 3`、`l2_matches 1`、`l3_matches 0`、`unchanged 1`、`changed 1`、`moved 1`、`renamed 1`、`added 1`、`removed 0`。F2 修复后四个匹配零件分属四种互斥主状态（Housing unchanged / Bracket changed / Cover moved / Pin renamed），不再有 changed 与 moved 的假重叠，`moved=1` 仅为整体平移 5 mm 的 Cover。旧版 `moved=2` 是把“原位改孔”的 Bracket 体积质心漂移误报为刚体位移所致（根因与修复见 §10 F2）。
- `alignment_passes`：L1（`same normalized instance path`）匹配 3，余 base 1 / head 2；L2（`rigid-invariant fingerprint: volume + sorted OBB extents + sorted principal moments`）匹配 1，余 base 0 / head 1；L3（`oriented-bounding-box IoU >= 0.2`）匹配 0，余 head 1（Sensor）。
- 唯一门禁原因：`surface distance on Bracket (Gearbox/SubAsm/Bracket): Hausdorff 2.9674 mm > tolerance 0.0604 mm (base→head 2.9674, head→base 2.9557)`。

| 零件 | 基线 → 当前 | 匹配 | `status` / 标记 | 关键数值 | 门禁 |
| --- | --- | --- | --- | --- | --- |
| `Gearbox/Housing` | 同一路径 | L1 | `unchanged`；changed/moved/renamed 均 false | 表面快路径 `identical=true`（未重算） | 无 |
| `Gearbox/SubAsm/Bracket` | 同一路径 | L1 | `changed=true`、`moved=false`；`status=changed` | 体积 13928.7611→13928.7611（容差 13.9288，未超）；表面积 6031.4159→6031.4159（未门禁）；OBB[1] 60.4090→60.2430（Δ −0.1660 > 容差 0.0604，超）、OBB[2] 40.6162→40.3654（Δ −0.2507 > 0.05，超）、OBB[3] 6.0 不变；主惯性矩[2]、[3] 超差（提示性）；刚体平移 0.000 mm（原位改形、实例世界矩阵不变；F2 后不再因体积质心漂移报位移）、旋转 0°；表面 Hausdorff 2.967381（双向 2.967381 / 2.955678）> 容差 0.060409，Chamfer 0.246071，P95 1.320704，RMS 0.567273，`sample_points=5460`，`computed=true`；`exceeded_metrics = [obb_dims, principal_moments, hausdorff]` | **唯一失败**（Hausdorff，门禁开启）；非门禁 OBB / 主惯性矩超差使其 `changed`，但本身不产生门禁原因 |
| `Gearbox/SubAsm/Cover` | 同一路径 | L1 | `moved=true`；`status=moved` | 位移 5.000 mm / 旋转 0.000°，几何数值相同（快路径 identical） | 无（`gate.placement=false`） |
| `Gearbox/Bolt` → `Gearbox/Pin` | 改名，同原型 `p1:1:6` | L2（cost 0，`match_confidence=1.0`，三通道归一化偏差均为 0） | `renamed=true`；`status=renamed` | 几何、拓扑、位移无变化；表面快路径 identical | 无（`gate.renamed=false`） |
| 新增 `Gearbox/Sensor` | — | 进入 `added` | `allowed=true`、`gated=false` | 体积 216、表面积 216、OBB 6×6×6、质心世界 [73, 43, 3]、拓扑 faces 6 / edges 12 / shells 1 / solids 1 / vertices 8 | 无（被 `allow_added = ["Sensor$"]` 允许） |

`policy` 快照：`source = examples\demo\.stepdiff.toml`；`gate.hausdorff=true`、`gate.volume=true`、`gate.topology=true`、`gate.added=true`、`gate.removed=true`；`surface_area/placement/renamed=false`；`allow_added=["Sensor$"]`；其余采用默认值（`surface.max_hausdorff=0.05`、`rel=0.001`、`deflection=0.02`、`angular_deflection=0.25`、`sample_points=2500`、`heatmap_vertices=5000`、`matching.iou_min=0.2` 等）。`summary.timing_ms` 随运行变化（docs-qa 冻结运行为 alignment 0.824 / parts 1122.169 / total 1122.992 ms；lead 审计修复后重生成约 total 1.0–1.2 s）。报告文件约 25 KB、Markdown 约 3 KB、HTML 约 0.68 MB（字节数随运行与模板微调变化）；HTML 与 JSON 由同一份 `DiffResult` 生成。

**可复现性说明**：`generated_at`、耗时、终端色彩/换行、JSON 中毫秒数字会随每次运行和机器负载变化，报告字节数也可能略有出入；`counts`、匹配级别、`status` 与门禁原因/Hausdorff 数值来自确定性采样与对齐（固定种子），在相同代码和策略下应保持一致。若希望获得 `pass`，可调高 `[surface].max_hausdorff` 或关闭 `gate.hausdorff`，此时 Bracket 仍会因非门禁指标超差标记为 `changed`，但 `status` 变为 `pass`、退出码 0（由 `tests/test_diff_hardening.py` 对同类行为做了断言）。

## 8. 未验证项、局限与待 lead 处理的问题

**未验证 / 未覆盖**（如实声明）：

1. **真实 GitHub Actions 未实跑**：`.github/workflows/stepdiff.yml` 与 `src/stepdiff/assets/stepdiff.yml` 字节一致（sha256 `D9B52EA0…C328D6` 实测核对），YAML 解析与脚本加固/评论 upsert/门禁逻辑由静态测试断言；但没有在 GitHub runner 上运行过，`actions/checkout@v5`、`actions/setup-python@v6`、`actions/upload-artifact@v4`、`actions/github-script@v8` 的真实行为、fork PR 只读 token 下的 `core.warning` 行为、65000 字符截断与 GitHub 实际限制的互动均未实测。
2. **平台**：只在 Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1 验证；工作流目标环境 `ubuntu-latest` + Python 3.11 未实跑。`requires-python >= 3.11` 的声明来自 `pyproject.toml`，未在 3.11/3.12/3.13 上测试。
3. **跨 CAD 软件假阳性**：0 假阳性仅由 OCP 重导出（场景 01）、英寸往返（场景 11）与 200 零件 identical 基准验证；SolidWorks / NX / Creo / Fusion 等真实导出文件未获取、未测试，`ENGINEERING_SPEC.md` 中的相关表述是目标而非实测结论。
4. **L3 对齐无全局最优证明**：对称/退化枚举 + 抽样参考点 L∞ 坐标下降是启发式，存在局部极小；停止步长 0.005° / 0.001 mm；`canonical pair key` 对度量完全相等 pair 保持输入顺序；单原型 L3 较旧实现慢（compare 0.97–1.02 s vs 旧约 0.58–0.64 s）——这是已知取舍，200 零件总耗时仍 < 5 s。
5. **L2 同形歧义**：同体积/OBB/主惯性矩的不同形状在 L2 不可区分，依赖全局指派与并列破平；`l2.cost/channels` 只能说明刚体不变量一致。
6. **手性签名退化**：无顶点/无轴线/零特征尺寸形状手性签名为 `None`，快路径禁用并回退 L3（不误判、但更慢）。
7. **浏览器依赖**：`test_viewer_browser.py` 需要 Playwright 与带 WebGL 的浏览器；本机实测通过，但浏览器名/版本未记入日志，其他浏览器/无头环境可能 skip；未把 `playwright` 加入 `pyproject.toml` test extras。
8. **规模与输入**：未测试 >200 零件、超大 STEP（HTML 体积与浏览器内存）或畸形装配的其他变体；解析警告与未知单位回退依赖 OCP 默认，未做跨文件系统级的单位矩阵处理验证。
9. **`[tolerances.centroid]` 当前未被 diff 引擎使用**（只在策略中解析/校验，测试未断言其门禁效果）；`obb_dims` / `principal_moments` 恒为非门禁，只标记 `changed` / `exceeded_metrics`。若期望它们可门禁，需要代码（非文档）改动。
10. **`ENGINEERING_SPEC.md` 已滞后**：仍写着 L1 指标含“质心/包围盒”、表面距离用 `scipy.spatial.cKDTree`、跨 CAD 软件 0 假阳性、红/绿热力图、旧测试/阶段描述；与最终代码（无质心指标、BVH + 精确点—三角距离、绿→黄→红、三级 BBox 对齐）不一致。本轮按任务边界未改该文件，已在 README 中标注其“以 README/代码为准”。

**待 lead 处理的仓库/交付问题（均已处理）**：

- **`.gitignore` 曾忽略演示产物 — lead 已修复**：项目根 `.gitignore` 末尾新增 `!examples/demo/report.json`、`!examples/demo/pr_comment.md`、`!examples/demo/diff_3d.html` 三条例外（其余位置的同名输出仍被忽略）。在临时 git 仓库中实测：`git status --porcelain -uall` 将 `examples/demo/` 三件产物列为未跟踪待提交文件，而 `other/report.json`、`other/diff_3d.html` 等仍被忽略；验证用临时仓库已删除，本项目本身仍不包含 `.git`。
- 仓库尚无 `.git`：无法提供 commit 历史或 `git status` 证据；本次验证只依据工作区文件。
- 演示 STEP 来源 — lead 已确认：`base.step` / `head.step` 由 lead 在合成演示构建时调用 `tests/stepgen.py` 的 XCAF 写入器（`Node` / `emit_step` / `make_*` / `loc_translate`，根节点 `Gearbox`）程序化生成；仓库未单独附带该一次性生成脚本，已提交的 STEP 文件可直接用于复现对比。`examples/demo/README.md` 已同步更新为与实际 `report.json` 一致的预期输出。

## 9. 数据来源对照（速查）

| 文档中的数字 | 来源 |
| --- | --- |
| 102 passed / 1 warning / 42.23 s、退出码 0、pytest 日志与 stderr 行 | **[实测]** `docs/verification/pytest_final.txt` |
| 102 passed / 47.18 s | **[转述]** lead 消息（surface-opt 侧） |
| 91 passed（收尾中途）、79 passed / 13.17 s（早期） | 开发期观察 / `benchmarks/pytest_after.txt` **[引用]** |
| 200 零件基准 1.27 s / 2.13 s、fixture 3 文件 0.52 MB、timing_ms 113.326 / 1008.091 | **[实测]** `docs/verification/bench_200_parts_final.txt` |
| 200 零件基准 1.19 s / 2.07 s、0.73–0.78 s 对齐、旧 0.64 s / 2.6–3.2 s | **[转述]** lead 消息 |
| baseline 2.55 s / 3.16 s、after_ingest 0.96 s / 1.39 s | **[引用]** `benchmarks/baseline_bench.txt`、`benchmarks/after_bench.txt` |
| 测试数量按文件分布、12 场景名、测试函数清单 | `pytest --collect-only` **[实测]** + 测试源码 |
| 演示 counts、status、退出码 2、Hausdorff 2.9674 / 容差 0.0604、门禁原因、timing | **[实测]** `examples/demo/report.json` 与 `docs/verification/demo_compare_output.txt` |
| 7 张截图存在与字节大小、浏览器用例通过 | **[实测]** 文件列表 + pytest 输出（用例通过） |
| policy 默认值、工作流步骤与版本 | 源码 `policy/config.py`、`assets/stepdiff.yml` + 静态测试 |

## 10. 晚间三方独立审计与 lead 修复（2026-12-17）

用户要求拉三名与实现团队无关的第三方审计员做独立审查 + 冒烟测试。三名全新只读子代理并行：`audit-core`（diff / engine / alignment / geometry 对抗性审查）、`audit-smoke`（黑盒端到端 + 唯一跑全量 pytest）、`audit-docs`（reporters / CI / 文档 / 打包）；约束为只读审计、临时文件只能写 `%TEMP%`、发现 bug 只复现不修源码。lead 汇总后自行修复并回归。

### 10.1 三方结论

- **audit-smoke：✅ 可交付。** 独立全量 `102 passed / 0 failed / 0 skipped / 1 warning`（49.15 s，exit 0）。CLI 退出码 0/2/3、`--allow-fail`（码 0 但报告仍 fail）、`--quiet`（静默且三文件照写）、`init` / `validate`、失败 E2E（exit 2、Hausdorff 2.9674 > 0.0604、Sensor 放行、Bolt→Pin L2、Cover moved、Housing unchanged）、通过路径、四类错误输入、`empty_baseline added/removed` 与 0/2/3、单文件离线 HTML、PR marker 全部与文档相符。**4 条非阻断建议**：S1 exit 2 语义重载（门禁失败 / 用法错误）与门禁重载 UX；S2 无参 `validate` 校验内置默认而非 cwd `.stepdiff.toml` 的 UX；S3 `init --no-workflow` 提示文案；S4 PR/MD 页脚硬编码 `diff_3d.html`（即使 `--html` 用了别的输出名）。处置：均为建议级、无门禁绕过或数据错误；S1/S2/S3 属已记录的有意行为 / UX，S4 记为已知小瑕疵（后续把实际 html 输出名传入 markdown 渲染）；本轮硬化不改动 CLI / 报告函数签名，以免在全绿套件上引入额外 churn。产物在 `%TEMP%\audit-smoke\`。
- **audit-docs：有条件可交付。** 独立复算：两份 workflow yml 字节一致（sha256 `D9B52EA0442FEBED43C4C0ADFD554E22893CB8767A3A581E1B2379CE26C328D6`，14391 B）、三份 md 相对链接全通、恶意零件名（`</script><img onerror=...>`）端到端被转义为 inert 数据（无活 payload、JSON 往返相等）、report.json 九键、版本四处一致 0.1.0、`.gitignore` 三条例外有效。发现 F1（重要，demo 文档 Pin 归因矛盾）+ F2–F6（次要 / 建议），见 10.2。
- **audit-core：F1–F5。** L2 同形 / added-removed 语义、placement 质心漂移（与 docs F2 同一真 bug）、退化 OBB、手性签名 fail-open、单位缩放元数据；处置见 10.2 / 10.3。

### 10.2 发现与 lead 处置

- **F2 placement 质心漂移（audit-core F2 = audit-docs F2，最重要的真 bug）— 已修。** 旧 `engine.py::_placement_delta` 用两版本**世界质心**欧氏距离当平移、旋转却用 `world_rotation`，参考源不一致；原位改孔（`hole_x` 20→24/28、实例世界矩阵不变）使体积质心漂移 0.135–0.224 mm 被误报 `moved`，开启 `gate.placement` 时可造成假阳性门禁。修复：改用固定材料参考点 `c_ref = base 原型局部质心`，`p_base = R_b·c_ref + t_b`、`p_head = R_h·c_ref + t_h`，`translation_mm = ‖p_head − p_base‖`，相对旋转 `R_rel = R_bᵀ R_h`；纯改形平移为 0，真移动 / 旋转 / 换位数值不变。回归 `tests/test_audit_regressions.py::test_inplace_feature_edit_is_not_a_rigid_move` 与 `::test_genuine_rigid_translation_still_reports_moved`；`tests/test_viewer_browser.py:279` 旧断言“几何 + 位移”编码了该假阳性，改为 Bracket 行仅“几何 / 不含位移”，并新增 `movedRowBadge` 断言真移动件 Moved 仍显示“位移”。
- **F4 手性签名 fail-open — 已修。** `engine.py::_vertex_chirality_signature` 对零顶点（`count==0`）旧返回有限 `0.0`（fail-open，可被 identical fast path 信任）；改为返回 `None`（fail-close，跳过 fast path、回退完整 L3 表面比较）。无 shape / 坏轴 / 零模 / 零特征尺寸本就返回 `None`。回归 `test_chirality_signature_none_for_vertexless_shape`（合法空 `TopoDS_Compound`）。
- **F5 单位缩放元数据 — 已修。** `ingest/part21.py::_si_unit` 的 `_PREFIX_FACTORS` 是 SI 米制前缀，而 `length_unit_scale_mm` 全链（默认 / 空模型 / 无单位回退）是 mm 系数；仅 SI 检测路径泄漏米制（mm 文件报 0.001、inch 链报 0.0254）。出口 `×1000` 转毫米（现 mm=1.0、inch=25.4）。纯元数据字段，OCP 几何换算本就正确（真英寸件读回 vol=25.4³、与 mm 件 compare exit 0）。同步 3 处断言：`tests/test_part21.py:68`、`tests/test_ingest_xcaf.py:108`、`tests/test_scenarios.py:379`。
- **docs F1 demo Pin 重叠文档矛盾 — 已修。** `examples/demo/README.md:28` 旧称“Pin 同时计入 moved 与 renamed”，实际 Pin `moved=false / trans=0`（纯 renamed）；旧版真正的 moved+changed 重叠是 Bracket 质心漂移（F2）。随 F2 修复 `moved` 2→1 与 demo 重生成，`examples/demo/README.md`、主 `README.md`、本文件 §7 全部改为修复后真相：四个匹配件分属 unchanged / changed / moved / renamed，无重叠；`added=1`（Sensor）在 `matched` 之外。
- **docs F3 viewer 图例双重转义 — 已修。** `reporters/assets/viewer_template.html:643` `$('legCap').textContent = ... + esc(e.name)` 双重转义（`textContent` 不解析实体，特殊字符零件名显示成字面 `&amp;`；仅外观、非 XSS；`:638` HUD 用 `innerHTML + esc()` 正确）。移除该 `textContent` 汇点的 `esc()`（`textContent` 本身 XSS-safe）并加注释；demo HTML 随之重生成。
- **docs F6 demo toml 注释矛盾 — 已修。** `examples/demo/.stepdiff.toml:2` 旧注释 “All values below are the built-in defaults” 与 `allow_added = ["Sensor$"]`（内置默认 `[]`）矛盾；改为说明这是唯一 demo 例外、其余键删除即回默认。
- **core F1 L2 同形 / added-removed→moved+renamed — 记录为有意设计，不改算法。** 删旧实例并在另一位置以新路径 / 名称新增同形件时，L2 按几何身份配成 moved+renamed、added/removed=0；默认 `gate.renamed=false`、`gate.placement=false` 时不因此失败（但 `has_changes=true`，位移 / 改名 / 表面标记仍计算）。同形件在几何上无法区分“移动 + 改名”与“删旧 + 增新”；`1e-3 × _proximity_cost` 仅作确定性破平、不是距离 cutoff（加硬半径会误杀合法大位移移动）。严格 BOM / 路径身份靠 `gate.renamed` / `gate.placement` 或 `allow_added` / `allow_removed` / `ignore_patterns`。已在 `alignment.py::_match_l2` 加设计 docstring、主 README（L2 已知限制 + 计数口径）与本文件 §8 / §10 记录。
- **core F3 退化 / 对称 OBB — 记录为已知限制，不修算法。** `ingest/metrics.py` 的 `_inertia_frame`（eigh）无简并检测、`_projected_bbox` 把形状旋到任意主轴后用 `BRepBndLib` AABB 当 OBB；三轴主惯性矩简并时（正立方体 / 球 / 正圆柱等）投影 OBB 可能大于真实最小包围盒（审计复现：25.4 mm 立方体约 37.8 / 36.4 / 34.1 mm，真最小 OBB 为 25.4³），非简并一般零件正确。OBB 尺寸与主惯性矩恒为非门禁提示指标，且快路径在签名 / 矩简并时回退完整 L3（失败方向是多算，不会错误放行），无错误门禁退出。主 README 已知限制与 §8 记录；后续可加简并检测稳定主轴或改用 OCCT `BRepBndLib.AddOBB` 最小包围盒。
- **docs F4（无独立测试 CI）/ docs F5（Enforce 末步统一 exit 2）/ smoke S1–S4 — 接受为 backlog / 外观项，本轮不改。** F4：随库 workflow 是 CAD 门禁（`paths` 仅 `**/*.step/.stp`、`.stepdiff.toml`、workflow 本身），代码-only PR 不触发、也无独立 test workflow；这是产品定位，真实 GHA 未实跑已在主 README 与 §8 透明声明。F5：Enforce gate 步 `if: always() && status!=0` 一律 `exit 2`，工具错误（status=3）末步显示 2 而非 3，但 compare 步自身已留 exit 3 / `status=3` / `::error::stepdiff failed … (exit 3)`，job 仍失败、无门禁绕过；纯可观测性外观，后续可在 enforce 步按 status 传播 3。S1–S4 见 10.1，均建议级。

### 10.3 测试、demo 重生成与改动文件

- 新增 `tests/test_audit_regressions.py`（3 测试：原位改孔不算刚体移动、真平移仍报 moved、零顶点手性签名返回 None）；更新 `tests/test_viewer_browser.py`（F2 断言）与 `tests/test_part21.py` / `tests/test_ingest_xcaf.py` / `tests/test_scenarios.py`（F5 单位断言）。全量 `python -m pytest -q`：**105 passed, 1 warning**（anyio `CallSpec2` 弃用提示），exit 0，约 40–47 s（审计前 102 + 新 3）。测试中 `**** ERR StepFile : Undefined Parsing ... expecting STEP` 为故意坏 STEP 用例的 OCP 噪声，非异常。
- demo 用修复后代码重生成 `examples/demo/{report.json,pr_comment.md,diff_3d.html}`：counts `base_instances=4 / head_instances=5 / matched=4（L1=3、L2=1、L3=0）/ unchanged=1 / changed=1 / moved=1 / renamed=1 / added=1 / removed=0`；Bracket `changed=true, moved=false, translation=0.0`，Hausdorff 2.9674 > 容差 0.0604（双向 2.9674 / 2.9557，chamfer 0.2461，p95 1.3207，sample 5460）；Cover `moved`、translation 5.0；Pin `renamed`、`moved=false`；Sensor `added` 且 `allow_added` 放行；`length_unit_scale_mm=1.0`（F5）；compare exit 2。完整终端输出刷新到 `docs/verification/demo_compare_output.txt`。
- lead 本轮改动文件：`src/stepdiff/diff/engine.py`（F2 位移参考 + F4 chirality None）、`src/stepdiff/ingest/part21.py`（F5 ×1000）、`src/stepdiff/diff/alignment.py`（F1 `_match_l2` 设计 docstring）、`src/stepdiff/reporters/assets/viewer_template.html`（docs F3 双重转义）、`tests/test_audit_regressions.py`（新）、`tests/test_viewer_browser.py` / `tests/test_part21.py` / `tests/test_ingest_xcaf.py` / `tests/test_scenarios.py`（断言）、`examples/demo/README.md` / `examples/demo/.stepdiff.toml` / `examples/demo/report.json` / `examples/demo/pr_comment.md` / `examples/demo/diff_3d.html`、主 `README.md`、`docs/VERIFICATION.md`。未做 git commit（项目无 `.git`）。
- 仍未验证（同 §8）：真实 GitHub Actions runner、全新 wheel 安装、跨 CAD（SolidWorks/NX/Creo/Fusion）、>200 零件、ubuntu-latest + Python 3.11；本轮环境为 Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1 + numpy 2.5.0 + scipy 1.18.1。
