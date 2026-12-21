# 发布手册（RELEASING）

> **v0.2.1 与 v0.2.0 均只发 GitHub Release**：从验证通过的合并提交构建并核对 wheel、sdist 与 SHA-256 清单，建立对应 GitHub 发行版。不移动已有 Git 标签（包括 `v0.2.0`、`v0.1.0` 和 `v1`），不运行下面的 TestPyPI、PyPI 或 Marketplace 发布步骤。以下正文为 v0.1.0 的历史流程。

本手册面向 **stepdiff 0.1.0 的首次公开发布**，读者是仓库 owner。命令在项目根目录（`pyproject.toml` 所在目录）以 Windows PowerShell 为主（本机实测环境：Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1）；`python` 指 Python >= 3.11 解释器，本机可用 `C:\Python314\python.exe` 或等价方式调用。Linux / macOS 下把 `\` 路径分隔符、`.venv\Scripts\python.exe` 换成对应写法即可。`jokerjokerx` 是 GitHub owner 占位符，发布前须替换成真实用户名。

> **对外动作必须由 owner 亲自完成**：`git commit`（尤其首次公开仓库）、`git push`、创建公开仓库、GitHub Release、Pages 公开、Marketplace 上架、TestPyPI / PyPI 上传都是对外且（多数）不可逆的操作，必须由 owner 登录并明确同意后执行；**lead / agent 不代做**。执行前逐条核对账号、仓库名、版本号与命令目标。
>
> **安全**：DeepSeek API key 曾在聊天中明文出现——发布前请到 DeepSeek 控制台**轮换 / 吊销**该 key 并重新生成；检查仓库、日志、命令历史中不要带入旧 key。任何 PyPI / GitHub token **只在本地交互式提示中输入**，不要贴到聊天 / issue、不要写入任何文件、不要放进命令行参数或 URL；上传后如怀疑泄露立即撤销并重新签发。优先使用 PyPI OIDC Trusted Publishing（见下文与 `docs/release/publish-pypi.yml.example`）。

**推荐执行顺序**：预检 → Git 初始化并提交占位版本 → 占位符替换并提交 → 构建 / twine check / 隔离 venv 冒烟 → 创建公开仓库并 push → tag `v0.1.0` 与 GitHub Release → TestPyPI → PyPI → GitHub Pages → Marketplace（`v1`）→ 发布后传播。

## 0. 发布前预检（全部确认后再动手）

- [ ] 版本：`pyproject.toml` 中 `version = "0.1.0"`，`CHANGELOG.md` 有 `## [0.1.0] - 2026-12-17`。
- [ ] 包名：PyPI 包名 `stepdiff` 已确认可用（lead 核实）；上传前在 PyPI 再确认无同名项目 / 同版本占用。
- [ ] 许可证：MIT（`LICENSE` 与 `pyproject.toml` 元数据一致）。
- [ ] `[project.urls]`：此时仍使用 `jokerjokerx` 占位；替换后应与真实 GitHub owner 及仓库名 `stepdiff` 一致。
- [ ] 测试：发布候选已通过全量 **105 项 pytest**（lead 统一结果）；本次文档任务与发布预检不重新改动代码或测试。
- [x] 配套文件：根目录 `action.yml`（Marketplace composite Action）与 `docs/release/publish-pypi.yml.example`（PyPI OIDC Trusted Publishing 模板）已由 release-action 生成，并通过 lead 的 YAML 解析、PR marker 评论 / 退出码逻辑与受保护 workflow 哈希校验（`.github/workflows/stepdiff.yml` 与 `src/stepdiff/assets/stepdiff.yml` 字节一致、未改动）；owner 发布前只需把 OIDC 模板复制为 `.github/workflows/publish-pypi.yml`、在 PyPI 登记 Trusted Publisher、并把 `action.yml` 提交到 `main`（见第 6、8 节）。composite action 与 OIDC 交换尚未在真实 GitHub runner 实跑，首个 release / PR 即冒烟。
- [ ] 演示与文档：`examples/demo/report.json`、`pr_comment.md`、`diff_3d.html` 为当前最终代码生成，且 `examples/demo/index.html` 跳转页已就位；demo 的 `compare` **按设计返回退出码 2**。
- [ ] 安全：DeepSeek key 已在 DeepSeek 控制台轮换；仓库无 `.env`、`*.pem`、私钥、历史 token / 凭证。
- [ ] 账号：owner 已登录 GitHub（CLI 或网页）与 TestPyPI / PyPI，开启 2FA，并明确同意执行接下来的公开 / 上传动作。

