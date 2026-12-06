---
name: helix-bug-fix
description: "修订未归档需求并复用原 Apply 基线。"
---

以宿主加载本 Skill 的实际目录为锚点，向上四级确定 plugin_root。完整执行该根目录下的 `hosts/antigravity/runtime.md` 并校验入口绑定，再按投影完整执行 `commands/bug-fix.md`，原样传入用户参数。在用户的项目根目录运行工作流。
