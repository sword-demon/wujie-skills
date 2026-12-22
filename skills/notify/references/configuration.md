# notify 配置说明

脚本：`skills/notify/scripts/notify.py`。Python 3.9+，只使用标准库。

## 配置来源

优先级：进程环境变量 > `.env` 文件。

- 默认从当前工作目录向上查找第一个 `.env`。
- `--env-file` 指定文件时不再向上查找；文件不存在、不可读或格式错误则退出码 2。
- 同名变量已在进程环境中时，不使用文件中的值。
- 值为空，或以 `REPLACE_` 开头（`.env.example` 占位符），视为未配置。

复制仓库根目录 `.env.example` 为 `.env` 后填写。`.env` 已被 git 忽略。

## 变量

| 变量 | 渠道 | 说明 |
| --- | --- | --- |
| `FEISHU_WEBHOOK_URL` | 飞书 | 自定义机器人 Webhook。必须是 HTTPS；`localhost`、`127.0.0.1`、`::1` 可用 HTTP。不能含用户名、密码、空白或 fragment。不需要签名密钥。 |
| `QQ_EMAIL_USERNAME` | QQ | 登录 SMTP 的邮箱地址。 |
| `QQ_EMAIL_AUTH_CODE` | QQ | SMTP 授权码，不是 QQ 登录密码。 |
| `QQ_EMAIL_FROM` | QQ | 可选。发件人，默认与用户名相同。 |
| `QQ_EMAIL_TO` | QQ | 可选。收件人，英文逗号分隔。默认发给发件人自己。大小写不同的重复地址只保留第一次。 |
| `QQ_EMAIL_SMTP_HOST` | QQ | 可选，默认 `smtp.qq.com`。 |
| `QQ_EMAIL_SMTP_PORT` | QQ | 可选，1–65535，默认 `465`。 |
| `QQ_EMAIL_SMTP_SECURITY` | QQ | 可选：`ssl` 或 `starttls`。省略时 587 用 STARTTLS，其他端口用 SSL。 |

只要出现任意一个非空、非占位的 QQ 变量，QQ 渠道即视为“已配置”。此时用户名或授权码缺失、邮箱/主机/端口/安全方式无效，都会使 `send` 失败（退出码 2），而不是跳过。

## 渠道选择

- `feishu` / `qq_email`：该渠道必须完整且有效。
- `all`：未配置的渠道跳过；已配置但不完整或无效则失败；两个都未配置则失败。至少要有一个就绪渠道。

`check` 不联网，并始终打印两个渠道的状态。只有环境文件不可读或格式错误时非 0。配置不完整时 `check` 仍返回 0，方便查看缺什么。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 全部成功。`check` 与 `--dry-run` 在配置可用时也是 0。 |
| 1 | 至少一次投递失败。不自动重试。其他渠道仍会尝试。 |
| 2 | 参数、环境文件或渠道配置错误。此时不会发起投递。 |
| 130 | 用户中断。 |

## 飞书卡片

请求体：

- `msg_type`: `interactive`
- `card.config.wide_screen_mode`: `true`
- `card.header.template`: `blue`
- `card.header.title`: `plain_text`，标题压缩空白后最多 120 字符
- 正文：`div` / `lark_md`，最多 4000 字符，超出追加 `…（正文过长，已截断）`；空白正文显示 `（无正文）`
- 分隔线后为 `note` / `plain_text`：`来自 notify skill · 本地时间`

HTTP 不跟随重定向（3xx 视为失败），超时 30 秒。2xx 且 JSON 中 `code` 或 `StatusCode` 为 0（或两者都缺失）视为成功。非 JSON、非 0 业务码、HTTP 错误、网络错误都算失败。

## QQ 邮件

- 主题：`[通知] ` + 标题，压缩空白后总长不超过 200 字符。
- 正文：纯文本 UTF-8，`Content-Transfer-Encoding: base64`。
- 正文末尾追加时间与 `来源：notify skill`。
- 465 默认 `SMTP_SSL`；显式 `starttls` 或默认端口 587 时使用 `SMTP` + `STARTTLS`。
- 认证失败时提示检查授权码，不回显授权码。

不支持附件、HTML、抄送。

## 脱敏

输出中的 Webhook 只保留 `scheme://netloc/***`。邮箱只保留本地部分首字符，形如 `a***@example.com`。不要在日志、对话或测试输出中打印完整 Webhook 或 SMTP 授权码。
