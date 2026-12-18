# STEP-Diff / CAD-CI 工程规格说明书 (Engineering Specification)

## 1. 系统定位与核心设计目标
- **定位**：无头（Headless）STEP AP214 / AP242 装配体语义与几何 Diff 引擎，面向 Git PR 审阅与硬件研发 CI/CD 门禁。
- **核心指标**：
  - 中小装配体（≤ 200 零件）单次对比耗时 `< 5s`
  - 同一模型经不同 CAD 软件（SolidWorks / UG NX / Creo / Fusion 360）重导出时 **0% 假阳性误报**
  - 零商业 CAD 软件依赖，纯开源无头容器化运行

## 2. 总体技术架构
```text
stepdiff/
├── ingest/          # Part 21 文本规范化、XDE (XCAF) 装配体树与单位统一解析
├── diff/            # 三级 BOM 对齐、L1/L2/L3 几何拓扑与网格 Hausdorff 差异计算
├── policy/          # .stepdiff.toml 容差门禁与 CI 退出码策略
└── reporters/       # report.json、GitHub PR Markdown 摘要、离线 Three.js 3D 热力图 HTML
```

## 3. 核心算法与关键技术细节
1. **Part 21 规范化与单位统一**：剥离 `FILE_NAME` 时间戳/导出器签名噪音，统一缩放至标准 `mm` 坐标系。
2. **三级 BOM 树对齐**：
   - **L1 精确路径锚定**：按装配路径 + 零件名精确匹配。
   - **L2 刚体不变几何指纹**：对重命名或移动的零件，提取 `体积 + OBB 尺寸 + 主惯性矩` 指纹进行跨名称匹配。
   - **L3 OBB IoU 近邻匹配**：兜底空间包围盒交并比匹配。
3. **L1/L2/L3 分级几何 Diff（避开脆弱的 B-Rep 布尔运算）**：
   - **L1 属性级**：体积、表面积、质心、包围盒变化。
   - **L2 拓扑级**：Face / Edge / Shell 数量变化（对拓扑重划分免疫）。
   - **L3 表面距离级**：轻量三角网格采样 + `scipy.spatial.cKDTree` 计算双向 Hausdorff / Chamfer 距离，生成红/绿 3D 差异热力图。
4. **抗误报双门限**：同时校验绝对容差（如 `0.05 mm`）与相对容差（如 `0.1%`），防止大零件浮点抖动或小零件精度丢失导致误报。

## 4. CLI 规范与 CI 集成
- **CLI 命令**：
  ```bash
  stepdiff compare base.step head.step --policy .stepdiff.toml --json report.json --md pr_comment.md --html diff_3d.html
  ```
- **策略配置（`.stepdiff.toml`）**：支持配置体积漂移阈值、最大表面偏差（Hausdorff）、允许的 BOM 增删规则与忽略零件正则。
- **GitHub Actions 集成**：在 PR 触发时自动运行 `stepdiff compare`，将 `pr_comment.md` 回写至 PR 评论区，并在超出门禁阈值时返回非零退出码阻断合并。

## 5. 推荐技术栈与可复用开源组件
- **语言与运行时**：Python 3.11+
- **CAD 内核**：`cadquery-ocp`（OpenCASCADE 预编译 Wheel，免 C++ 编译）
- **数值与空间计算**：`numpy`、`scipy`（`cKDTree`）
- **CLI 与报告**：`typer` / `rich`、嵌入式 **Three.js**（单文件离线 3D 热力图 HTML）

## 6. 2 周 MVP 里程碑与测试策略
- **Week 1**：完成 `ingest`（XCAF 装配体解析 + 单位统一）与 `L1/L2` 属性/BOM 对齐引擎，跑通 CLI 与 JSON 输出。
- **Week 2**：完成 `cKDTree` 网格差异热力图、Markdown PR 报告、`Three.js` 离线 HTML 视图，以及 **12 类程序化合成真值测试集**（涵盖平移、旋转、倒角微调、孔位偏移、重导出等价性等）。
