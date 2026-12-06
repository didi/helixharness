---
name: helix-propose
description: "收敛需求并生成 Spec/Tasks；--loop 自动串联至 Archive。"
---

以宿主加载本 Skill 的实际目录为锚点，向上四级确定 plugin_root。完整执行该根目录下的 `hosts/antigravity/runtime.md` 并校验入口绑定，再按投影完整执行 `commands/propose.md`，原样传入用户参数。在用户的项目根目录运行工作流。
