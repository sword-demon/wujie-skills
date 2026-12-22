---
name: notify
description: 发送通知到飞书自定义机器人（交互式卡片）和 QQ 邮箱（SMTP 授权码）。用户要求发通知、提醒、飞书机器人消息或 QQ 邮件时使用。支持检查配置、dry-run 预览和指定渠道；不自动重试，不打印密钥。
---

# 通知

用标准库脚本把一条标题加正文发到已配置渠道。飞书使用交互式卡片；QQ 邮箱使用纯文本。配置放项目根目录 `.env`（模板见仓库根目录 `.env.example`），进程环境变量优先。字段、退出码和脱敏规则见 [配置说明](references/configuration.md)。

## 入口与状态

用户要求发送通知、提醒，或点名飞书 / QQ 邮箱时使用本技能。先检查配置，再发送。不要把 Webhook、授权码或完整收件人列表写进对话。

1. **检查配置**：运行 `check`。只报告渠道是否就绪和脱敏后的目标，不联网。
2. **未就绪就停**：缺少或无效的渠道按配置说明处理。需要用户在本地 `.env` 填写时，只说明要改的变量名，不要求把密钥粘贴到聊天。
3. **预览**：首次发送或用户未明确要求立刻发出时，先 `--dry-run`。确认标题、渠道和脱敏目标。
4. **发送**：用户确认后去掉 `--dry-run`。不自动重试。任一渠道失败则整体退出码为 1，并保留已成功渠道的结果。

## 命令

在仓库根目录执行（Python 3.9+，仅标准库）：

```bash
python3 skills/notify/scripts/notify.py check
python3 skills/notify/scripts/notify.py send --title "标题" --message "正文" --dry-run
python3 skills/notify/scripts/notify.py send --title "标题" --message "正文"
```

- `--channel`：`all`（默认）、`feishu`、`qq_email`。`all` 只发给配置完整的渠道；某渠道写了部分配置但不完整或无效时直接失败，不静默跳过。
- `--message-file PATH` 从 UTF-8 文件读正文；`-` 表示标准输入。不要与 `--message` 同时使用。
- `--env-file PATH` 指定环境文件；默认从当前目录向上查找 `.env`。

## 发送内容

- 飞书：`msg_type=interactive` 卡片。标题纯文本，正文 Markdown，底部附时间和来源。标题和正文超长会截断。
- 邮件：主题前缀 `[通知] `，纯文本 UTF-8。正文末尾附时间和来源。收件人默认是发件人自己。
- 不支持附件、HTML 邮件、抄送或飞书签名校验。

真实发送由用户在本地填好 `.env` 后自行验证。密钥只存在环境变量或被忽略的 `.env` 中。
