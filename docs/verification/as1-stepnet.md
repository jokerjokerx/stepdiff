# AS1：同名历史装配的两种 STEP 导出，并不是“几何完全相同”的负例

**用途：** 区分「零件实例配上了」「B-rep 面、边、顶点数一致」「采样表面在容差内」。这三个判断不能互换。下表是实际运行 `stepdiff compare` 的结果，不是从文件名或预览图推断的。

| 基线 → 新版 | 策略 / 退出码 | 实际观察 |
| --- | --- | --- |
| AutoCAD → 自身 | 内置默认 / **0** | 18/18 个叶实例均 L1 配对、未变化，无新增或删除 |
| Unigraphics → 自身 | 内置默认 / **0** | 同上。两次自比的 18 个实例均走相同几何快路径，**没有**运行表面采样 |
| AutoCAD → Unigraphics | 内置默认 / **2** | 18/18 配对（0 L1、12 L2、6 L3），无新增或删除。18 个实例均有拓扑计数变化，6 个还超出体积和表面阈值 |
| 仓库齿轮箱 base → head | 演示策略 / **2** | 4 个实例配对、新增 1 个获准的 Sensor；唯一阻断零件为 Bracket：采样表面偏差 2.9674 mm > 0.0604 mm |

## 对照依据

[STEP Tools 的 AP214 样例目录](https://downloads.steptools.com/docs/stpfiles/ap214/index.html)把两个 AS1 文件分别列为 AutoCAD、Unigraphics 的 STEPnet 样例。文件头是 1999 年的 AutoCAD 2000 和 Unigraphics 16.0。对 AutoCAD 这份，[发布方另行列出的产品树](https://steptools.com/docs/stp_aim/stix_asm.html)可不依赖 STEP-Diff 检查数量：28 个产品树节点中有 **18 个叶实例**（1 块底板、2 个支架、6 个螺栓、8 个螺母、1 根杆）。自比输出逐类相符。这不是 18 个独立设计，也不是对另一份文件的逐实例身份标注。

原站下载在本次执行环境返回 503，实际读取的是[固定提交的公开样例镜像](https://github.com/ducflair/fixtures/tree/f98f71698c12e3676d3baa10d2d07022a17db39d/src/step-files/ap214)。两个文件的原始字节 SHA-256 分别与[另一项目预先记录的同名 STEP Tools 样例校验和](https://github.com/tangency-labs/solidcore/blob/79abadee2b9f809c4a414c7090f6e3e67b4780bb/scripts/steptools-corpus.sha256)相符。该清单不是发布方签名。这里不再分发第三方 STEP、网格或可还原形状的报告。

| 本地输入 | 字节数 | SHA-256 |
| --- | ---: | --- |
| as1-ac-214.stp | 83424 | `1bb1a0e55dc4a0169e329529eb520596690f8745077c1bdd2f9fa41fa5a2aa95` |
| as1-ug-214.stp | 73325 | `53c5069f5d6b59435eb32ac743cc82e53bd3607954c94785d989d579d0e29426` |

## 跨文件报告应该怎么看

- **匹配和装配：** 12 个 L2 指纹配对、6 个 L3 包围盒配对。后者全是重复螺栓。名称/路径和放置标记在 18 行上都不同；统计有重叠。这些是匹配器和参考坐标系下的结果，不证明装配工艺移动了 18 件，也不验证每个同型实例的身份。
- **只有拓扑阻断的 12 行：** 8 个螺母、2 个支架、1 块底板、1 根杆。它们均计算了双向采样表面距离，约 0.0095–0.0125 mm，均低于各自阈值。例如支架面数 16 → 12，但表面距离只有 0.0101 mm（阈值 0.1000 mm）。不能把 B-rep 拆面数不同直接解释为改形；采样未超限也不是数学等形证明。
- **另有体积、表面阻断的 6 行：** 全部来自重复螺栓。每个配对的体积从 3436.1170 到 3200.4975 mm³，采样表面距离约 1.5002 mm（阈值 0.0500 mm）。计数是 18 条拓扑原因 + 6 条体积原因 + 6 条表面原因 = **30 条门禁原因**，不是 30 个不同缺陷。
- **结论边界：** 这是一个历史装配的两个导出。没有现代 CAD、工程图公差、设计变更单或外部逐件金标准；不能估计今天的跨 CAD 误报率、推断差异的成因，或据此认证软件／放行生产。

## 复现（Linux / Bash）

实跑环境：Debian 13 x86-64，Python 3.12.16，源码提交 `7485ae7a5c4e13772c6344c907eb53a251074bc0`。下列命令从空目录开始；所有输入与报告放在本地临时目录。优先从原站下载；若不可用，下面固定版本镜像可复现本次使用的字节。

```bash
git clone https://github.com/jokerjokerx/stepdiff.git
cd stepdiff
git checkout --detach 7485ae7a5c4e13772c6344c907eb53a251074bc0
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install . cadquery-ocp==8.0.1.1.0 cadquery-ocp-proxy==8.0.1.1.0 \
  vtk==9.6.2 numpy==2.5.5 scipy==1.18.1 typer==0.29.5 rich==15.0.0

D=$(mktemp -d)
mirror=https://raw.githubusercontent.com/ducflair/fixtures/f98f71698c12e3676d3baa10d2d07022a17db39d/src/step-files/ap214
for f in as1-ac-214.stp as1-ug-214.stp; do
  curl -fLsS "$mirror/$f" -o "$D/$f" || exit 1
done
(cd "$D" && sha256sum -c <<'SUMS'
1bb1a0e55dc4a0169e329529eb520596690f8745077c1bdd2f9fa41fa5a2aa95  as1-ac-214.stp
53c5069f5d6b59435eb32ac743cc82e53bd3607954c94785d989d579d0e29426  as1-ug-214.stp
SUMS
) || exit 1
A="$D/as1-ac-214.stp"; U="$D/as1-ug-214.stp"

# 每条命令独立检查退出码；2 是策略阻断，3 是执行错误。不要加 --allow-fail。
check() { local expected="$1"; shift; local rc=0; "$@" || rc=$?; test "$rc" -eq "$expected"; }
check 0 stepdiff compare "$A" "$A" --json "$D/ac-self.json" || exit 1
check 0 stepdiff compare "$U" "$U" --json "$D/ug-self.json" || exit 1
check 2 stepdiff compare "$A" "$U" --json "$D/ac-to-ug.json" || exit 1
check 2 stepdiff compare examples/demo/base.step examples/demo/head.step \
  --policy examples/demo/.stepdiff.toml --json "$D/gearbox.json" || exit 1
```

报告可在本机检查：`summary.counts` 看配对与变更，`summary.gate.reasons` 看实际阻断，`parts[].topology` 看 B-rep 计数，`parts[].surface.computed / hausdorff_mm / tolerance_mm` 区分快路径与实测采样值。表面距离的单位是 mm，体积是 mm³。
