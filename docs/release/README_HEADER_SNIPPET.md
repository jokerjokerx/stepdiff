# README Header Snippet（发布用）

> 这是发布文案草稿，不代表 PyPI 已经发行同名包。只有确认官方包已发布、全新环境安装和对应用例均通过后，才添加 PyPI 徽章和包名安装步骤。以下片段目前使用源码安装。

<!-- ===== 可粘贴片段开始 ===== -->

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/jokerjokerx/stepdiff/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/jokerjokerx/stepdiff/python-tests.yml?branch=main&label=CI)](https://github.com/jokerjokerx/stepdiff/actions/workflows/python-tests.yml)

**在线 Demo**：[交互式 3D 差异报告](https://jokerjokerx.github.io/stepdiff/examples/demo/) · [直达 diff_3d.html](https://jokerjokerx.github.io/stepdiff/examples/demo/diff_3d.html)

从源码安装并运行示例（请在虚拟环境中运行；demo 按设计返回退出码 `2`）：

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
