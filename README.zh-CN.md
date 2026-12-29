# herdr-reminder

[English](README.md) | 简体中文

herdr 批量完成提醒，2026-11-03 从 Port Dashboard 的 `ai-global` 规则拆出来独立运行，PD 出问题不影响它。

- 规则：Agent 从工作中变成完成/等待操作就记下；攒够 2 个（绿色 `done` 或粉色 `blocked` 均可）、没有 Agent 在忙、距上次超过 10 分钟 → 随机播放 `pomodoro\sounds\任务结束播放` 里的一条语音，弹 herdr 通知（标题=台词，正文=任务名），抖动 herdr 窗口，并写入 `runtime\alerts.json`。
- 手机推送：`herdr-phone-panel` 读取 `runtime\alerts.json`，手机标题固定为“herdr需要你处理”。
- 运行：计划任务 `HerdrReminder`（登录时、最高权限、失败每分钟重启），`pythonw` 无窗口，每 5 秒通过命名管道问一次 herdr。
- 安装/重启：`install.ps1`；停止：`stop.ps1`（`-Uninstall` 删除任务）；验收：`python reminder.pyw --test`。
- 日志：`runtime\reminder.log`；PID：`runtime\reminder.pid`。
- `window_alert.py` 复制自 galgame-alarm，`herdr_pipe.py` 复制自 herdr-session-parking。
- 侧键小卡：窗口晃动时广播窗口消息 `FocusFlowHerdrCue`，由 `mouse-next-pending\NextPending.ahk` 在晃着的窗口上画「按住后退侧键」；他长按跳走后脚本点亮事件 `Local\HerdrReminderAck`，这边立刻停晃。人在电脑前拖满 3 分钟晃得更厉害。
