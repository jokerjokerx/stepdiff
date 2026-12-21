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
- **10 未决：** 与 NIST 的名义几何描述相比，配对实体报告出较大采样偏差；交换基线/新版后，配对实体仍为 4.423594 mm > 0.159389 mm。没有独立面级对齐或设计基准证明，不能据此确定差异来自两份导出、匹配或距离计算，也不能确认导入的形状几何等价。07/08/09 的已配对实体未超限也不证明等价或完整覆盖。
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
