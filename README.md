# STEP-Diff

**STEP-Diff compares two STEP assemblies and tells a reviewer which parts changed and which changes exceed the project’s policy.** In the included gearbox example, only the bracket trips the gate: its measured surface deviation is 2.9674 mm against a 0.0604 mm limit. This flags a change for review; it does not certify that the parts fit.

- **[Open the interactive gearbox report](https://jokerjokerx.github.io/stepdiff/examples/demo/diff_3d.html)** in your browser. Select **Bracket** to inspect the flagged change. No installation or file upload. For offline use, [download the full v0.2.1 source ZIP](https://github.com/jokerjokerx/stepdiff/archive/refs/tags/v0.2.1.zip) and open `examples/demo/diff_3d.html`.
- **[Install the CLI and compare two STEP files](#安装)**. To repeat the gearbox example, get the full source ZIP above; the wheel does not include the STEP inputs. Exit **2** is expected for this example.
- **[Review a saved report without installing CAD](#安装)** from the root of the full source ZIP, with Python 3.11+: `python review.py export-csv examples/demo/report.json -o out/blockers.csv --only-gated` exports one row, for the bracket.

**让 PR 里的 STEP 变更像代码 diff 一样可审阅、可门禁。** STEP-Diff 以无头（headless）方式读取 AP214 / AP242 STEP 装配，按“装配对齐 → 几何/拓扑/位置/名称/表面偏差 → 策略门禁”的顺序比较两个版本，输出 JSON、Markdown PR 评论和完全离线的 3D 偏差热力图 HTML，并在门禁未通过时返回约定的非零退出码。

> [GitHub Release v0.2.1](https://github.com/jokerjokerx/stepdiff/releases/tag/v0.2.1) includes the CAD comparison, optional surface evidence in CSV exports, input verification, and offline 3D reports. Get the wheel or sdist from its Assets; this version is not published to PyPI. For the no-install `review.py` entry point, use the full GitHub source ZIP, not the wheel or sdist.
>
> 本 README 描述的是 **`main` 当前实现**；[ENGINEERING_SPEC.md](ENGINEERING_SPEC.md) 是最初的设计草案，个别细节（如 L1 指标清单、表面距离查询方式）已被实现演进取代，以本 README 与源码为准。

## 特性一览

- **三级 BOM 对齐**：L1 归一化实例路径精确匹配；L2 刚体不变指纹（体积 + 排序 OBB 尺寸 + 排序主惯性矩）全局指派；L3 定向包围盒 IoU + 全局指派。匹配不依赖实体编号或文件顺序。
- **几何门禁**：体积、表面积、OBB 尺寸、主惯性矩按“绝对 + 相对”双门限逐通道判定；拓扑计数（Face / Edge / Shell / Solid / Vertex）；位置移动与重命名独立标记。
- **L3 表面偏差**：快路径跳过“数值上完全一致”的零件；其余情况三角化、对齐（含对称/退化轴的枚举与精修）、用**精确点—三角距离**计算双向 Hausdorff / Chamfer / P95 / RMS，并生成每个顶点的高偏差热力图。
- **防误报设计**：重导出后数值同一的重量件走快路径；手性签名防止镜像零件被快路径误判为相同；表面计算异常时在 `gate.hausdorff = true` 下 fail-closed（门禁失败而不是放行）。
- **可配置策略**：`.stepdiff.toml` 控制门禁开关、双门限、匹配阈值、表面采样和 BOM 允许规则；`stepdiff validate` 校验。
- **三件套报告**：机器可读 JSON、带计数口径脚注的 Markdown、内嵌 Three.js 的单文件离线 HTML（含测试钩子 `window.__stepdiffViewer`）。
- **单边输入**：新增 / 删除的 STEP 文件可通过 `stepdiff.reporters.empty_baseline` 与“空模型”比较。
- **GitHub Actions 模板**：`stepdiff init` 可生成工作流：按 PR 中变更的 STEP 逐一比较、上传产物、upsert PR 评论、门禁失败阻断检查。

v0.1.0 阶段的历史实测（Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1）：**102 项 pytest 全部通过**（42.23 s）；200 零件装配基准 identical re-export **1.27 s**、单原型变更 **2.13 s**（均 < 5 s 目标，详见[性能数据](#性能数据)）。验证细节与原始日志见 [docs/VERIFICATION.md](docs/VERIFICATION.md)。

## 安装

### 只审阅已有报告：不用 pip

如果只想看 3D 结果，直接打开报告里的 `diff_3d.html` 即可，连 Python 也不需要。要导出表格或核对原件，[下载 v0.2.1 完整源码 ZIP](https://github.com/jokerjokerx/stepdiff/archive/refs/tags/v0.2.1.zip) 并解压，或克隆仓库；保留根目录的 `review.py` 和旁边的 `src/`。使用 Python 3.11+，在源码根目录运行：

```sh
python review.py export-csv examples/demo/report.json -o out/blockers.csv --only-gated
python review.py verify-inputs examples/demo/report.json --head examples/demo/head.step
```

演示分别导出 1 行被拦截的零件、核对新版文件为 `MATCH`。这两个命令只用 Python 标准库：不用虚拟环境、不调用 pip，也不下载 CAD 内核。可以把 `review.py` 写成绝对路径，从其他目录运行；输入和输出路径相对于当前目录。**它不是 pip 安装选项，也不能单独复制这一份脚本**。要从 STEP 生成新报告、做几何比较或初始化项目，仍需完整安装。

### 生成或比较模型：完整安装

先用常规 **64 位 CPython 3.12** 创建虚拟环境，这是当前 Windows / Ubuntu 包测试所用版本。`pyproject.toml` 的 **Python ≥ 3.11** 不是所有新版 Python 都有 CAD 二进制包的保证：核对 [cadquery-ocp 的 PyPI 发行文件](https://pypi.org/project/cadquery-ocp/#files) 时，Windows x64 的 CPython 3.11 至 3.14 能找到满足 `>=8.0` 的 wheel，3.15 没有匹配项；这不是对所有组合的运行测试。上面的 `review.py` 不依赖这些 wheel，仍只要求 Python 3.11+。

完整引擎的核心依赖：`cadquery-ocp>=8.0`、`numpy>=1.26`、`scipy>=1.11`、`typer>=0.12`、`rich>=13.7`。`[test]` 会安装 pytest 和 PyYAML；浏览器用例可选依赖 `playwright` 与带 WebGL 的 Chrome/Edge。

**从 GitHub 下载发布版（无需克隆）：** 下载 [v0.2.1 wheel](https://github.com/jokerjokerx/stepdiff/releases/download/v0.2.1/stepdiff-0.2.1-py3-none-any.whl)，按 [SHA256SUMS.txt](https://github.com/jokerjokerx/stepdiff/releases/download/v0.2.1/SHA256SUMS.txt) 中 wheel 对应的一行核验。激活虚拟环境后，在下载目录运行：

```sh
python -m pip install ./stepdiff-0.2.1-py3-none-any.whl
python -m stepdiff --version
```

预期显示 `stepdiff 0.2.1`。本项目没有把此版本发布到 PyPI，不要使用裸包名 `pip install stepdiff`。

**从源码安装：** 已解压完整 GitHub 源码 ZIP 或克隆仓库时，才在包含 `pyproject.toml` 的目录运行 `python -m pip install .`。只有开发或运行测试时才需要 `python -m pip install -e ".[test]"`。安装后可使用控制台脚本 `stepdiff`；若脚本不在 `PATH`，用 `python -m stepdiff` 完全等价。v0.1.0 历史 Windows 验证所用依赖版本：cadquery-ocp 8.0.1.1、numpy 2.5.0、scipy 1.18.1、typer 0.27.1、rich 13.9.4、pytest 9.2.0、playwright 1.64.1（Windows 11 NT 10.0.26320）。

## 快速开始

先解压[完整 v0.2.1 源码 ZIP](https://github.com/jokerjokerx/stepdiff/archive/refs/tags/v0.2.1.zip)，从解压的源码根目录运行下面的演示。**wheel 和 Python sdist 不含 `examples/demo/`**；公开 HTML 里的 `v0.1.0` 是当时生成报告的版本，不是当前 CLI 的版本。基准与 Head 故意触发 1 项门禁失败，**预期退出码 2**：

```powershell
python -m stepdiff compare examples\demo\base.step examples\demo\head.step `
  --policy examples\demo\.stepdiff.toml `
  --json out\demo\report.json --md out\demo\pr_comment.md --html out\demo\diff_3d.html
$LASTEXITCODE   # 预期输出 2
```

通用写法（Linux / macOS / 已把 `stepdiff` 加入 PATH）：

```bash
stepdiff compare examples/demo/base.step examples/demo/head.step \
  --policy examples/demo/.stepdiff.toml \
  --json out/demo/report.json --md out/demo/pr_comment.md --html out/demo/diff_3d.html
```

演示的预期结论：`status = fail`、退出码 `2`；计数为 匹配 4 / 未变化 1 / 几何变更 1 / 位移 1 / 重命名 1 / 新增 1 / 删除 0 / 忽略 0；唯一门禁原因是对 `Gearbox/SubAsm/Bracket` 的 `surface` 检查：`Hausdorff 2.9674 mm > tolerance 0.0604 mm`。完整拆解见 [examples/demo/README.md](examples/demo/README.md)。

报告写到 `out/demo/`，不会改动仓库自带的演示文件：

- `report.json`：完整机器可读结果（结构见[报告](#报告)）；
- `pr_comment.md`：PR 评论正文，首行为标记 `<!-- stepdiff-report -->`；
- `diff_3d.html`：**单文件离线** 3D 查看器（已内嵌 three.js），双击本地打开即可，不需要网络。

## 命令与退出码

| 命令 | 说明 |
| --- | --- |
| `stepdiff --version` / `stepdiff version` | 打印当前安装版本（例如 `stepdiff 0.2.1`）。 |
| `stepdiff compare BASE HEAD [OPTIONS]` | 比较两个 STEP，生成新的比较报告。 |
| `stepdiff verify-inputs REPORT.json [--base FILE] [--head FILE]` | 核对显式提供的一侧或两侧输入是否与报告记录的原始文件字节相符。 |
| `stepdiff export-csv REPORT.json -o changes.csv [--only-gated] [--surface-evidence]` | 把已有 JSON 转成逐实例的变更 CSV，不重新跑 CAD。 |
| `stepdiff init [DIR] [--force/-f] [--workflow/--no-workflow]` | 在 `DIR`（默认当前目录，必须已存在）写入默认 `.stepdiff.toml`，并默认写入 `.github/workflows/stepdiff.yml`。已存在的普通文件默认跳过，可用 `--force` 覆盖；`--no-workflow` 不检查也不写工作流。如果请求的目标被目录占用、父路径不是目录，或路径上存在断开的链接，会先退出 3，不写模板。 |
| `stepdiff validate [POLICY]` | 校验指定策略；省略 `POLICY` 时校验内置默认策略。只校验，不比较。 |
| `python -m stepdiff.reporters.empty_baseline {added,removed} STEP [OPTIONS]` | 与空模型做单边比较（新增或删除文件）。 |

`compare` 选项（与 `--help` 一致）：

| 选项 | 说明 |
| --- | --- |
| `--policy, -p PATH` | 策略 TOML；缺省用内置默认策略。 |
| `--json PATH` / `--md PATH` / `--html PATH` | 输出报告。各报告须使用不同文件，不能指向任一输入 STEP 或策略文件。无效输出路径或暂存失败时返回 3，不替换已有报告。正常比较可覆盖指定的独立旧报告；多个报告依次发布，不是跨文件原子操作。 |
| `--allow-fail` | 即使门禁失败也返回 0；报告内容仍如实标记 `fail`（不掩盖门禁结果）。 |
| `--quiet, -q` | 不打印终端摘要；成功解析时也不打印 OCP 的成功日志（解析器自身写到 stderr 的错误信息不受此控制）。 |

`compare` 的退出码约定：

| 退出码 | 含义 |
| --- | --- |
| `0` | 门禁通过（`pass`），或使用了 `--allow-fail`。 |
| `2` | 门禁未通过（`fail`）且未使用 `--allow-fail`。 |
| `3` | 输入错误（缺少文件、空文件、无法解析）、策略非法、写入报告失败，或其他未预期操作错误。 |

`empty_baseline` 支持 `--policy/-p`、`--json`、`--md`、`--html`、`--quiet`，**没有** `--allow-fail`；退出码同样为 0 / 2 / 3。成功路径中，`compare` 会把 STEP 读取包在静默上下文中（只屏蔽 OCP 信息级日志，警告仍可见）；`--quiet` 实测对有效输入产生的 stdout/stderr 为空（由 `tests/test_ingest_perf.py::test_cli_compare_quiet_stdout_is_clean` 断言）。

### 确认收到的 STEP 是报告里那一版

供应商把两版文件都叫 `assembly.step`，或同事只发来了一个改过名的附件？不用重跑几何，拿 CI 的 `report.json` 和手边的文件即可核对：

```sh
python -m stepdiff verify-inputs examples/demo/report.json --base examples/demo/base.step --head examples/demo/head.step
# 只有新版文件时，只核对 head；base 会显示 NOT CHECKED
python -m stepdiff verify-inputs examples/demo/report.json --head examples/demo/head.step
```

每一侧都会得到 `MATCH`（字节相同）或 `MISMATCH`（不符，并给出报告中与实际文件的完整 SHA-256）。如果拿反了且另一侧的摘要吻合，也会标明。**退出 0** 表示所有指定侧吻合；**1** 表示有不符；**3** 表示输入不可读、报告没有可用的字节摘要或未指定待核对文件。对新增/删除的单边报告，只传实际存在的那一侧。

命令只读取你在命令行指定的路径，不使用报告内记录的旧路径，也不写入文件。它核对的是**相对于这份报告的精确字节**，不能证明报告来源、几何等价或门禁通过。仓库示例就是“文件均 MATCH，但原几何门禁 FAIL”。

### 在 Excel 复核 CI 变更（不用原 STEP 文件）

下载 CI 的 `report.json` 后即可导出。以本仓库的演示为例：

```sh
python -m stepdiff export-csv examples/demo/report.json -o out/changes.csv
python -m stepdiff export-csv examples/demo/report.json -o out/blockers.csv --only-gated
```

第一份是 **4 行变更**（改形、移动、改名、新增各一行），第二份只剩 **1 行**：`Gearbox/SubAsm/Bracket` 的表面偏差触发了门禁。[下载示例 CSV](examples/demo/changes.csv)。没有变更时输出只有表头。

- 一行对应一个装配实例，不合并数量。可按 `change_types` 筛选；同一实例既改形又移动会标为 `changed|moved`。用 `base_path`、`head_path` 定位旧件和新件。只有检查失败、未确认几何变更时标为 `gate_only`，不会漏掉阻断项。
- `gate_failed` 是**本行**是否触发门禁，不是整个报告的结论。导出成功一律退出 0，不重新判定门禁；`compare` 的 0/2/3 约定不变。输入非法或目标已存在时导出返回 3，不覆盖旧文件。
- CSV 使用带 BOM 的 UTF-8，含逗号、引号和换行的名称按标准 CSV 转义。可能被表格软件当成公式的文本会加前导单引号；需要原始值时以 JSON 为准。

从 v0.2.1 wheel 安装的 CLI 或完整 v0.2.1 源码根目录的 `python review.py` 还可带 `--surface-evidence`：

```sh
python review.py export-csv examples/demo/report.json -o out/surface-blockers.csv --only-gated --surface-evidence
```

- 不传此选项时仍是原来的 8 列。开启后增加四列：`topology_changed`（B-rep 计数是否变化）、`surface_status`（采样状态）、`hausdorff_mm`（采样表面距离）、`surface_tolerance_mm`（这行比较使用的阈值）。
- 数值只在报告实际完成采样时填入。状态为 `within_tolerance`（未超限）、`over_tolerance`（超限）、`fast_path`（报告走几何快路径、未采样）、`not_computed`（没有完成采样）、`not_recorded`（报告缺该字段）或 `not_applicable`（新增/删除，未配对）。拓扑字段缺失或未配对时留空，不写 `false`。
- `topology_changed=true` 且 `surface_status=within_tolerance` 表示拓扑计数变了、采样表面未超限；看 `gate_reason` 确认是否还有其他阻断原因。采样未超限不证明等形，超限也不等于门禁已阻断（表面门禁可关闭）。以 JSON 记录的状态为准，舍入后的 CSV 数字不重新判定。可对照[历史 AS1 实测](docs/verification/as1-stepnet.md)。

## 输入、装配展开与三级对齐

### STEP 读取

- **Part 21 文本层**：解析文件头（FILE_DESCRIPTION / FILE_NAME / FILE_SCHEMA）、全局长度单位（`GLOBAL_UNIT_ASSIGNED_CONTEXT` 中的 SI 或换算单位）与实体引用图；处理 `\X2\…\X0\` / `\S\` 等字符串转义。规范化忽略空白与注释、与实体编号/出现顺序无关。`canonical_hash` 使用引用图上的 Weisfeiler–Lehman 式颜色细化（最多 64 轮、sha1 派生颜色），最终对排序后的颜色行取 sha256；`sha256` 字段则是原始文件字节的摘要。长度单位只用于报告与校验；几何已由 OCP 统一换算到毫米（例如 INCH 文件会被缩放）。`length_unit_scale_mm` 是文件长度单位折合毫米的系数（mm 文件为 1.0、INCH 为 25.4；Part21 层 SI 前缀按米制 ×1000 换算到毫米），仅作报告 / 元数据字段。
- **装配层（XCAF）**：使用 `STEPCAFControl_Reader` 并只启用名称读取（`SetNameMode(True)`）；维护 `TDocStd_Document("MDTV-XCAF")`。每个叶子/自由形状记录世界矩阵 `T_world = T_parent · T_local`，其 `path` 为各层实例名用 `/` 连接（如 `Gearbox/SubAsm/Bracket`），`T_world` 同时用于世界质心、世界 OBB 与位移/旋转计算。相同的底层形状共享**原型**（prototype）缓存，报告中以 `p<file>:<doc>:<tag>` 标识。
- **名称**：空名或以 `=>` 开头的系统占位名不参与命名；当同一父装配下出现重名兄弟件时，实例按**保留 2 位小数的世界质心**排序并追加 `#1`、`#2`… 后缀（同一质心时保持原顺序）。读取失败、文件缺失/为空/含垃圾内容都会转为 `IngestError`，CLI 以退出码 3 结束。
- **忽略规则**：`[general].ignore_patterns` 是对标签（实例路径、零件名及其路径分段）做 `re.search` 的正则（不是全匹配）；命中者在对齐前被剔除，计入 `summary.ignored.base/head`，不参与匹配和门禁。

### L1 / L2 / L3 对齐

| 级别 | 依据 | 说明 |
| --- | --- | --- |
| **L1** | 归一化实例路径相同 | 规则文本 `same normalized instance path`。路径已含逐层名称，因此改名不会在 L1 命中。 |
| **L2** | 刚体不变指纹：体积 + 排序后的 OBB 三边 + 排序后的主惯性矩 | 三个通道分别归一化：`|Δ| / max(fingerprint_abs, fingerprint_rel · max(|base|,|head|))`；所有通道 ≤ 1 才兼容。代价 = 各通道归一化偏差的最大值（再加 `1e-3 ×` 邻近度代价，仅作并列时的确定性破平），用 `scipy.optimize.linear_sum_assignment` 做全局最优指派；`match_confidence = 1/(1 + 最差归一化偏差)`。 |
| **L3** | 世界 OBB 的 IoU ≥ `matching.iou_min` | 代价 `1 − IoU` 做全局指派；`l3_iou` 记录被选中配对的 IoU，`match_confidence = IoU`。IoU 由精确的凸多面体求交计算（面裁剪 + 凸包），不是 AABB 近似。 |

每级只处理上一级剩下的实例；`summary.alignment_passes` 逐级记录 `{level, rule, matched, remaining_base, remaining_head}`。配对列表按 `(head.path, base.path)` 排序，`added` / `removed` 按路径排序，保证输出确定性。匹配方法与置信度分别写入零件的 `match_method`（`L1` / `L2` / `L3`）与 `match_confidence`（L1 为 1.0）。

**`#n` 重名兄弟组的特殊处理**：当同一“基名”（去掉 `#n` 后缀）在任一侧存在 ≥ 2 个实例时，先做三件事：(A) 两侧完整路径相同且指纹兼容的 `#n` 直接按 L1 配对（避免因质心排序漂移而错配）；(B) 该组剩余实例优先做一次 L2 全局指派；(C) 仍为同路径的剩余实例按 L1 配对（覆盖“同一零件原地改几何”）。之后剩余实例才进入常规的全局 L1 → L2 → L3 流程。该逻辑在 `tests/test_diff_hardening.py::test_duplicate_auto_suffix_swap_matches_by_fingerprint_and_is_order_stable` 中验证。

## 几何 diff、表面检验与门禁

### 零件级指标

每个成功配对的零件会算 4 组指标 + 拓扑 + 位置/改名标记：

| 指标 | 单位 | 通道 | 门禁开关 | 默认是否门禁 |
| --- | --- | --- | --- | --- |
| `volume` | mm³ | 标量 | `gate.volume` | 是 |
| `surface_area` | mm² | 标量 | `gate.surface_area` | 否（仍报告并影响 `changed`） |
| `obb_dims` | mm | 3 个，升序（OBB 沿主惯性轴投影计算） | 恒为 `gated: false` | 否（仍报告并影响 `changed`） |
| `principal_moments` | mm⁵ | 3 个，按特征值绝对值升序 | 恒为 `gated: false` | 否（仍报告并影响 `changed`） |

- 每个通道的容差为 `max(abs, rel · max(|base|, |head|))`；当 `|head − base| > 容差 + 1e-12` 时该通道 `exceeded = true`，只要任意通道超差，该指标就 `exceeded = true`。
- 当前实现**没有**把质心作为几何指标：`[tolerances.centroid]` 会被解析与校验，但 diff 引擎不使用它；位置变化由 `placement` 单独给出（世界质心距离与旋转角）。
- OBB 尺寸与主惯性矩目前永远 `gated: false`，但它们超差仍会出现在 `exceeded_metrics` 中，并使零件 `changed = true`；是否让整体门禁失败只取决于门禁开关。该行为由 `tests/test_diff_hardening.py::test_nongated_metric_drift_is_changed_but_does_not_fail_when_hausdorff_off` 覆盖。
- **拓扑**：基线 / 当前分别统计 `faces / edges / shells / solids / vertices`（按 OCP 唯一 TShape 去重后计数），任一计数不同则 `topology.changed = true`，并受 `gate.topology` 控制。
- **位移**：为避免“原位改形导致体积质心漂移”被误判为刚体移动，平移在固定材料参考点上度量：取 base 原型的局部质心 `c_ref`（固定在零件上、不随 head 几何变化），分别用两侧世界位姿变换到世界系 `p_base = R_b·c_ref + t_b`、`p_head = R_h·c_ref + t_h`，`translation_mm = ‖p_head − p_base‖`；相对旋转由 `R_rel = R_bᵀ R_h` 的转角给出。纯改形（实例世界矩阵不变）时平移为 0，真移动 / 旋转 / 换位仍被捕获。任一超过 `[placement]` 的对应容差（加极小 epsilon）即 `moved = true`；门禁开关为 `gate.placement`。
- **重命名**：比较“名称身份”：实例叶子名 + 路径分段；仅当叶子名等于“名称 + `#数字`”且该后缀来自读入器自动加后缀时才剥离（用户 STEP 里本来就叫 `Bolt#1` 的名字不会被误剥离，见 `test_literal_hash_suffix_in_user_name_still_counts_as_renamed`）。`renamed` 是标记，门禁开关为 `gate.renamed`。
- **`changed`**：任一指标（**包括非门禁的 `obb_dims` / `principal_moments` / 关闭了开关的 `surface_area`**）超差、拓扑变化，或表面检查已计算且 `surface.exceeded` 时为 `true`。`status` 优先级为 `changed > moved > renamed > unchanged`。
- **门禁失败集合**：`summary.gate.reasons` 汇总以下来源：门禁开启且超差的指标（含 `surface_area`）；拓扑变化（`gate.topology`）；表面超差（`gate.hausdorff`）；**表面检查无法完成且不能判定相同**（`gate.hausdorff` 开启时 fail-closed）；未获 `allow_*` 允许的新增 / 删除（`gate.added` / `gate.removed`）；位移（`gate.placement`）；重命名（`gate.renamed`）。`status = fail ⇔ gate.failed`。
- **计数口径**：`summary.counts` 中 `matched`、`unchanged` 与 `changed` 等为状态计数（`unchanged` 与 `changed` 互斥，且 `status` 为 `moved` / `renamed` 的零件既不是 unchanged 也不是 changed）；`moved`、`renamed` 是**标记计数**，可与 `changed` 重叠——同一个零件可同时计入 `changed` 和 `moved`。`added` / `removed` 单独计数，不进入 `matched`；`ignored_base/head` 另计。在存在“改形同时移位 / 改名”的零件时，各标记列之和可能大于 `matched`；但随库演示在 F2 修复后恰好没有这种重叠——4 个匹配零件分属 unchanged / changed / moved / renamed 各一，`changed=1, moved=1, renamed=1, unchanged=1`，匹配状态和为 4 = `matched`，另有 `added=1` 在 `matched` 之外。旧版 Bracket 曾因原位改孔的体积质心漂移被误报 moved（`moved=2`，与 `changed` 假重叠），该假阳性已修复（见 `tests/test_audit_regressions.py`）。Markdown 报告在计数表下方有同样的脚注。

### L3 表面偏差（Hausdorff / Chamfer / 热力图）

1. **快路径（identical fast path）**：若拓扑完全一致，体积、表面积、排序 OBB 尺寸、排序主惯性矩在严格数值容差内相等，质心距离 ≤ 1e-6 mm，并且**手性签名**一致（在主惯性轴系下以 `e3 = e1 × e2` 定向的有符号三阶矩；镜像会使其反号），则判定几何在数值上完全相同：`surface.computed = false, identical = true`，写明 `skipped_reason`，不做三角化。无顶点/无轴线/特征尺寸为零使手性签名退化时，**不走快路径**，转而进入下面的完整表面比较（不会误报，只是更慢）。
2. **三角化**：按当前策略的 `[surface].deflection`（线性，mm）与 `angular_deflection`（弧度）由 OCP 生成三角网格；**网格缓存键包含 deflection 参数**，因此改了 deflection 会触发重三角化而不会复用到旧网格（`test_deflection_change_on_same_geometry_has_no_false_positive`）。空网格、零面积面、单个三角形均有安全处理。
3. **采样**：查询点 = 网格顶点 + 按三角面积加权的 `sample_points` 个固定种子随机点（每个方向），因此同输入多次运行结果确定。
4. **对齐**：以主惯性轴为初始姿态；按惯性矩退化程度生成候选：
   - 三个矩互异：按轴符号/顺序枚举合法旋转（最多 24 个带符号置换）；
   - 两个矩相等（如圆柱）：存在绕唯一轴的旋转自由度，对该轴按 15° 步长扫描 θ（并做轴角局部精修）；
   - 三个矩全等（如立方体/球）：立方体用 24 个带符号置换；完全退化时用 Fibonacci 球轴 × 半转扭转的 24 × 8 SO(3) 覆盖做粗筛，球还增加尺度搜索；
   - 粗筛用抽样 Chamfer 代价排序取若干候选，再做**局部精修**：对旋转轴/体对角线/世界轴与平移做坐标下降，目标为“抽样参考点（最远点采样 + 随机采样）到对方表面的 **L∞** 距离”，步长从 1.0° / 0.5 mm 逐半减小到 0.005° / 0.001 mm。
5. **精确距离**：对每张网格构建 `TriangleDistanceQuery`（按三角面的 AABB 建 BVH；用 cKDTree 质心索引给候选排序/剪枝），对每个查询点求到最近三角面的**精确**欧氏距离（点到三角形最近点，覆盖内部/边/顶点区域），分块处理并支持误差早停。不是把顶点近似成点云。
6. **双向结果与对称性**：同时计算 base→head 与 head→base 的 Hausdorff（取两者最大值）、均值、Chamfer（两个方向的平均距离的均值）、P95、RMS、`sample_points`。`surface.tolerance_mm = max(max_hausdorff, rel · max(特征尺寸_base, 特征尺寸_head))`；`hausdorff_mm > tolerance_mm + 1e-9` 时 `exceeded = true`。`compare` 对 (base, head) 与 (head, base) 的**原型对**共用一次计算结果并做逆变换以保证交换对称（`base/head swap symmetry`）；对度量完全相等的原型对，canonical pair key 保持输入顺序。
7. **缓存与异常**：表面比较按原型对缓存，同一对原型被多个实例引用只算一次；若 OCP 网格/比较抛错，结果记为 `computed = false`、`identical = false`、`skipped_reason = "surface comparison failed: …"`、`exceeded = false`；当 `gate.hausdorff` 开启时该零件**门禁失败**（fail-closed），关闭时不会失败（但也不会标记 `changed`）。快路径之外不比较表面时不会触发错误——只有走到实际比较才会。
8. **演示中的真实数值**：`Bracket` 的 `hausdorff_mm = 2.9674`（base→head 2.9674，head→base 2.9557），`chamfer_mm = 0.2461`，`p95_mm = 1.3207`，`tolerance_mm = 0.0604`，`sample_points = 5460`，`exceeded = true`。

## 策略配置（`.stepdiff.toml`）

默认策略的完整数据来自 `src/stepdiff/policy/config.py` 中的 `DEFAULT_POLICY_TOML`；`stepdiff validate`、`stepdiff init` 与 `--policy` 加载都使用同一份 schema 校验。**演示策略** `examples/demo/.stepdiff.toml` 与默认值唯一的差别是 `allow_added = ["Sensor$"]`。

```toml
[general]
ignore_patterns = []            # 对 labels 做 re.search；命中者在匹配前剔除

[gate]
volume = true                   # 体积超差 → 门禁失败
surface_area = false            # 表面积：仅报告并影响 changed；默认不门禁
topology = true                  # 拓扑计数变化 → 门禁失败
hausdorff = true                 # 表面 Hausdorff 超差 → 门禁失败；且比较异常时 fail-closed
added = true                    # 未获 allow_added 允许的新增 → 门禁失败
removed = true                  # 未获 allow_removed 允许的删除 → 门禁失败
placement = false               # 位移/旋转超差 → 门禁失败（仍计算 moved 标记）
renamed = false                 # 重命名 → 门禁失败（仍计算 renamed 标记）
allow_added = []                # 正则列表（re.search），命中则新增零件 allowed=true、gated=false
allow_removed = []

[tolerances.volume]             # 绝对 + 相对双门限：tol = max(abs, rel*max(|base|,|head|))
abs = 0.05                      # mm^3
rel = 0.001

[tolerances.surface_area]       # mm^2
abs = 0.1
rel = 0.001

[tolerances.centroid]           # 仅解析/校验；当前 diff 引擎未使用（见“已知限制”）
abs = 0.05
rel = 0.001

[tolerances.obb]                # 作用于排序后的 OBB 三边，每个通道单独判
abs = 0.05                      # mm
rel = 0.001

[tolerances.principal_moments]  # 作用于排序后的主惯性矩，每个通道单独判
abs = 0.0
rel = 0.001

[surface]
max_hausdorff = 0.05            # mm，与 rel*特征尺寸 取较大者为最终容差
rel = 0.001
deflection = 0.02               # 线性弦高（mm）
angular_deflection = 0.25       # 角度弦高（弧度）
sample_points = 2500            # 每方向按面积加权的随机查询点数
heatmap_vertices = 5000         # HTML 热力图每条网格最多用于着色的顶点数（可视化上限）

[placement]
translation_mm = 0.01           # 世界质心位移容差（mm）
rotation_deg = 0.01             # 相对旋转角容差（度）

[matching]
fingerprint_rel = 0.01          # L2 指纹通道相对容差
fingerprint_abs = 1e-6          # L2 指纹通道绝对容差（很小的数值下限）
iou_min = 0.2                   # L3 世界 OBB IoU 接受阈值
```

行为说明（与 `policy/config.py`、`diff/engine.py` 对照）：

- **门禁开关语义**：`volume`、`surface_area` 决定各自指标超差是否进入 `reasons`；`obb_dims`、`principal_moments` 没有开关，永远仅“提示”；`topology`、`hausdorff`、`added`/`removed` 按上述流程参与；`placement`/`renamed` 是独立标记门禁。`surface_area` 关闭不会阻止其超差把零件标记为 `changed`。
- **`allow_added` / `allow_removed` / `ignore_patterns`**：都是 `re.search` 正则，匹配标签包含路径、名称及路径分段；非法正则/类型错误在加载时报 `PolicyError`。`added` / `removed` 零件仅在门禁开启且未被允许时 `gated = true` 并产生门禁原因。
- **校验**：JSON 结构中未知键、类型错误、负容差、`max_hausdorff` 非正等会在 `Policy.load` 阶段以 `PolicyError` 拒绝（CLI 退出码 3）。`stepdiff validate` 成功时打印 `✓ 策略有效 · <source>` 与当前门禁开关/门限摘要；失败走同一错误路径（退出码 3）。
- **`[tolerances.centroid]`**：目前只被解析与校验，**diff 引擎不读取**；位置变化使用 `[placement]` 的绝对门限（世界质心距离、旋转角）。这是当前版本的已知不一致（见“已知限制”），不影响已有测试断言。
- **策略快照**：`report.json` 的 `policy` 节点完整记录生效值（`source`、`general`、`gate`、`tolerances`、`surface`、`placement`、`matching`），PR 评论与 HTML 都引用同一份报告。

## 报告

### JSON (`report.json`)

顶层键：`schema_version`（`"1.0"`）、`tool`（`name`、`version`、`generated_at`）、`base`、`head`、`policy`、`summary`、`added`、`removed`、`parts`。

- **`base` / `head`**：`path`、`size_bytes`、`sha256`（文件字节）、`canonical_hash`（规范化内容哈希）、`schema`（如 `AUTOMOTIVE_DESIGN`）、`header`（`file_description`、`file_name{name,time_stamp,author,organization,preprocessor_version,originating_system,authorization}`、`file_schema`）、`length_unit`、`length_unit_scale_mm`、`root_names`、`entity_count`、`warnings`。
- **`summary`**：`status`（`pass` / `fail`）、`has_changes`、`counts`（`base_instances`、`head_instances`、`ignored_base`、`ignored_head`、`matched`、`l1_matches`、`l2_matches`、`l3_matches`、`unchanged`、`changed`、`moved`、`renamed`、`added`、`removed`）、`alignment_passes`（每级 `{level, rule, matched, remaining_base, remaining_head}`）、`ignored{base,head}`、`gate`（`failed`、`failed_count`、`reasons`、`toggles{volume,surface_area,topology,hausdorff,added,removed,placement,renamed}`、`allow_added`、`allow_removed`、`ignore_patterns`）、`timing_ms`（`alignment`、`parts`、`total`）。
- **`added` / `removed`**：每项含 `path`、`name`、`prototype`、`allowed`、`gated`、`world_centroid`、`metrics`（`volume`、`surface_area`、`obb_dims`、`principal_moments`、`centroid`、`char_size`）、`topology`（`faces`、`edges`、`shells`、`solids`、`vertices`）。`allowed = true` 时 `gated = false`。
- **`parts`**（成功配对的零件，按 `head.path` 排序）：
  - 身份：`id`（= `head_path`）、`name`、`base_name`、`base_path`、`head_path`、`base_prototype`、`head_prototype`；
  - 匹配：`match_method`（`L1`/`L2`/`L3`）、`match_confidence`、`l2`（`null` 或 `{cost, channels{volume, obb_dims, principal_moments}}`，通道为归一化偏差）、`l3_iou`（`null` 或浮点）；
  - 结论：`status`、`changed`、`renamed`、`moved`、`exceeded_metrics`（指标名数组，**包含非门禁指标**，也包含 `hausdorff`）、`gate_reasons`；
  - `metrics`：以指标名为键的对象，每个值含 `name`、`unit`、`gated`、`exceeded`、`tolerance`、`channels[{label, base, head, delta, rel, tolerance, exceeded}]`；通道标签为 `value`、`obb_dims[1..3]`、`principal_moments[1..3]`。`delta = head − base`，`rel = delta / |base|`；当 `|base| ≤ 1e-15` 时，`delta` 也为 0 则 `rel = 0.0`，否则 `rel = null`；
  - `topology`：`base{faces, edges, shells, solids, vertices}`、`head{…}`、`changed`；
  - `placement`：`translation_mm`、`rotation_deg`、`moved`、`translation_tolerance_mm`、`rotation_tolerance_deg`；
  - `surface`：`computed`、`identical`、`skipped_reason`、`aligned`、`hausdorff_mm`、`hausdorff_base_to_head_mm`、`hausdorff_head_to_base_mm`、`chamfer_mm`、`mean_base_to_head_mm`、`mean_head_to_base_mm`、`p95_mm`、`rms_mm`、`tolerance_mm`、`exceeded`、`sample_points`。快路径跳过时距离字段为 0，`skipped_reason` 说明原因。

### Markdown (`pr_comment.md`)

首行固定为 HTML 注释标记 `<!-- stepdiff-report -->`（工作流据此 upsert 评论）。内容顺序：标题中的 PASS/FAIL 与结论（`检测到模型变更` 或 `未检测到几何 / BOM 变化`，以及门禁失败项数）→ Base/Head 一行（文件、schema、单位、sha256 前 12 位）→ 策略容差摘要 → 计数表（匹配 / 未变化 / 几何变更 / 位移 / 重命名 / 新增 / 删除 / 忽略）→ 计数口径脚注 → 门禁未通过原因（仅失败时）→ 变更零件表（零件、路径、变化、匹配级别与置信度、超标指标、关键数值）→ BOM 变化表（新增/删除、策略判定）→ 忽略项（若有）→ 每个 `changed` 零件的 `<details>` 明细（逐通道指标表、拓扑计数变化、表面距离一句话）→ 页脚（版本、生成时间、alignment/parts/total 毫秒、查看完整报告提示）。通过且无变化时正文含 `无零件级几何 / 位置 / 名称变化。` 与“未检测到几何 / BOM 变化”的结论，计数表照常输出。指标数值统一 4 位小数（容差等），百分比 3 位小数。

Markdown 中计数表下的脚注（由 `markdown.py` 生成，与本节一致）为：

> 计数口径：「位移 / 重命名」是标记计数，可与「几何变更」重叠（同一零件可同时计入）；「未变化 / 几何变更」按零件状态互斥计数，因此各行之和可能大于匹配零件数。

### 离线 HTML (`diff_3d.html`)

- **单文件、零网络**：内嵌 Three.js（约 0.6 MB）与压缩 JSON；`<script type="application/json">` 携带数据。浏览器用例会拦截并断言没有 `http(s)` 请求（仅本地 file 数据）。
- **显示内容**：每个提交的装配逐实例渲染三角网格；基准网格为蓝灰对照，当前（Head）网格按表面偏差着色：**绿（无偏差）→ 黄（达到容差）→ 红（最大偏差）**；新增零件单独着色；没有表面偏差结果的零件按基础配色显示（不套用热力图）。默认开启“仅显示变化或门禁阻断”（页面模板中复选框默认勾选，无差异时脚本会自动取消勾选），并提供“偏差热力图（绿 → 黄 → 红）”开关与叠加模式下拉：`叠加对比`、`仅当前 (Head)`、`仅基准 (Base)`。零件表配合 `仅显示变化或门禁阻断` 过滤，列表行显示状态/匹配徽标；点击零件行只显示并聚焦该零件，`显示全部` 复位。页面 HUD 显示可见记录/网格总数、统计文案与差异提示。
- **交互**：拖动旋转，右键或 Shift+拖动平移，滚轮缩放，双击适应当前可见零件。也可以只用键盘：用 Tab 选中侧栏零件，Enter 单独查看；Tab 到三维视图后，方向键旋转，Shift+方向键平移，+ / − 缩放，Home 重新适应当前可见零件。Tab 或 Shift+Tab 可离开视图。
- **空场景 / 无变化**：空模型（例如 `empty_baseline removed`）不渲染几何，HUD 提示 `（报告不含可渲染的几何）`；两个版本完全一致（`has_changes=false`）时自动关闭“仅显示变化或门禁阻断”开关并展示全部零件，若也没有门禁阻断，零件表提示 `未检测到零件级几何 / 位置 / 名称变化`；实际门禁阻断件即使没有可确认的几何变化也进入审阅表和筛选结果。有差异但当前过滤下无可见零件时提示 `无可显示的零件`（变化或门禁阻断过滤导致时还提示取消勾选）。无 WebGL 时降级到可读的列表/提示（`fallback()` 可查询）。
- **测试钩子 `window.__stepdiffViewer`**（页面 UI 不依赖，供自动化断言）：`state`（`{selected, onlyChanged, heat, overlayMode}`）、`hasDifferences`、`report`、`view`、`ready()`（就绪等待）/ `webgl()` / `fallback()`（渲染路径/降级查询）、`records()`（每个网格记录 `{id, role, status, visible, transparent, opacity, vertexCount, firstColor, colorSpread}`）、`orbit()`（`{radius, theta, phi, target}`）、`snapshot()`（`{ok, width, height, nonBackgroundPixels, coverage, bounds, meanColor, contextLost}`）。浏览器截图为 `tests/evidence/viewer/` 下 7 张 PNG。

### 单边比较：`empty_baseline`

```powershell
# 新增文件：base 用空模型
python -m stepdiff.reporters.empty_baseline added path\to\new.step `
  --policy .stepdiff.toml --json out\new.json --md out\new.md --html out\new.html

# 删除文件：head 用空模型（--policy 可省略，用内置默认策略）
python -m stepdiff.reporters.empty_baseline removed path\to\old.step `
  --json out\old.json --md out\old.md
```

`added` 构造“空基线 → 该文件”，所有实例进入 `added`；`removed` 构造“该文件 → 空头”，所有实例进入 `removed`。输出与 `compare` 相同格式（`summary.counts`、`alignment_passes`、`added/removed`、`parts` 为空或省略），并遵守同一策略门禁与退出码 0 / 2 / 3；**不支持 `--allow-fail`**，也没有 `--policy` 默认文件（缺省即内置默认策略）。

## GitHub Actions 工作流

普通 CAD 仓库建议使用本节的 `stepdiff init` 模板：从 PR 差异中找出 STEP 文件再逐个比较，无需发布 Python 包。根目录的 [composite Action](action.yml) 则在调用方指定两份文件时逐次比较，不负责发现变更文件。当前源码的 composite 从 GitHub 检出的 Action 目录安装引擎，不在调用方目录执行 `pip install .`，也不从 PyPI 查找名为 `stepdiff` 的包（其依赖仍需安装）。固定 `uses:` 的已审阅完整提交 SHA 来选择实现；旧 `@v1` 不包含该修复，仍尝试从 PyPI 安装同名包，不是这条源码安装路径。可选 `stepdiff-version` 现在仅断言检出包的版本号是否精确匹配，不再从 PyPI 选择另一个版本。不需要评论时使用只读 `contents: read`，并设 `post-comment: 'false'`。

**固定提交示例（报告和门禁，不发评论）**：在 job 级设定 `permissions: { contents: read }`，并先检出调用方仓库。下面是一个工作流步骤，假设调用方已准备好 `cad/base.step` 和 `cad/head.step`；将路径改成自己的文件即可。这个完整 SHA 包含源码安装修复，不等同于旧 `@v1`。

```yaml
- uses: jokerjokerx/stepdiff@824da1e8a0f8308d5c8ba122fccedb5dc0a2e2a7
  with:
    working-directory: cad
    base: base.step
    head: head.step
    post-comment: 'false'
```

模板位于 `src/stepdiff/assets/stepdiff.yml`，`stepdiff init` 会把它复制到 `.github/workflows/stepdiff.yml`；本仓库自测工作流仅安装引擎这一行不同（测试锁定其余内容一致）。几何分析和评论发布是**两个独立任务**。分支保护应选择 `STEP geometry & BOM diff` 门禁，不以是否出现评论判定成功。

**触发**：`pull_request` 的 `opened`、`synchronize`、`reopened`、`ready_for_review`，路径过滤 `**/*.step`、`**/*.stp`（以及 `Step`/`Stp`/`STEP`/`STP` 大小写变体）、`.stepdiff.toml`、`.github/workflows/stepdiff.yml`。几何任务只有 `contents: read`；仅同仓库普通 PR 的评论任务申请 `pull-requests: write`，不申请 Issues 写权限。并发按 PR 号分组并 `cancel-in-progress: true`。

**步骤**：

1. `actions/checkout@v5` 检出本次事件的 PR head（`fetch-depth: 0`，`persist-credentials: false`）。直接用本地已有的事件 base/head 提交求共同祖先，不在移除凭证后再次拉取远端。提交缺失、无共同祖先或检出的 head 不符会报告错误，而不是当成无变更。私有仓库仍需允许 GitHub 自己的 checkout 读取仓库。
2. 下游 CAD 仓库无需 `pyproject.toml`、`setup.py`、`requirements.txt` 或自带引擎。生成的工作流用 Python 3.11，从公开的官方 [v0.1.0 源码提交](https://github.com/jokerjokerx/stepdiff/commit/934e09ecf1edbbacb0bc58828ae1e1c4e52f6c03) 安装；固定完整 SHA，不执行 CAD 项目自身的 Python 安装。此处使用该发行版已有的 `compare` 及单边报告功能，不依赖后来的离线审阅命令。本仓库自身则有意安装本次 checkout 的源码来测试它。两者均不要求仓库提供 pip 缓存清单；依赖仍由 pip 解析，并非整套依赖的锁文件。
3. **Run STEP diff**（bash）：从上面求得的共同祖先到事件 head，用 `git diff --name-status -z -M100% --diff-filter=ACMRD` 列出变更，并从**同一个祖先**提取旧文件。这样主分支在 PR 提出后继续前进也不会换掉比较基准。`-M100%` 只把字节完全相同的改名识别为 `R`，改名且修改的文件仍拆成 `D` + `A`；仅处理 STEP/STP，忽略大小写。
   - `A`：`empty_baseline added <head>`；`D`：`empty_baseline removed <base>`；`M` / 配对后的 `R`：`compare <base> <head>`；
   - 策略优先用仓库根的 `.stepdiff.toml`（存在时），否则用内置默认策略；
   - 在当前 runner 的 `RUNNER_TEMP` 下新建专用目录，不清理 checkout 里的 `stepdiff-out/` 等路径。以 `--quiet` 运行，每个文件在专用目录输出 `<安全名>_<文件路径 SHA-1 前 8 位>.{json,md,html}`；
   - 退出码 2 记为 `gate_failed=1`（继续处理其余文件）；其他非 0（如 3）计入 `errors` 并保存首个 `error_code`（默认 3）；
   - 在同一专用目录合并生成 `pr_comment.md`：首行标记 + 汇总信息（变更文件数、门禁失败数、错误数），再拼接各文件报告（去掉各自首行标记，用 `---` 分隔；每个文件段注明原 STEP 路径与结论，并列出确实生成的 HTML、JSON 和 Markdown 的文件名，便于在同一工件中查找），最后附跳过文件、错误文件与说明；
   - 写 `GITHUB_STEP_SUMMARY`（`pr_comment.md` 前 100 行）与步骤输出 `report_dir`（上述专用目录）、`status`（`3` > `2` > `0`：有错误 → 3，否则有门禁失败 → 2，否则 0）、`compared`、`errors`；若存在处理错误，该步骤以 `error_code` 退出（通常 3）以让日志显红。
4. 几何任务保留 `stepdiff-reports` 工件 14 天，只包含顶层 Markdown、JSON 和 HTML 报告，不包含临时 CAD 输入文件。
5. 几何门禁仍按原退出码判定。即使几何门禁未通过，已有报告仍可用于查看原因。
6. 同仓库普通 PR 另起评论任务：只下载**本次运行**的固定工件，不检出或运行 PR 代码；只把 `pr_comment.md` 当 Markdown 读取。评论过长时截断并附运行链接。任务只更新 github-actions 机器人自己发过、以报告标记开头的评论；没有就新建。评论发布状态不会覆盖几何门禁。

**升级已有模板**：已经发布的 v0.1.0 / v0.2.0 安装包仍会生成各自的旧模板；这里的隔离目录更新包含在 v0.2.1 中。已有工作流不会被普通 `init` 覆盖。要采用更新，可以只比对并复制[下游工作流模板](src/stepdiff/assets/stepdiff.yml)，保留自定义 `.stepdiff.toml` 和仓库设置；不要无审阅地用 `init --force` 同时覆盖策略。如果自定义步骤曾直接读取 checkout 内的 `stepdiff-out/`，在同一分析任务改用 `${{ steps.compare.outputs.report_dir }}`；跨任务仍下载同名 `stepdiff-reports` 工件。将来升级引擎时由维护者审核新官方发行提交，替换安装行中的完整 SHA，先用已知应通过/应阻断的样例复验，再合并。不要从 PR 的配置文件自动选择安装版本。

**Fork 和 Dependabot**：保留 Action 摘要、可下载报告和几何门禁；不启动带评论写权限的任务，无需给 fork 开写权限，也无需 `pull_request_target`。修改工作流本身仍应由维护者审阅。


## 性能数据

基准脚本：[`benchmarks/bench_200_parts.py`](benchmarks/bench_200_parts.py)。夹具：**200 个实例**（10 个模块 × 每模块 20 个零件：10 Bracket + 10 Plate，共 20 个唯一原型），每个 STEP 约 10,610 个实体、约 0.52 MB；分别测量“identical re-export（数值完全相同）”与“one prototype changed”（移动一个原型上的孔 8 mm，影响 10 个实例；每对原型只做一次 L3 表面计算），脚本内计时 = ingest + compare（不含 Python/OCP 导入和夹具生成），预算阈值 5 s。

环境：Windows 11 NT 10.0.26320、Python 3.14.3、cadquery-ocp 8.0.1.1、numpy 2.5.0、scipy 1.18.1；单机运行，未绑核。数据来源分别标注如下：

| 场景 | 数据来源 | ingest base | ingest head | compare | **总计** | 目标 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| identical re-export | [`benchmarks/baseline_bench.txt`](benchmarks/baseline_bench.txt)（优化前历史基线） | 1.27 s | 1.20 s | 0.07 s | **2.55 s** | < 5 s |
| identical re-export | [`benchmarks/after_bench.txt`](benchmarks/after_bench.txt)（ingest 优化后、L3 精修前） | 0.44 s | 0.47 s | 0.05 s | **0.96 s** | < 5 s |
| identical re-export | [`docs/verification/bench_200_parts_final.txt`](docs/verification/bench_200_parts_final.txt)（**最终代码，docs-qa 实测**） | 0.61 s | 0.54 s | 0.12 s | **1.27 s** | < 5 s |
| identical re-export | lead 转述的 surface-opt 结果（同一最终代码，无独立文件） | 0.56 s | 0.52 s | 0.11 s | **1.19 s** | < 5 s |
| one prototype changed（10 实例） | baseline_bench.txt | 1.19 s | 1.24 s | 0.73 s | **3.16 s** | < 5 s |
| one prototype changed（10 实例） | after_bench.txt | 0.37 s | 0.43 s | 0.58 s | **1.39 s** | < 5 s |
| one prototype changed（10 实例） | **最终代码，docs-qa 实测** | 0.51 s | 0.61 s | 1.02 s | **2.13 s** | < 5 s |
| one prototype changed（10 实例） | lead 转述的 surface-opt 结果 | 未单列 | 未单列 | 0.97 s | **2.07 s** | < 5 s |

说明：

- 最终代码的 docs-qa 一次完整运行（含导入、夹具生成与两个场景）进程 wall 约 6.34 s；脚本内第二阶段引擎计时 `timing_ms` 为 `total 1008.091 ms`（alignment 12.693 / parts 995.397），identical 为 `total 113.326 ms`（alignment 15.919 / parts 97.407），与表中 compare 列一致（轻微舍入差）。
- **目标对照**：`<5 s` 目标对 200 零件在两种场景均满足；L3 精确精修使单原型 `compare` 从 ingest 优化后约 0.58 s / 旧基线约 0.64 s 变为 0.97–1.02 s（单个原型对齐约 0.73–0.78 s，lead 数据），但整装配总耗时仍为 1.19–1.27 s / 2.07–2.13 s。旧文件（baseline/after）保留用于显示优化轨迹，**不代表最终代码**。
- 同几何负例覆盖 OCP 重导出 / 英寸往返（场景 01 / 11）。另有[历史 AS1 的真实跨导出对照](docs/verification/as1-stepnet.md)：AutoCAD 2000 → Unigraphics 16.0 配对全部 18 个实例，但 12 个仅因拓扑阻断、6 个螺栓实例还存在超限体积和表面偏差；不能把这对文件当作几何等价的负例。 [NIST 名义同几何的 AP242 样例](docs/verification/nist-ftc-stc.md)补充了五组对照：默认策略均阻断，原因包括未配对、拓扑和未测，不能用作现代 CAD 的误报率。
- 仅压测 200 个实例；超过 200 零件未做基准。表面计算按原型对缓存，实例数翻倍主要体现在 mesh 与渲染/复制，未单独测量。

## 测试与基准

```powershell
# 全量测试（在仓库根目录）
python -m pytest -q

# 200 零件性能基准
python benchmarks\bench_200_parts.py
```

**docs-qa 在代码冻结后的实测结果**：`102 passed, 1 warning in 42.23s`（进程 wall 43.95 s，退出码 0；日志 [`docs/verification/pytest_final.txt`](docs/verification/pytest_final.txt)）。晚间三方独立审计后，lead 修复 placement 质心漂移假 moved（F2）、手性签名零顶点 fail-close（F4）、单位缩放元数据米→毫米（F5），新增 `tests/test_audit_regressions.py`（3 个回归）并更新 1 处 viewer 断言；最终全量 **105 passed**（见 [VERIFICATION §10](docs/VERIFICATION.md)）。唯一 warning 来自外部 `anyio` 插件的弃用提示，不是项目代码问题。完整用例分布、12 类合成场景映射、基准原始输出与演示预期见 [docs/VERIFICATION.md](docs/VERIFICATION.md)。

| 测试文件 | 数量 | 覆盖重点 |
| --- | ---: | --- |
| `tests/test_scenarios.py` | 12 | 12 类端到端合成场景（见 [VERIFICATION](docs/VERIFICATION.md)） |
| `tests/test_surface_hardening.py` | 11 | 精确点—三角查询、退化/空/单三角网格、缓存与确定性、矩退化分类、SO(3)/对称/轴角/球对齐、bracket swap 对称、deflection 变更无假阳性 |
| `tests/test_policy.py` | 18（6 个函数参数化展开） | 默认值、TOML 往返、双门限取大、覆盖与正则、非法策略、缺文件 |
| `tests/test_reporters_cli.py` | 16（含参数化） | JSON/Markdown/HTML 合同、CLI 版本/退出码/quiet/错误 3、init/validate、empty_baseline、工作流 YAML/加固/评论 upsert/门禁 |
| `tests/test_ingest_perf.py` | 10 | Part21 快扫与参考实现一致、canonical hash、静默 OCP、CLI 启动不导入 OCP/scipy、quiet stdout |
| `tests/test_part21.py` | 6 | 字符串转义、头/单位/实体剖析、告警、Unicode、哈希不变性 |
| `tests/test_ingest_xcaf.py` | 5 | 嵌套装配世界变换与共享原型、重名后缀、英寸换算、错误输入、单件/顶层组件 |
| `tests/test_diff_hardening.py` | 5 | 自动后缀重名交换、字面 `#n` 名、镜像手性、表面异常 fail-closed、非门禁指标漂移 changed 不失败 |
| `tests/test_audit_regressions.py` | 3 | 原位改孔不算刚体移动（F2）、真平移仍报 moved、零顶点手性签名返回 None（F4） |
| `tests/test_geometry.py` | 13 | OBB/IoU、嵌套与旋转、点—三角最近点、暴力对照、空网格、Rodrigues、带符号置换、最远点采样 |
| `tests/test_metrics.py` | 4 | 盒/圆柱/带孔板闭式解、刚体不变性 |
| `tests/test_viewer_browser.py` | 2 | 真浏览器离线渲染/无网络/WebGL、热力图与过滤、nochange/empty 页面；无浏览器或 Playwright 时可 skip |
| **合计** | **105** | |

浏览器证据：`tests/evidence/viewer/` 下 7 张 PNG（`01_overview.png`、`02_selected_bracket.png`、`03_head_only.png`、`04_base_only.png`、`05_all_parts.png`、`06_nochange.png`、`07_empty_scene.png`），由 `tests/test_viewer_browser.py` 在带 WebGL 的 Playwright Chromium/Chrome 中生成；本机最终两轮运行均执行而非 skip。无浏览器环境（如默认 CI）会自动 skip，**不会失败**；可用环境变量 `STEPDIFF_BROWSER` 指定浏览器可执行路径（测试内的 `_find_browser` 会尝试系统安装的 Chrome/Edge，找不到时 skip）。

[合成装配审阅矩阵](docs/review-matrix.md)提供 11 组可复现的对照，覆盖同名实例、改名、移动、英制重导出，以及几何证据无法确定物料身份的边界。

## 已知限制

- **计数口径**：`counts.changed` / `unchanged` 是互斥状态计数；`moved`、`renamed` 是可与 `changed` 重叠的标记计数，列和可能大于 `matched`（见上文“计数口径”与 Markdown 脚注；一般情况下标记列和可能大于 `matched`。随库演示 F2 修复后无重叠：`matched=4 / changed=1 / moved=1 / renamed=1 / unchanged=1`，匹配状态和为 4，另有 `added=1` 在 `matched` 之外）。
- **L2 同形歧义**：两个几何完全同形（同体积/同 OBB/同主惯性矩）但实际是不同零件的实例在 L2 无法区分，指派取决于全局最优解的并列破平（邻近度 + 排序）。L2 只声明“刚体不变指纹一致”，不证明形状相同；真正形状是否相同要等 L3 表面比较。L3 也只按 OBB IoU 阈值接受，不能区分所有局部差异。删除一个旧实例并在另一位置以新路径 / 名称新增同形实例时，L2 会按几何身份把它们配成 moved+renamed（added / removed 为 0）；默认 `gate.renamed=false`、`gate.placement=false` 时不因此失败（但 `has_changes=true`，位移 / 改名 / 表面标记仍照常计算）。这是有意取舍：同形件在几何上无法区分“移动 + 改名”与“删旧 + 增新”，加距离 cutoff 会误杀合法的大位移移动；需要严格 BOM / 路径身份时开启 `gate.renamed` / `gate.placement`，或用 `allow_added` / `allow_removed` / `ignore_patterns` 显式表达预期增删。设计注释见 `src/stepdiff/diff/alignment.py` 的 `_match_l2`。
- **手性签名退化**：手性签名依赖顶点与主轴；对无顶点 / 无惯性轴 / 零特征尺寸的形状返回 `None`，此时**不能走快路径**（回退到完整 L3），不会假阴性但会增加耗时。
- **L3 对齐非全局最优**：对齐是“主惯性轴候选 + 对称/退化枚举 + 抽样参考点 L∞ 坐标下降精修”的启发式，**没有全局最优证明**；存在局部极小。采样点数 `sample_points`、三角化精度 `deflection` / `angular_deflection` 会影响结果，属于策略参数。bracket 等非对称件用交换对称（base/head swap）+ canonical pair key 保证双方向结果一致；对度量完全相等的原型对，canonical pair key 保持输入顺序（不交换）。
- **单个原型 L3 变慢**：为处理对称/退化对齐（cube 24 带符号置换、cylinder 轴 θ 扫描 + 24×8 SO(3)、sphere SO(3)+尺度搜索）、交换对称、deflection 变更失效、精确点—面距离精修，单个原型对齐约 0.73–0.78 s，`compare` 约 0.97–1.02 s，比旧实现（约 0.64 s）慢；但 200 零件单原型变更场景总耗时 2.07–2.13 s，仍满足 5 s 目标；identical 路径因快路径不受影响（1.19–1.27 s）。
- **`[tolerances.centroid]` 未生效**：策略会解析校验它，但当前 diff 引擎没有任何使用质心公差的指标（`exceeded_metrics` 不会出现 `centroid`）；位置门禁只看 `[placement]` 的绝对位移/旋转容差。`obb_dims` 与 `principal_moments` 恒为 `gated: false`，超差只标记 `changed` 与 `exceeded_metrics`，除非改用相应开关（目前没有开关）。
- **退化/对称形状的 OBB 可能非最小包围盒**：`ingest/metrics.py` 的惯性系投影 OBB 在三轴主惯性矩简并（正立方体、球、正圆柱等存在等矩轴）时特征向量方向任意，投影 AABB 可能大于真实最小 OBB（审计复现：25.4 mm 立方体曾测得约 37.8 / 36.4 / 34.1 mm 的投影边长，而真实最小 OBB 为 25.4³）；非简并的一般零件正确。OBB 尺寸与主惯性矩恒为非门禁提示指标，且快路径在签名 / 矩简并时回退完整 L3 表面比较（失败方向是多算，不会错误放行），故不产生错误的门禁退出；后续可加简并检测以稳定主轴，或改用 OCCT `BRepBndLib.AddOBB` 最小包围盒。
- **`surface_area` 默认不门禁**：开启 `gate.surface_area` 才会因表面积超差直接失败；关闭时其超差仍可能使零件 `changed=true`。
- **验证边界**：模板检查覆盖任务权限、同仓条件、工件和退出码；不使用外部贡献者 PR 测试权限，不把模拟的超长评论边界当作 GitHub API 的实测结论。
- **Playwright 浏览器依赖**：浏览器用例需要 Playwright 与带 WebGL 的 Chrome/Edge（或 `STEPDIFF_BROWSER` 指定路径）；否则 skip。仓库内历史截图来自 Windows；[专用 Ubuntu 无头 Chrome 测试](https://github.com/jokerjokerx/stepdiff/actions/workflows/viewer-tests.yml) 另外验证离线 WebGL 渲染与键鼠操作，不能证明所有浏览器、显卡或读屏软件都兼容。浏览器测试并不修改 `pyproject.toml` 的 test extras（`playwright` 是可选依赖）。
- **平台与规模**：`requires-python >= 3.11`，[包测试](https://github.com/jokerjokerx/stepdiff/actions/workflows/python-tests.yml) 在 Ubuntu 24.04 与 Windows Server 2025 上用 Python 3.12 运行。本文的历史性能数据来自 Windows 11 + Python 3.14.3，不是跨平台性能保证；未覆盖 macOS。基准上限 200 零件，更大装配无性能数据。
- **跨 CAD 假阳性**：同 OCP 重导出与 INCH 单位往返是受控负例；[历史 AS1](docs/verification/as1-stepnet.md) 只检验一对 1999 年导出的 STEP，不能推出当前 SolidWorks / NX / Creo / Fusion 的误报率，也不承诺 0 假阳性。文件头明确写出时单位换算可靠；缺少文件头或全局单位上下文时部分几何依赖 OCP 默认（mm），解析器会给出 `warnings`。
- **规范化哈希**：`canonical_hash` 基于实体引用图结构和字符串字面量规范化，不包含数值语义归一化（例如 `1.0` 与 `1.000` 的文本差异、重排的相同实体文本可能改变哈希）；它是文本/结构指纹，不是几何等价证明。跨文件实体编号重排的复杂性由 WL 64 轮近似处理。
- **HTML 热力图上限**：`heatmap_vertices` 仅限制每条网格用于着色展示的顶点数（超出时按实现截断显示），不改变用于对齐的采样与精确距离；巨型模型的 HTML 体积与离线浏览器内存不在基准覆盖范围内。
- **单边比较**：`compare` 必须同时给两个 STEP；只改/删一个文件时请用 `empty_baseline`（无 `--allow-fail`）。

## 仓库结构

```text
.
├── README.md
├── ENGINEERING_SPEC.md              # 早期设计草案（部分细节已演进，以 README/代码为准）
├── LICENSE                          # MIT
├── pyproject.toml
├── .gitignore
├── src/stepdiff/
│   ├── __main__.py, cli.py, models.py
│   ├── ingest/                      # part21.py, xcaf.py, metrics.py, ocp_log.py
│   ├── diff/                        # alignment.py, geometry.py, meshing.py, surface.py, engine.py
│   ├── policy/config.py
│   ├── reporters/                   # json_report.py, markdown.py, html_report.py, empty_baseline.py
│   │   └── assets/                  # viewer_template.html, three.min.js
│   └── assets/stepdiff.yml          # GitHub Actions 模板
├── tests/                           # 12 个 test_*.py、stepgen.py、conftest.py、evidence/viewer/*.png
├── benchmarks/                      # bench_200_parts.py、baseline_bench.txt、after_bench.txt、ingest_perf_report.md、profile_*.txt、pytest_after.txt
├── examples/demo/                   # base.step, head.step, .stepdiff.toml, README.md, report.json, pr_comment.md, diff_3d.html
├── docs/
│   ├── VERIFICATION.md              # 环境 / pytest / 12 场景 / 基准 / 证据 / 演示预期 / 未验证项
│   └── verification/                # pytest_final.txt, bench_200_parts_final.txt, demo_compare_output.txt
└── .github/workflows/stepdiff.yml   # 本仓库安装 checkout 源码；下游模板固定官方发行提交
```

## 演示与文档

- [examples/demo/README.md](examples/demo/README.md)：演示输入、预期输出、退出码、生成方法、HTML 交互与预期 counts / 门禁原因。
- [docs/VERIFICATION.md](docs/VERIFICATION.md)：环境、完整 pytest 结果、12 类场景与测试文件映射、基准摘要与性能目标对照、浏览器证据、演示预期输出、未验证项。
- [examples/demo/report.json](examples/demo/report.json)、[examples/demo/pr_comment.md](examples/demo/pr_comment.md)、[examples/demo/diff_3d.html](examples/demo/diff_3d.html)：当前演示产物（报告生成于 2026-12-17T12:04:28Z）。
- [benchmarks/ingest_perf_report.md](benchmarks/ingest_perf_report.md)：Part 21 读取优化的阶段报告（历史）；[benchmarks/baseline_bench.txt](benchmarks/baseline_bench.txt)、[benchmarks/after_bench.txt](benchmarks/after_bench.txt) 为对应历史基准输出。
- [ENGINEERING_SPEC.md](ENGINEERING_SPEC.md)：原始设计目标与架构草案（其中的 cKDTree 描述、质心/包围盒指标清单等已被实现取代）。
- 许可证：[LICENSE](LICENSE)（MIT），第三方声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 跨工具独立证据索引适配：[docs/shared-evidence-index.md](docs/shared-evidence-index.md)（ADR-04）。

### 如果手上的文件不是 STEP

STEP-Diff 比较装配设计，不读取刀路或运行控制程序。按输入选择独立工具：

- **G-code 文件**：[CNC-Gate](https://github.com/jokerjokerx/cnc-gate) 按机床参数静态检查刀路指令，报告对应行；它不能证明加工安全。
- **PLC 结构化文本（ST）**：[PLC-FAT-Gym](https://github.com/jokerjokerx/plc-fat-gym) 用虚拟 I/O 运行验收用例，给出逐扫描证据，不连接实体 PLC。
