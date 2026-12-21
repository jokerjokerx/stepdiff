# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.1] - 2026-12-21

GitHub Release only. The installed CLI and full-source `review.py` both export the new surface evidence columns. Schema 1.0, comparison exit codes and gate policy are unchanged; no PyPI publish or moving Action tags.

### Added

- [NIST FTC/STC AP242 对照](docs/verification/nist-ftc-stc.md)记录五组名义同几何样例与十次自比，分开报告装配配对、拓扑、未测和采样超限，不改变门禁。 另附 10 号样例的离线 B-rep 见证点与配准对采样偏差的影响。
- 已保存的 schema 1.0 报告可用 `export-csv --surface-evidence` 增加拓扑和采样表面证据列，区分未超限、超限和未测量；旧 CSV 格式、报告与门禁都不变。安装 CLI 和源码 `review.py` 均支持。
- [历史 AS1 跨 CAD 对照](docs/verification/as1-stepnet.md)：公开样例哈希、两次自比、一次跨导出与齿轮箱对照；分开解释拓扑计数、采样表面、实例匹配和门禁原因。

### Changed

- README 的发布入口补充 wheel 安装、校验与完整源码样例；历史 3D 报告中的版本号不会被当作当前安装版本。（[#20](https://github.com/jokerjokerx/stepdiff/pull/20)）

### Fixed

- Markdown 审阅会列出未确认变更却触发门禁的配对件。表面未完成时区分已记录的空导入拓扑、无面和原因未确定（无可用测值），不会把未测当成偏差为零；比较与门禁规则不变。
- CAD 工作流按每个原 STEP 路径列出实际生成的报告，不再指向不存在的固定热力图文件名。错误项只列实际生成的文件。
- `init --no-workflow` 的提示只说明本地配置，不再要求提交未生成的工作流；两种模式都指出运行比较的目录。（[#20](https://github.com/jokerjokerx/stepdiff/pull/20)）
- 初始化先检查请求的策略和工作流路径；同名目录、非目录父路径或断开的链接会在写模板之前返回错误。正常已有文件保持默认跳过。（[#21](https://github.com/jokerjokerx/stepdiff/pull/21)）
- 在 3D 报告中选择新增或删除件、切到不包含它的一侧时，提示该零件所在版本以及如何切回；对比数据、几何和门禁均不变。
- 3D 视图内的偏差图例不再遮住零件状态或切换提示；较窄屏幕上下排列。
- 3D 报告只对改形零件应用一次基线对齐；避免在叠加视图中夸大位置偏差。几何指标、装配位移和门禁判定不变。
- 当无法完成某项几何检查导致门禁阻断时，3D 报告保留阻断零件、原因和缺少网格的提示，不把它误当成可忽略的未变化件。
- 顶点预算不足而没有完整三角面时，3D 报告不再把散点连成不存在的面；选中零件时会说明当前视图没有可渲染的网格。
- 生成的 CAD 工作流在 runner 临时目录写报告，不再清理 checkout 中可能含有受跟踪 STEP 文件的 `stepdiff-out/`。门禁和 `stepdiff-reports` 工件不变；自定义分析步骤可读取 `report_dir` 输出。

## [0.2.0] - 2026-12-19

本版发布在 GitHub Releases，不发布到 PyPI。报告 schema 仍为 `1.0`，`compare` 退出码仍为 **0 / 2 / 3**（通过 / 策略门禁失败 / 错误）。旧 `v0.1.0` 和 Action 标签 `@v1` 不会移动；在现有 CAD 库中更新模板前先比对内容，普通 `init` 不覆盖已有文件。

### Added

- 从已有的 schema 1.0 JSON 报告导出零件变更清单：`stepdiff export-csv report.json -o changes.csv`。每个变更实例一行，含变更类型、前后路径与门禁原因；`--only-gated` 只列阻断项。不需要原 STEP，不重新计算几何或判定门禁。CSV 使用 UTF-8 BOM，拒绝覆盖现有文件。成功导出的退出码为 **0**，不代表原比较通过；`compare` 原有的 **0 / 2 / 3** 约定不变。（[#3](https://github.com/jokerjokerx/stepdiff/pull/3)）
- `stepdiff verify-inputs report.json --base old.step --head new.step` 核对给定文件的原始字节与存档报告是否一致。可只核对一侧；指定侧均匹配时退出 **0**，不匹配为 **1**，无法核对为 **3**。它不读取报告中的旧路径，不验证报告出处，也不重新判断几何门禁。（[#4](https://github.com/jokerjokerx/stepdiff/pull/4)）
- 完整源码中的 `python review.py` 提供同一套 `export-csv` 和 `verify-inputs`：只用 Python 3.11+ 标准库，无需 pip 或 CAD 内核。它审阅已有报告，不能生成新的几何比较。（[#7](https://github.com/jokerjokerx/stepdiff/pull/7)）
- 离线 3D 报告支持键盘审阅：Tab 聚焦视图后，方向键旋转、Shift+方向键平移、+/− 缩放、Home 适应当前可见零件，Tab 可离开。README 首屏可[直接打开齿轮箱示例](https://jokerjokerx.github.io/stepdiff/examples/demo/diff_3d.html)，也保留离线 ZIP 入口。（[#9](https://github.com/jokerjokerx/stepdiff/pull/9)、[#13](https://github.com/jokerjokerx/stepdiff/pull/13)、[#14](https://github.com/jokerjokerx/stepdiff/pull/14)）

### Changed

- `stepdiff init` 生成的工作流将只读几何比较与发布评论分为两个任务；同仓 PR 可发布评论，fork PR 从 Actions 查看报告。普通 CAD 仓库无需 Python 打包文件，新模板从固定的官方发行提交安装引擎。普通 `init` 不覆盖已有模板。（[#11](https://github.com/jokerjokerx/stepdiff/pull/11)、[#12](https://github.com/jokerjokerx/stepdiff/pull/12)）
- **Composite Action 的兼容性变化**：从所选 Action 提交安装引擎，不再从 PyPI 安装同名包。`stepdiff-version` 从“另选发行版本”改为“精确核对该提交的包版本”；应以调用方的 `uses:` 完整提交 SHA 选择实现。旧 `@v1` 不含此修复，见 [README 固定版本示例](README.md#github-actions-工作流)。（[#14](https://github.com/jokerjokerx/stepdiff/pull/14)）

### Fixed

- `compare` 和 `empty_baseline` 的报告路径与 STEP 输入、策略文件或另一份报告冲突时，退出 **3**，不写任何报告；链接指向同一文件也会被识别。仍可将同一模型与自身比较，以及覆盖独立的旧报告。（[#1](https://github.com/jokerjokerx/stepdiff/pull/1)）
- 两种比较命令会在替换旧报告前检查所有目标并暂存全部输出。目标不合法或暂存失败时保留已有报告；最终按文件逐个替换，不是跨文件原子事务。（[#17](https://github.com/jokerjokerx/stepdiff/pull/17)）
- Windows 的默认重定向输出可正确显示中文 CLI 帮助；Git 换行转换不会再改写随库演示 STEP，因而不会让未动过的样例误报字节不匹配。（[#5](https://github.com/jokerjokerx/stepdiff/pull/5)）

### Testing

- 包安装和 CLI 测试覆盖 Ubuntu 24.04 与 Windows Server 2025 的 Python 3.12；另用 Python 3.11 在只含 CAD 输入的调用目录运行真正的 composite Action，检查门禁状态和三类报告。（[#2](https://github.com/jokerjokerx/stepdiff/pull/2)、[#5](https://github.com/jokerjokerx/stepdiff/pull/5)、[验证记录](https://github.com/jokerjokerx/stepdiff/actions/runs/50444339647)）
- 专用 Ubuntu 无头 Chrome 用软件 WebGL 打开本地 HTML；验证实际画面、鼠标与键盘操作、无变更及空几何场景。该任务不能靠跳过用例通过，不代表所有显卡或浏览器兼容。（[#8](https://github.com/jokerjokerx/stepdiff/pull/8)、[验证记录](https://github.com/jokerjokerx/stepdiff/actions/runs/50443683364)）

- [合成装配审阅矩阵](docs/review-matrix.md) 记录 11 个可复现配置及同形件身份的已知边界，不作为第三方 CAD 或实物适配的验证。（[#16](https://github.com/jokerjokerx/stepdiff/pull/16)）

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

[Unreleased]: https://github.com/jokerjokerx/stepdiff/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/jokerjokerx/stepdiff/releases/tag/v0.2.1
[0.2.0]: https://github.com/jokerjokerx/stepdiff/releases/tag/v0.2.0
[0.1.0]: https://github.com/jokerjokerx/stepdiff/releases/tag/v0.1.0
