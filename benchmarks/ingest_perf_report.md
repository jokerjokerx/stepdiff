# Ingest 性能优化与 CLI 静默化（task-1）

范围：`src/stepdiff/ingest/`、`src/stepdiff/cli.py`、`benchmarks/`、`tests/test_ingest_perf.py`。
未触碰 `src/stepdiff/diff/` 与 `src/stepdiff/reporters/`，无新增依赖，未做 git 提交。

## 1. 问题的根因

以 `benchmarks/bench_200_parts.py` 生成的 200 实例（10 模块 × 20 零件，10610 个 Part 21 实体，0.52 MB）基线：

1. **`canonical_entity_hash` 的 WL 颜色细化是逐字符 Python 循环**：每个实体每轮调用
   `_map_refs(rhs, lambda r: "@" + colors.get(r, "?"))`，对 10610 个 RHS 做 7 轮字符级扫描
   （基线 profile: `_map_refs` 95521 calls / 1.398 s cum，`list.append` 5.12 M calls）。
   且 `analyze_part21` 已做过一次空白规范化，`canonical_entity_hash` 又对全部 RHS 重新
   `_normalize_ws_outside_strings` 一遍（10610 次重复）。
2. **纯 Python 字符扫描器**：`_split_statements`、`_strip_comments`、`_normalize_ws_outside_strings`
   每条语句/每个字符走 Python 循环；22k 次 `_normalize_ws_outside_strings` 调用在基线占 ~0.6 s（profiled）。
3. **`analyze_part21` 实体循环小开销**：每条语句 `re.split(r"[\s(]", st, maxsplit=1)` 重建，
   每个文件重复编译 `_entity_re`。
4. **OCP 成功日志打到 fd 1**：`STEPCAFControl_Writer`（`tests/stepgen.py`）的
   `Statistics on Transfer (Write) ... Write Done` 横幅是 C 层 stdout，不是 Python stdout，
   也不受 logging 配置控制；`stepdiff` 自身的 ingest/CLI 实测 stdout 是 0 字节。
   `Message_Gravity` 是 pybind11 enum，不支持 `<` 比较（必须用 `int(level)` 或相等判断）。
5. **CLI 启动开销**：`import stepdiff.cli` 顶层导入 `diff.engine` → OCP.OCP(~0.68 s) + scipy.optimize(~0.68 s)，
   总 1.606 s；`python -m stepdiff --version` 2.47 s，即使 version/validate/init 根本不需要几何栈。

## 2. 改动文件与内容

| 文件 | 改动 |
|---|---|
| `src/stepdiff/ingest/part21.py` | ① 5 个字符扫描函数改为 C 层正则快路径 + 保留 `*_slow` 参考实现；奇数引号（未闭合字符串）回退慢路径。`_strip_comments` 用组合正则（`'...'` / 孤立 `'` / 已闭合/未闭合 `/*`）精确复刻原扫描器对注释内引号、未闭合注释的行为。② `_map_refs`/`_collect_refs`/`_split_statements`/`_normalize_ws_outside_strings` 去掉逐字符循环；空白规范化用 `\s+`→单空格 + `(?<!\w) | (?!\w)` 删除孤立空格（全 Unicode 区间验证与 `isalnum() or '_'` 等价）。③ 新增 `_tokenize_refs`(+`_slow`)、`_render_refs`：每个 RHS 只解析一次，7 轮细化改为字符串片段 + 颜色查表拼接，不再重扫；`canonical_entity_hash` 只做一次规范化并委托 `_canonical_hash_normalized`；`analyze_part21` 直接调用后者避免二次规范化。④ 实体循环走 `st[0] == "#"` 快路径，正则提升为模块级 `_ENTITY_RE`、`_HEAD_SPLIT_RE`、`_HEADER_STMT_RE`；删除重复 `_STRING_RE`。 |
| `src/stepdiff/ingest/ocp_log.py` (新) | `quiet_ocp_success()` 上下文管理器：把 `Message.DefaultMessenger_s().Printers()` 中阈值低于 `Message_Warning` 的 printer 提到 `Message_Warning`（仅 Trace/Info 被抑制，Warning/Alarm/Fail 真实错误保留），退出（含异常）恢复原级别；OCP 缺失/API 异常时安全 no-op；`int()` 比较避免 enum 不可排序问题。 |
| `src/stepdiff/ingest/xcaf.py` | `_read_xcaf` 的 `ReadFile`+`Transfer` 包在 `quiet_ocp_success()` 内，`IngestError` 分支不变。 |
| `src/stepdiff/ingest/__init__.py` | 导出 `quiet_ocp_success`。 |
| `src/stepdiff/cli.py` | `compare`/`init`/`validate` 的 `diff.engine`、`ingest`、`policy.config`、`reporters`、`models` 导入全部移入函数体；`DiffResult` 仅 `TYPE_CHECKING`；`compare` 的 ingest+compare 包进 `quiet_ocp_success()`；合并 IngestError/PolicyError 的 `_abort` 处理，语义与退出码不变。 |
| `benchmarks/bench_200_parts.py` | 夹具生成 `emit_step` 与比较循环包进 `quiet_ocp_success()`，bench 输出无 OCP 横幅；测量方式不变。 |
| `tests/test_ingest_perf.py` (新) | 10 个测试：5 个快路径 vs 慢参考在 300 随机文本 + 定向边界（注释内引号、未闭合字符串/注释、`''` 转义）逐字符等价；tokenize 回环；WL hash 与参考算法 30 组随机图 bit 级一致；ID 重编号/顺序/空白不变性；OCP 阈值提升与异常恢复；4× 实体粗线性扩展守卫（非绝对耗时）；子进程验证 `import stepdiff.cli` 不拉 OCP/scipy；子进程验证 `stepdiff compare --quiet` stdout/stderr 0 字节且报告生成。 |

