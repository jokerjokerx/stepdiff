# README Header Snippet（发布用）

> 用途：把下方片段粘贴到主 `README.md` 顶部（`# STEP-Diff` 标题之后、正文之前）。占位符 `jokerjokerx` 先由 owner 替换为真实 GitHub 用户名；**owner 替换后由 lead/owner 粘贴，docs-qa 未改主 README**。
>
> 说明：徽章依赖 PyPI 发布、公开仓库与 GitHub Actions；首次发布前或徽章缓存未刷新时可能显示 `no data` / `no status`。`CI` 徽章指向仓库现有的 `.github/workflows/stepdiff.yml`（PR 门禁工作流）。`uses: ...@v1` 需要根目录 `action.yml` 已就绪、已推 `v1` tag 并在 GitHub Marketplace 上架后可用。发布 0.1.0 前，请先把本文件与主 README 中的 `jokerjokerx` 替换为真实 owner（见 `RELEASING.md`）。

<!-- ===== 可粘贴片段开始 ===== -->

[![PyPI version](https://img.shields.io/pypi/v/stepdiff.svg)](https://pypi.org/project/stepdiff/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/jokerjokerx/stepdiff/blob/main/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/stepdiff.svg)](https://pypi.org/project/stepdiff/)
[![CI](https://img.shields.io/github/actions/workflow/status/jokerjokerx/stepdiff/stepdiff.yml?branch=main&label=CI)](https://github.com/jokerjokerx/stepdiff/actions/workflows/stepdiff.yml)

**在线 Demo**：[交互式 3D 差异报告](https://jokerjokerx.github.io/stepdiff/examples/demo/) · [直达 diff_3d.html](https://jokerjokerx.github.io/stepdiff/examples/demo/diff_3d.html)

安装：

```bash
pip install stepdiff
```

30 秒 Quickstart（先克隆仓库，或把以下路径换成你自己的 STEP 文件；demo 按设计返回退出码 `2`）：

```bash
git clone https://github.com/jokerjokerx/stepdiff.git
cd stepdiff
python -m pip install .

stepdiff compare examples/demo/base.step examples/demo/head.step \
  --policy examples/demo/.stepdiff.toml \
  --json report.json --md pr_comment.md --html diff_3d.html
# 预期退出码 2：demo 故意包含 1 项门禁失败（0 通过 / 2 门禁失败 / 3 错误）。
# 只想生成报告、不被退出码阻断，可在 compare 后加 --allow-fail。
```

**GitHub Actions**：普通 CAD 仓库可使用 [当前源码中的 `stepdiff init` 模板](https://github.com/jokerjokerx/stepdiff#github-actions-工作流)。旧 `@v1` 的 composite 安装逻辑依赖 PyPI 上的同名包，不应作为即用示例；采用更新的 composite 时应选用包含修复的已审阅完整提交 SHA。

<!-- ===== 可粘贴片段结束 ===== -->
