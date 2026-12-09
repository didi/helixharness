---
name: helix-update
description: "检查并升级 HelixHarness plugin。通过 Host Kit 识别安装版本、展示更新内容，并在用户授权后执行当前宿主的更新适配器。"
---

以宿主加载本 Skill 的实际目录为锚点，向上四级确定 plugin_root。完整执行该根目录下的 `hosts/antigravity/runtime.md` 并校验入口绑定，再按投影完整执行 `commands/update.md`，原样传入用户参数。在用户的项目根目录运行工作流。
