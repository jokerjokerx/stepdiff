# NIST FTC → STC：同一名义几何的 AP242 文件为何仍会阻断

[NIST 数据页](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0)说明 STC 06–10 保留对应 FTC 的**名义几何**，简化产品制造信息（PMI，例如公差和基准标注）。这比仅凭文件同名更适合作为负例，但不是逐个导出实体或零件实例的金标准。[官方 ZIP](https://www.nist.gov/document/nist-pmi-step-files)内的说明明确说，这些 STEP 不是无错参考文件，且没有披露各文件的导出软件；比较结果不能用于评价或认证某一家 CAD。

## 实测

预先选定 ZIP 里全部五对同编号的非 `-tg` AP242 文件，分别运行 **FTC → STC**，并且两个输入各自与自身比较（共 15 次，均为默认策略）。FTC08 选择 e2 B-rep 文件，排除包内明确标为仅镶嵌几何的 e1-tg 版。没有按照结果筛除配对，也没有调门禁。

| 编号（AP242 版本 FTC → STC） | 叶实例 FTC → STC / 配对 | 新增 / 删除 | 涉及实例 / 门禁理由 | 配对结果 |
| --- | --- | --- | ---: | --- |
| 06（e2 → e3） | 2 → 1 / 0 | 1 / 2 | 3 / 3 | 只有新增/删除；没有配对表面结论。 |
| 07（e2 → e3） | 3 → 3 / 3 | 0 / 0 | 2 / 3 | 两处拓扑计数不同，其中一个无面复合对象未完成采样；已配对实体 0.045470 mm ≤ 0.312198 mm。 |
| 08（e2 → e3） | 2 → 3 / 1 | 2 / 1 | 4 / 4 | 已配对实体拓扑不同，0.019144 mm ≤ 0.311901 mm。 |
| 09（e1 → e3） | 4 → 2 / 2 | 0 / 2 | 4 / 5 | 两处拓扑不同，其中一个无面复合对象未完成采样；已配对实体 0.014645 mm ≤ 0.284010 mm。 |
| 10（e2 → e2） | 3 → 2 / 1 | 1 / 2 | 4 / 5 | 已配对实体拓扑不同，4.423594 mm > 0.159389 mm。不能用拓扑计数不同解释完。 |

- **文件级：** 五个跨文件对照全部退出 **2**，没有读取/执行错误（退出 3）。门禁原因计数可在同一实例上叠加；新增/删除指 STEP-Diff 展开的未配对叶实例，不是实物 BOM 已增删。
- **自比：** 10 次中 9 次退出 **0**。FTC09 自比退出 **2**：4/4 都配对且未标记变化，但导入的 `Part_1` 两侧面、边、壳、实体和顶点计数均为零，表面检查因无法生成三角面而阻断。OCCT 结构校验标记这个空复合对象为有效；它却没有可采样的面。这里是**检查未完成**，不是对相同字节测量出不同几何，也不是整个 STEP 无效的证明。
- **10 的局部边界与对齐：** 换边仍为 4.423594 mm，但对齐器固定求解顺序再取逆，换边不是独立复验。[下方诊断](#nist-10-几何差异与对齐)证实局部已导入边界不同，默认对齐还放大了全批采样最大值；不能据此归因到某个源 CAD 或导出器。07/08/09 的已配对实体未超限也不证明等价或完整覆盖。
- **审阅优先级：** 先看是否真的配对，再区分未测、拓扑和表面越限。不能因名义设计相同直接放宽默认策略，也不能把阻断数当作误报率。这个实验没有检查 PMI 内容是否正确。

## 复现（Linux / Bash）

Debian 13 x86-64，Python 3.12.16，源码提交 `af951160c532b3767c94b62c403e85874f2e2d63`。安装复现环境：

```bash
git clone https://github.com/jokerjokerx/stepdiff.git
cd stepdiff
git checkout --detach af951160c532b3767c94b62c403e85874f2e2d63
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install . cadquery-ocp==8.0.1.1.0 cadquery-ocp-proxy==8.0.1.1.0 \
  vtk==9.6.2 numpy==2.5.5 scipy==1.18.1 typer==0.29.5 rich==15.0.0
```

从 NIST 下载并核对 ZIP 字节。在此仓库中不分发模型、网格或报告：

```bash
D=$(mktemp -d)
curl -fLsS https://www.nist.gov/document/nist-pmi-step-files -o "$D/source.zip" || exit 1
(cd "$D" && printf '%s  source.zip\n' \
  8fa78429e6d8d9b0d7681d223b6aa9ec98c3772185c55b1a0e3679b21c181911 | sha256sum -c) || exit 1

check() { local expected="$1"; shift; local rc=0; "$@" || rc=$?; test "$rc" -eq "$expected"; }
for row in '06 2 3 0' '07 2 3 0' '08 2 3 0' '09 1 3 2' '10 2 2 0'; do
  read -r id f s self_rc <<< "$row"
  a="nist_ftc_${id}_asme1_ap242-e${f}.stp"
  b="nist_stc_${id}_asme1_ap242-e${s}.stp"
  for name in "$a" "$b"; do
    unzip -p "$D/source.zip" "NIST-PMI-STEP-Files/$name" > "$D/$name" || exit 1
  done
  check 2 stepdiff compare "$D/$a" "$D/$b" --json "$D/$id-pair.json" || exit 1
  check "$self_rc" stepdiff compare "$D/$a" "$D/$a" --json "$D/$id-ftc-self.json" || exit 1
  check 0 stepdiff compare "$D/$b" "$D/$b" --json "$D/$id-stc-self.json" || exit 1
done
check 2 stepdiff compare "$D/nist_stc_10_asme1_ap242-e2.stp" \
  "$D/nist_ftc_10_asme1_ap242-e2.stp" --json "$D/10-reverse-pair.json" || exit 1
```

可从 `summary.counts` 查实例数与配对，`summary.gate.reasons` 查阻断，`parts[].surface.computed` 区分未测与实测。只在 `computed=true` 时读取 `hausdorff_mm`；未计算时记录的零值不是测量。

## NIST 10 几何差异与对齐

同一官方 ZIP、同一引擎提交 `af951160c532b3767c94b62c403e85874f2e2d63` 和上文工具链。用 OCCT 的普通 STEP 读取路径（不是 STEP-Diff 的 XCAF 配对）在每侧都只读到一个有效实体，独立确认了比较对象。10 两边外包尺寸约 **158 × 31 × 75 mm**，几何原点却相差约 **(79, 0, 37.5) mm**；该差异在导入实体自身坐标内，不在装配实例的位置变换（两边均为单位阵）。独立积分的体积 **188,318.068 → 188,312.817 mm³**，面积 **48,531.229 → 48,486.460 mm²**；面/边数 **264/815 → 256/633**。这些数或外框接近不能证明局部形状一致。

用完全相同的双向采样点和距离估计器，只改诊断采用的姿态（未改策略或阈值）。参照点是默认对齐用的每侧 72 个点；全批是报告中参与距离计算的点，10 共 64,678 点。

| 10 的固定对照姿态 | 参照点最大距离（mm） | 全批最大距离（mm） |
| --- | ---: | ---: |
| 仅按外框中心平移，不旋转 | 2.976402 | 3.483004 |
| 仅按体积质心平移，不旋转 | 2.965591 | 3.493815 |
| 默认输出姿态（约旋转 1.164°） | 1.955782 | 4.423594 |

**不是单纯的网格尖刺，也不只是对齐误差。** 对默认结果中 FTC 侧最差的原始采样点（约 `53.867851, 15.000000, -31.229075` mm）直接查未三角化的 OCCT B-rep：它在 FTC 自身边界上。默认姿态下到 STC 边界的最近距离约 **4.419731 mm**；仅按外框中心平移后仍有 **3.479075 mm**，且落在 STC 实体内部。对同一官方 ZIP 的无 PMI AP203 FTC10（仅作第三对照，不当金标准），上述点和两个相隔至少 1 mm 的邻近见证点对齐外框后距其边界约 **0.0000024 mm**。08 对照在默认和外框对心两种姿态下，全批最大分别是 **0.019144 / 0.019364 mm**。08 的整份报告仍可因拓扑和未配对项阻断。

10 的默认姿态降低了稀疏参照点最大误差，却让报告全批最大值比仅平移多 **0.940590 mm**。这说明结果受两种作用影响：已导入实体确有局部边界差异，默认配准也在这对文件上放大了报告数值。独立点查仍使用 OCCT，只核实这些见证点，不证明全局最小刚体配准或精确的全表面 Hausdorff，不能判定哪环导致差异，也不能用于生产适用性或认证。

复跑：[下载诊断脚本](../../benchmarks/nist_ap242_witness.py)，保存到旧引擎 checkout 之外；用上文安装的 Python 和下载好的官方 ZIP 运行（先将脚本路径替换成实际位置）：

```bash
python /path/to/nist_ap242_witness.py "$D/source.zip"
```

脚本不联网，只读取固定哈希 ZIP 中的五个文件，临时提取后自动清理；不会把模型或网格写入仓库、改门禁或改报告。大多数数字是固定算法输出，最末几位可随平台数值实现变化。
