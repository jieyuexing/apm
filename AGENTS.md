# apm：本 fork 的 Agent 入口

本仓是 [microsoft/apm](https://github.com/microsoft/apm) 的 fork，总仓登记 id `apm`，给总仓装 Skill 用。上游把 `AGENTS.md` 当生成物忽略，本文件是强制跟踪的手写文件，不要用 `apm compile` 覆盖。

## 分支

- `cn`：默认分支，所有定制都在这里，推送后总仓下次安装就会用上，所以检查没过不推。
- `main`：只做上游镜像，不提交。
- 上游发新正式版时，把 `cn` 合到该版本的标签，不跟 `main` 上的未发布提交。暂不向上游提 PR。

## 定制内容

只有一项：项目 `apm.yml` 写了 `x-i18n` 时，部署 Skill 时把原文换成译文。

- 逻辑全部在 `src/apm_cli/integration/skill_locale.py`，行为、登记格式和限制见该文件开头；测试在 `tests/unit/integration/test_skill_locale.py`。
- 上游文件只留调用它的几行。没写 `x-i18n` 的项目，行为必须与官方版相同。
- 查看全部定制：`git diff <上游标签>...cn --stat`。

## 改动与检查

- 代码规则沿用上游：`.github/copilot-instructions.md` 与 `CONTRIBUTING.md`；新模块要登记到 `.apm/architecture/owners/`。
- 推送前跑：
  - `uv run --extra dev ruff check src/ tests/` 与 `uv run --extra dev ruff format --check src/ tests/`
  - `uv run --extra dev python scripts/lint_architecture_boundaries.py --root .`
  - `uv run --extra dev python scripts/check_complexity_ratchet.py --base-ref <上游标签>`
  - `uv run --extra dev python -m pytest tests/unit/install tests/unit/integration -q`
- GitHub Actions 保持关闭；提交用 `jieyuexing@outlook.com`，说明用简体中文。