## 1. Git 初始化与占位版本提交

> 先以占位状态 commit，再执行第 2 节的占位符替换，替换 diff 清晰且可回退。**先 commit 再替换。**

```powershell
# 首次使用 Git 且尚未配置身份时（已配置可跳过）
git config user.name "你的名字"
git config user.email "you@example.com"

git init -b main
git add .
git status --short
```

提交前核对 `git status --short`，并确认：

- `dist/`、`build/`、`*.egg-info/` 等构建产物被 `.gitignore` 忽略（如存在）。
- `examples/demo/report.json`、`examples/demo/pr_comment.md`、`examples/demo/diff_3d.html` **三个产物必须被放行**（`.gitignore` 中应有 `!` 例外）；`examples/demo/index.html` 也必须在待提交列表中。可用下面的命令提前确认：

```powershell
git check-ignore -v dist\stepdiff-0.1.0-py3-none-any.whl examples\demo\report.json examples\demo\pr_comment.md examples\demo\diff_3d.html examples\demo\index.html
```

  预期（`-v` 会打印“最后命中的规则”，包括放行用的取反规则）：`dist\...whl` 打印一条普通忽略规则（`dist/`）；三个演示产物打印的是 `.gitignore` 中以 `!` 开头的取反规则（`!examples/demo/report.json`、`!examples/demo/pr_comment.md`、`!examples/demo/diff_3d.html`），表示它们被显式放行、是正确现象而非仍被忽略；`index.html` 不匹配任何忽略规则，故无输出。最权威的确认是 `git status --short`（或 `git add -A -n` 干跑）：`examples/demo/` 下文件（含报告三件套与 `index.html`，以及 base/head/policy/README 源文件）显示为待新增（`??` / `A`），而 `dist/`、根目录 `report.json`、`pr_comment.md`、`diff_3d.html` 等不出现。若 `git status` 里三个演示产物仍不出现（被忽略），先在 `.gitignore` 加例外后再 `git add .`：

```gitignore
!examples/demo/report.json
!examples/demo/pr_comment.md
!examples/demo/diff_3d.html
```

- 版本库中**不得**出现 `.env`、`*.pem`、`*.key`、私钥、真实 token、`stepdiff-out/`、`.pytest_cache/`、`__pycache__/`、临时 `.venv-*` 等。发现后先删除 / 加入 `.gitignore`，不要提交。
- 确认无误后创建占位版本 commit：

```powershell
git commit -m "chore: import stepdiff 0.1.0 (owner placeholders)"
```

## 2. 占位符替换（一行 PowerShell，先 commit 再替换）

确认第 1 节的占位 commit 已完成、工作区干净。把命令中的 `<真实owner>`（含尖括号）整体替换为实际 GitHub 用户名后执行；该命令会修改它命中的 `*.toml,*.md,*.yml,*.html` 文件（包括 README、docs、工作流、`action.yml`、`index.html` 与本文件；**会覆盖现有文件，是预期行为**）：

```powershell
Get-ChildItem -Recurse -File -Include *.toml,*.md,*.yml,*.html | Where-Object { $_.FullName -notmatch '\\.git\\' } | ForEach-Object { (Get-Content $_.FullName -Raw) -replace 'jokerjokerx','<真实owner>' | Set-Content $_.FullName -NoNewline }
```

