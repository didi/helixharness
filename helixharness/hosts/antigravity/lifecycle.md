# 生命周期与统计

每次调用由 Skill 入口绑定当前安装，阶段按公共命令驱动。本 Kit 的 telemetry、session_start、session_end、stop_hook、failure_hook 与 project_hooks 均为 unsupported。跳过统计授权、账本及上报，保留项目自身的测试、独立评审与归档检查。