## 3. 基准与 profile 前后对比

### bench_200_parts.py 秒数（`benchmarks/baseline_bench.txt` → `benchmarks/after_bench.txt`）

| 场景 | base ingest | head ingest | compare | total |
|---|---|---|---|---|
| identical re-export（前） | 1.27 s | 1.20 s | 0.07 s | 2.55 s |
| identical re-export（后） | 0.44 s | 0.47 s | 0.05 s | **0.96 s** |
| one prototype changed（前） | 1.19 s | 1.24 s | 0.73 s | 3.16 s |
| one prototype changed（后） | 0.37 s | 0.43 s | 0.58 s | **1.39 s** |

（基准 5.00 s 预算两次均通过；compare 耗时由 diff 模块主导，有其他成员并行改动，数值仅供参考。）
夹具生成 0.53 s → 0.46 s（顺带被 quiet 包裹，不再打横幅）。

### cProfile `ingest_step(base_200.step)`（profiled；`profile_before.txt` → `profile_after.txt`）

| 指标 | 前 | 后 |
|---|---|---|
| ingest_step cumtime | 2.825 s | **0.840 s** |
| analyze_part21 cumtime | 2.668 s | **0.638 s** |
| canonical_entity_hash cumtime | 1.981 s | 0.483 s（`_canonical_hash_normalized`） |
| `_map_refs` | 95521 calls / 1.398 s cum / 0.883 tottime | 不再出现在 hot list |
| `_render_refs` | — | 84880 calls / 0.165 s cum |
| `_normalize_ws_outside_strings` | 21220 calls / 0.598 s cum | 10610 calls / 0.085 s cum |
| `_split_statements` | 0.167 s | 0.042 s |
| `_normalize_ws_plain` | — | 22816 calls / 0.027 s |

非 profiled wall（base_200.step 3 次中位数）：`analyze_part21` 0.77–0.91 s → **0.26–0.32 s**；
`ingest_step` ~1.2 s → **0.41 s**。剩余固定开销主要是 OCP `ReadFile`+`Transfer` ~0.07–0.10 s（profiled）
与 84880 次 SHA-1（约 0.10 s）。

### CLI 启动

| 项 | 前 | 后 |
|---|---|---|
| `python -c "import stepdiff.cli"` | 1.606 s | **0.458 s** |
| `python -m stepdiff --version` | 2.47 s | **0.461 s** |
| `python -m stepdiff validate` | — | 0.517 s |
| `-X importtime` 中的 OCP/scipy | OCP.OCP 0.683 s、scipy.optimize 0.682 s | 不再导入（`import stepdiff.cli` → 453 ms） |

### 等价性 / 正确性

- 差分 fuzz：4008 条随机+定向文本 × 5 个函数与原始模块（`%TEMP%\part21_orig.py`）0 差异；
  60 组随机实体图 `canonical_entity_hash` 0 差异。
- 基线哈希完全一致：`base_200.step` → `bd8ee144fe41d3e1bd28d082ec4a08691a888f52a9c33e195e288530acdda0db`；
  `head_moved_200.step` → `00af0c713294d986250735819d7bec231273db0219eca48f3290bd46e36ef804`（entity_count=10610，MM，scale=0.001 不变）。
- `stepdiff compare --quiet --json ...` stdout=0 bytes、stderr=0 bytes，exit 0；
  非 quiet fail 场景 exit=2 且报告正常。
- `pytest -q`：**69 → 79 passed**（新增 10 个），1 个 anyio 弃用 warning，13.17 s。见 `benchmarks/pytest_after.txt`。
  末尾仍有一行 OCP writer 横幅泄漏，来自 `tests/stepgen.py`（写权限外）的 `emit_step`，非本次改动范围。

## 4. 遗留风险

- `tests/stepgen.py` 的其他测试仍会打 `Write Done` 横幅（不在本任务写权限内，未改）；CLI 本身和
  benchmark 已干净。如要全局静默可在 `tests/conftest.py` / `stepgen.py` 的 `write_step` 套
  `quiet_ocp_success()`。
- 快路径仅在引号总数为偶数时启用；奇数引号文本走慢路径保证逐字符等价。
- `_REF_OR_STRING_RE` 快路径只识别 ASCII 数字 `#([0-9]+)`；原始 `isdigit()` 还接受非 ASCII 数字（如阿拉伯-
  印度数字/上标 ²，后者 `int()` 会报错）。STEP AP 文件引用均为 ASCII，实际无影响；若要绝对等价可换 `\d`。
- `quiet_ocp_success()` 在上下文期间修改的是进程级全局 OCP messenger printer 阈值，非线程安全；
  适用于 CLI/单线程 ingest 作业，不适用于并发读 STEP 的多线程服务场景。
- 内部 `_*_slow` 函数与 `_canonical_hash_normalized` 为私有辅助，外部不应依赖。