替换后立即检查并提交：

```powershell
git diff --stat
git diff
# 检查是否还有残留占位符（输出为空即完成；git grep 无匹配时退出码 1 属正常）
git grep -n "jokerjokerx" -- .
```

- 注意 `-Include` 列表不含 `.example` 等后缀：若 `docs/release/publish-pypi.yml.example` 或其他文件仍有占位符，请手工替换；可用 `git grep -n "jokerjokerx" -- '*.example'` 检查（该文件需已被 Git 跟踪）。
- 抽查关键位置：`pyproject.toml` 的 `[project.urls]`、`README.md`、`CHANGELOG.md`、`.github/workflows/stepdiff.yml`、`action.yml`、`examples/demo/index.html`、`docs/release/README_HEADER_SNIPPET.md`，均应为真实 owner 且 URL 指向 `https://github.com/<owner>/stepdiff` 与 `https://<owner>.github.io/stepdiff/...`。
- 若在此步骤之前已经运行过构建，请先删除 `dist\`、`build\`、`*.egg-info` 再重新构建（确保 wheel 元数据里的 `project.urls` 是真实 owner）。

```powershell
git add -A
git commit -m "docs: replace GitHub owner placeholder"
git status --short
```

## 3. 本地构建、twine check 与隔离 venv 冒烟

```powershell
python -m pip install --upgrade build twine
python -m build
twine check dist/*
```

- 若提示找不到 `twine`，改用 `python -m twine check dist/*`。
- 预期：`dist\` 生成 sdist 与 wheel（如 `stepdiff-0.1.0-py3-none-any.whl`）；`twine check` 对每个产物打印 `PASSED`。构建日志/元数据中不得含占位符 `jokerjokerx`。
- **隔离 venv 冒烟**（继承系统 site-packages 中的 OCP/numpy/scipy，避免重装重依赖；从 wheel 安装而非 editable 源码）：

```powershell
python -m venv .venv-release --system-site-packages
$wheel = (Get-ChildItem dist\stepdiff-0.1.0-*.whl | Select-Object -First 1).FullName
$wheel
.\.venv-release\Scripts\python.exe -m pip install --no-deps $wheel
```

  > 等价的通配写法（bash / 会展开通配符的 shell）：`pip install --no-deps dist/*.whl`；在 cmd 中可写 `.venv-release\Scripts\python.exe -m pip install --no-deps dist\*.whl`。Windows PowerShell 对原生命令不展开 `*.whl`，故上面用 `$wheel` 显式解析路径。

```powershell
# 确认导入的是 venv 内的 wheel，而不是项目 src（可选）
& .\.venv-release\Scripts\python.exe -c "import stepdiff; print(stepdiff.__file__)"

# 在项目外目录运行，避免当前目录/全局 editable 干扰
$root = (Get-Location).Path
Push-Location $env:TEMP
& "$root\.venv-release\Scripts\stepdiff.exe" --version
# 预期输出：stepdiff 0.1.0

& "$root\.venv-release\Scripts\python.exe" -m stepdiff compare `
  "$root\examples\demo\base.step" "$root\examples\demo\head.step" `
  --policy "$root\examples\demo\.stepdiff.toml" `
  --json "$root\.venv-release\smoke.json" `
  --md "$root\.venv-release\smoke.md" `
  --html "$root\.venv-release\smoke.html"
Write-Host "exit=$LASTEXITCODE"
# 预期 exit=2：demo 按设计有 1 项门禁失败（Bracket Hausdorff 2.9674 mm > tolerance 0.0604 mm）
Pop-Location

$report = Get-Content .venv-release\smoke.json -Raw | ConvertFrom-Json
"status=$($report.summary.status)"
# 预期 status=fail；$report.summary.gate.reasons 应含 Bracket 的 Hausdorff 2.9674 mm > tolerance 0.0604 mm
```

- 任何一步得到 exit 0 / 3（而非预期的 2）、`stepdiff --version` 不是 `0.1.0` 或 smoke 报告不是 `fail`：**停止发布**，排查后再继续。
- 清理临时 venv（不要提交它；若 `.gitignore` 未覆盖，尤其要删除）：

```powershell
Remove-Item -Recurse -Force .venv-release
git status --short   # 不应出现 .venv-release、smoke.* 等待提交文件
```

## 4. 创建公开仓库并 push（对外动作，需 owner 登录并明确同意）

先确认当前分支为 `main`、工作区干净，并已按第 2 节完成占位符替换。

**方案 A：`gh` CLI 一条命令（会创建公开仓库并 push 当前分支）**

```powershell
gh repo create stepdiff --public --source=. --remote=origin --push
```

**方案 B：网页建空仓库后再 push**

1. 在 GitHub 网页创建名为 `stepdiff` 的 **Public** 仓库；**不要**勾选添加 README、`.gitignore` 或 license（避免与本地初始提交冲突）。
2. 回到本地项目根目录：

```powershell
git remote add origin https://github.com/jokerjokerx/stepdiff.git
git push -u origin main
```

- 若已执行占位替换，上述远程 URL 中应为真实 owner；**绝不要把 token 嵌进 remote URL**，认证走 owner 登录态 / Git Credential Manager / `gh auth login`。
- push 后打开 `https://github.com/jokerjokerx/stepdiff` 核对：仓库为 Public、默认分支 `main`、`LICENSE`/README/CHANGELOG/RELEASING/examples/demo 产物均在；仓库页出现本仓库文件。
- 仓库的 Actions 默认可用；`.github/workflows/stepdiff.yml` 只监听 `pull_request`，推 `main` 不会触发它，之后由真实 PR 检验。

## 5. tag v0.1.0 与 GitHub Release

```powershell
git tag -a v0.1.0 -m "stepdiff v0.1.0"
git push origin v0.1.0
gh release create v0.1.0 --title "stepdiff v0.1.0" --notes-file CHANGELOG.md
```

- `--notes-file CHANGELOG.md` 会把 changelog 作为 Release notes；如需精简，可在网页 Release 页面替换为 `0.1.0` 段。也可用 `gh release view v0.1.0 --web` 在浏览器核对。
- 该 tag 用于 Python 包 / 源码版本；Marketplace Action 需要后续单独推 `v1`（见第 8 节）。

## 6. PyPI 发布（必须先 TestPyPI，再正式 PyPI）

优先使用 **PyPI OIDC Trusted Publishing**（无需长期 API token）：

- 发布工作流示例已由 release-action 生成在 `docs/release/publish-pypi.yml.example`（lead 已通过 YAML 解析与触发器 / 权限 / environment 静态自检，但**未在真实 GitHub Actions 跑过**）。owner 启用：把它复制为 `.github/workflows/publish-pypi.yml`，在 TestPyPI 与 PyPI 的 **Publishing → Trusted Publisher** 分别登记 `jokerjokerx/stepdiff`、workflow `publish-pypi.yml`、environment `pypi`，在仓库创建 `pypi` environment，再提交到默认分支；复制为 `.yml` 后需把其中的 `jokerjokerx` 换成真实 owner（第 2 节批量替换不覆盖 `.example`，且复制发生在替换之后）。首次先用 TestPyPI 或手动 `workflow_dispatch` 验证 OIDC 交换；OIDC 未就绪时用下方本地 token 流程回退。
- 在 TestPyPI 与 PyPI 的 **Account → Publishing → Add a pending publisher** 中分别登记 GitHub owner / repo（`jokerjokerx/stepdiff`）、workflow 文件名与 environment，必须与工作流完全一致；由 GitHub Actions 触发上传。
- 若 OIDC 尚未就绪，使用下方的本地 token 流程作为回退。

**Token 方式（用户名填 `__token__`，token 只在 twine 的隐藏提示中输入；不要写入文件 / 命令参数 / 命令历史 / 聊天）**

1. 在 <https://test.pypi.org>（独立账号）创建仅限项目 `stepdiff` 的 API token；上传到 TestPyPI：

```powershell
twine upload --repository testpypi dist/*
# 若 twine 不在 PATH：python -m twine upload --repository testpypi dist/*
# 交互式提示时 Username 输入 __token__，Password 输入 TestPyPI token（不显示、不落盘）
```

2. 用隔离 venv 从 TestPyPI 安装验证（`--extra-index-url https://pypi.org/simple` 用于从正式 PyPI 获取依赖）：

```powershell
python -m venv .venv-testpypi
.\.venv-testpypi\Scripts\python.exe -m pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple stepdiff==0.1.0
.\.venv-testpypi\Scripts\stepdiff.exe --version
# 预期输出：stepdiff 0.1.0
# 可选：在仓库根目录用该 venv 的 stepdiff 再跑一次 demo compare，预期 exit 2
Remove-Item -Recurse -Force .venv-testpypi
```

3. TestPyPI 安装 / 冒烟通过后，上传正式 PyPI（在 <https://pypi.org> 创建 `stepdiff` 项目的 API token；同样只在提示中输入）：

```powershell
twine upload dist/*
# 若 twine 不在 PATH：python -m twine upload dist/*
```

4. 正式 PyPI 验证：

```powershell
python -m venv .venv-pypi
.\.venv-pypi\Scripts\python.exe -m pip install stepdiff==0.1.0
.\.venv-pypi\Scripts\stepdiff.exe --version
Remove-Item -Recurse -Force .venv-pypi
```

  打开 `https://pypi.org/project/stepdiff/0.1.0/` 核对元数据、README、`[project.urls]` 与 105 项测试对应的版本说明。

- **版本不可变**：上传后的版本/文件不可覆盖；若发现打包或元数据问题，提升版本号（如 `0.1.1`）重新构建并重走 TestPyPI，不要试图重传 `0.1.0`。临时 token 用完可撤销；泄露立即撤销并重新签发。

## 7. GitHub Pages（在线 3D Demo）

1. GitHub 仓库 → **Settings → Pages → Build and deployment**。
2. Source 选 **Deploy from a branch**；Branch 选 **main**，Folder 选 **/ (root)**；**Save**。
3. 等待 Pages 部署（首次约几十秒到几分钟；可在 Actions 的 `pages build and deployment` 查看）。
4. 验证：
   - 落地页（`examples/demo/index.html` 内 `meta refresh` 0 秒跳转到 `diff_3d.html`）：`https://jokerjokerx.github.io/stepdiff/examples/demo/`
   - 直链：`https://jokerjokerx.github.io/stepdiff/examples/demo/diff_3d.html`
