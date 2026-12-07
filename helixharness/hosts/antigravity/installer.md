# Antigravity CLI / App (Preview)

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
agy plugin validate ./helixharness
agy plugin install ./helixharness
agy plugin list --json
```

Verify that `helix` reports `enabled: true`. 确认列表中的 `helix` 已启用。

The CLI and desktop App use the same local installation. Start an interactive CLI session in the target Git repository, or open that repository as a project and start a new chat in the App. Type `/helix-` and select a skill from the suggestions. The enabled plugin is named `helix`. Its nine command skills use `/helix-<command>`. Run `/helix-init` to initialize the repository, then `/helix-propose <feature> <requirement> --loop` for the single-repository workflow. The runtime binds the installed plugin root and keeps the project as the working directory.

CLI 与桌面 App 共用本地安装。在目标 Git 仓库启动交互式 CLI，或在 App 中打开该仓库并新建对话。输入 `/helix-`，从补全列表选择命令，再填写参数。九个命令入口使用 `/helix-<命令>`，例如 `/helix-status`。更新本地分发后重新安装并新开会话。该 Preview 通过命令推进阶段，项目 hooks、使用统计和插件内升级尚未接入。
