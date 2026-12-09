---
name: helix-init
description: "HelixHarness 初始化入口。默认初始化单服务仓库；传入 --workspace 时初始化多仓 workspace，并生成 workspace registry 与服务关系基线。"
---

以宿主加载本 Skill 的实际目录为锚点，向上四级确定 plugin_root。完整执行该根目录下的 `hosts/antigravity/runtime.md` 并校验入口绑定，再按投影完整执行 `commands/init.md`，原样传入用户参数。在用户的项目根目录运行工作流。