5. 确认 `index.html` 已在 `main` 分支（`https://github.com/jokerjokerx/stepdiff/blob/main/examples/demo/index.html`），且 `canonical` 已替换为真实 owner。若 404，先核对 Pages 设置、部署状态与 `main` 分支内容。

## 8. GitHub Marketplace 上架（Action）

> **当前状态**：历史 `v1` 已存在，仍使用依赖 PyPI 同名包的旧安装逻辑。下面的发布命令是维护流程，不是当前可用的下游配置。普通 CAD 仓库请先用[当前 `stepdiff init` 模板](README.md#github-actions-工作流)；升级 composite 时要固定经过审阅、含新安装逻辑的完整提交 SHA，并核对[消费者冒烟测试](.github/workflows/python-tests.yml)。发布 Marketplace 或移动 tag 是独立的维护决定。

1. 发布 Action 版本 tag（与 `v0.1.0` 源码发布 tag 不同）：

```powershell
git tag -a v1 -m "STEP-Diff Action v1"
git push origin v1
```

2. GitHub 仓库 → **Releases → Draft a new release**：选择现有 tag `v1`，填写标题（如 `STEP-Diff Action v1`），勾选 **“Publish this Action to the GitHub Marketplace”**，选择合适分类，接受 Marketplace Developer Agreement，点击 **Publish release**。
3. 核对 Marketplace 列表中 Action 的显示名称、描述、图标/颜色（来自根 `action.yml` 的 `branding`，需符合 Marketplace 规范），并在测试工作流中验证引用：

```yaml
- uses: jokerjokerx/stepdiff@v1
```

（输入、输出、权限以根目录 `action.yml` 与 Action 文档为准；敏感仓库建议改为钉住完整 commit SHA。）
4. 后续修复 Action 时可移动 `v1` tag 到新的提交（`git tag -f v1 <commit>; git push origin v1 --force`），再更新 Release。**该强制推送是对外可见动作，只在 owner 明确同意时做。**

## 9. 发布后传播

- **README 头部片段**：owner 先把 `docs/release/README_HEADER_SNIPPET.md` 中的 `jokerjokerx` 替换为真实 owner，再由 lead / owner 把片段粘贴到主 `README.md` 顶部（`# STEP-Diff` 标题之后）；**docs-qa 未改主 README**。徽章（PyPI 版本、MIT 许可、Python 版本、CI）与在线 Demo 链接在 PyPI 发布与 Pages 上线后才有效，徽章可能因缓存短暂显示 `no data`。
- **发布公告素材**：仓库链接、在线 3D Demo（Pages 落地页 / `diff_3d.html` 直链）、`pip install stepdiff`、demo Quickstart 命令（预期退出码 2）、`uses: jokerjokerx/stepdiff@v1`（Marketplace 上架后）、以及下方的已知限制口径。
- **社区分享**：
  - CadQuery 讨论区 / 论坛的 Show-and-tell：说明 stepdiff 如何做 STEP 装配回归门禁、附在线 Demo 与 Quickstart，邀请用户拿真实 CAD 导出文件反馈误报。
  - 开源硬件 / CAD 社区 Show-and-tell（论坛、Discussions 等）：用同一素材，强调适用场景（PR 门禁、装配 BOM 与几何变动审阅），附 GitHub 仓库与 Demo 链接。
- 可选：在 GitHub 仓库添加 Topics（如 `cad`, `step`, `github-actions`, `cadquery`, `ci`）；为仓库开启 Discussions 收集反馈。
- 传播文案不要超出下面的事实边界。

## 10. 对外口径与已知限制（公告 / README / Release 均照此）

- **测试**：当前已通过 **105 项 pytest**；demo 的 Gearbox 4 → 5 实例结果（`matched=4`：L1=3 / L2=1；`unchanged=1 / changed=1 / moved=1 / renamed=1 / added=1 / removed=0`；Bracket 原位改孔 `moved=false`；Cover 位移 5 mm；Pin 改名且不重叠 moved；Sensor 新增并由 `allow_added` 放行；`compare` 按设计退出码 2）只代表该合成 demo 与已测环境。
- **跨 CAD 假阳性未外部验证**：只在内部合成重导出与英寸往返上测试；SolidWorks / NX / Creo / Fusion 等真实跨 CAD 导出尚未测试，**不要写“已验证跨软件 0 假阳性”**。
- **L3 表面对齐为启发式**：对称 / 退化枚举 + 抽样参考点局部精修，无全局最优证明，可能落入局部极小。
- **环境有限**：实测仅 **Windows 11 + Python 3.14.3 + cadquery-ocp 8.0.1.1**；**ubuntu-latest / GitHub Actions runner / Python 3.11 与真实 GitHub Actions 工作流均未实跑**，Marketplace 上架流程同样需以实际发布结果为准。
- 其他限制（L2 同形歧义、手性签名对无顶点形状退化、单原型 L3 较慢等）见 `README.md`、`docs/VERIFICATION.md` 与 `CHANGELOG.md`。
