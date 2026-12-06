# Antigravity CLI / App (Preview)

From the public repository root, validate and install the plugin subdirectory with Antigravity's native CLI. Use a clean distribution checkout.

```sh
agy plugin validate ./helixharness
agy plugin install ./helixharness
agy plugin list --json
```

The CLI and desktop App use the same local installation. Start an interactive CLI session in the target Git repository, or open that repository as a project and start a new chat in the App. Type `/helix-` and select a skill from the suggestions. The enabled plugin is named `helix`. Its nine command skills use `/helix-<command>`. Run `/helix-init` to initialize the repository, then `/helix-propose <feature> <requirement> --loop` for the single-repository workflow. The runtime binds the installed plugin root and keeps the project as the working directory.

CLI 与桌面 App 共用本地安装。在目标 Git 仓库启动交互式 CLI，或在 App 中打开该仓库并新建对话。输入 `/helix-`，从补全列表选择命令，再填写参数。九个命令入口使用 `/helix-<命令>`，例如 `/helix-status`。更新本地分发后重新安装并新开会话。该 Preview 通过命令推进阶段，项目 hooks、使用统计和插件内升级尚未接入。
