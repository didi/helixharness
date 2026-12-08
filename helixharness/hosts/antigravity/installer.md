# Antigravity (Preview)

## Install from GitHub / 从 GitHub 安装

Run one of the following clone commands outside your application repository. Choose the branch that contains the version you want to test. 在业务项目目录之外，根据要安装的版本选择一条克隆命令。

**Main / 主线版** — Use once Antigravity support is merged into `main`. Antigravity 支持合入 `main` 后使用。

```sh
git clone --depth 1 --branch main https://github.com/didi/helixharness.git helix-source
cd helix-source
```

**Preview branch / 预览分支** — To test the Antigravity changes before the merge, use this branch. 合入前试用 Antigravity 功能时使用。

```sh
git clone --depth 1 --branch feature/antigravity-1.2.0 https://github.com/didi/helixharness.git helix-source
cd helix-source
```

Run the following commands inside the cloned `helix-source` directory. If you already have the desired branch checked out, run them from its repository root. 进入刚克隆的 `helix-source` 目录后执行以下命令。已有对应分支源码时，直接在仓库根目录执行。

```sh
python helixharness/hosts/antigravity/install.py
agy plugin list --json
```

Use Python 3.10+ (on Linux, use `python3` if needed), Git and `agy` on PATH. The installer prepares a temporary copy with tool declarations for the Antigravity agents, validates it and installs it.

安装器需要 Python 3.10+、Git 和 PATH 中的 `agy`。Linux 可用 `python3`。安装器在临时副本中为 Antigravity 角色生成工具声明，校验后安装。

Verify that `helix` reports `enabled: true`. 确认列表中的 `helix` 已启用。

Open the target Git repository in Antigravity and start a new conversation. Type `/helix-` and select a skill from the suggestions. The enabled plugin is named `helix`. Its nine command skills use `/helix-<command>`. Run `/helix-init` to initialize the repository, then `/helix-propose <feature> <requirement> --loop` for the single-repository workflow. The runtime binds the installed plugin root and keeps the project as the working directory.

在 Antigravity 中打开目标 Git 仓库并新建对话。输入 `/helix-`，从补全列表选择命令，再填写参数。九个命令入口使用 `/helix-<命令>`，例如 `/helix-status`。更新本地分发后重新安装并新开会话。该 Preview 通过命令推进阶段，项目 hooks、使用统计和插件内升级尚未接入。
