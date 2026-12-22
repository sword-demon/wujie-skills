# wujie-skills

无解的 Agent 技能集合。每个技能放在 `skills/<名称>/`，按通用 Agent Skills 结构组织，可复制到 Claude Code、Codex、OpenCode 等平台的技能目录使用。

## 用 npx 安装

使用 [skills](https://github.com/vercel-labs/skills) CLI（`npx skills`）。需要 Node.js 22.20 或更高版本。来源是本仓库 `sword-demon/wujie-skills`。

先查看可安装的技能，不写入本机：

```bash
npx skills add sword-demon/wujie-skills --list
```

安装全部技能。默认装到当前项目；`-g` 装到用户目录，所有项目可用。不带 `-y` 时会询问安装范围和目标 Agent。

```bash
npx skills add sword-demon/wujie-skills
npx skills add sword-demon/wujie-skills -g -y
```

只安装某一个技能时，用技能目录名（也就是 `SKILL.md` 里的 `name`）：

```bash
npx skills add sword-demon/wujie-skills --skill notify
npx skills add sword-demon/wujie-skills --skill wallpaper-reference-studio
```

也可以同时指定 Agent，或一次安装多个技能：

```bash
npx skills add sword-demon/wujie-skills --skill notify -a claude-code -a codex -g -y
npx skills add sword-demon/wujie-skills --skill notify --skill wallpaper-reference-studio
```

`claude-code`、`codex` 等是 CLI 的 Agent 标识，不是技能名。完整标识见 [Supported agents](https://github.com/vercel-labs/skills/blob/main/docs/agents.md)。

`npx` 只负责把技能文件装到本机，不附带 Python。使用 `notify` 前，电脑上必须已有 Python 3.9 或更高版本，并且终端里能运行 `python3`。没有这个环境时，安装仍然成功，但发送通知会失败，报错类似 `python3: command not found`，飞书和 QQ 邮箱都不会收到消息。可用下面的命令确认：

```bash
python3 --version
```

## 目录结构

```text
wujie-skills/
├── README.md
├── LICENSE                           本仓库 MITNC-1.0（不含下方上游 MIT 技能）
├── .gitignore
├── .env.example                      notify 配置模板（可提交）；真实 .env 被忽略
└── skills/
    ├── notify/                       发送通知：飞书交互式卡片、QQ 邮箱 SMTP
    │   ├── SKILL.md
    │   ├── agents/                   平台展示信息
    │   ├── references/               配置、退出码与脱敏说明
    │   └── scripts/                  发送脚本与离线单测
    └── wallpaper-reference-studio/   生成手机壁纸：参考图反推提示词 → 按方案生图 → 锁屏预览 → 局部迭代
        ├── SKILL.md
        ├── LICENSE                   上游 MIT 许可证
        ├── agents/                   平台展示信息（可选）
        ├── configs/                  自配生图 API 示例配置
        ├── references/               流程、API、会话、本机 MiniMax 说明
        └── scripts/                  API 客户端、会话管理、锁屏预览
```

## 技能：notify（发送通知）

把一条标题和正文发到飞书自定义机器人（交互式卡片）和/或 QQ 邮箱（SMTP 授权码，纯文本）。适合任务完成、失败或需要人工查看时提醒。

### 安装

推荐用 npx，见上文「用 npx 安装」：`npx skills add sword-demon/wujie-skills --skill notify`。

也可以把 `skills/notify/` 整个文件夹复制到平台技能目录，例如：

- Claude Code：`~/.claude/skills/notify/`
- Codex：`~/.agents/skills/notify/`

发送通知必须有 Python 3.9 或更高版本，命令名是 `python3`。脚本只用标准库，不需要 `pip install`，但本技能不会替使用者安装 Python。没有 `python3` 时命令不会执行，通知也不会发出。安装后先运行 `python3 --version` 确认。

### 配置

在仓库根目录把 `.env.example` 复制为 `.env` 并填写。进程环境变量优先于 `.env`。以 `REPLACE_` 开头的值视为未填写。

- 飞书：`FEISHU_WEBHOOK_URL`（HTTPS，不需要签名校验）。
- QQ 邮箱：`QQ_EMAIL_USERNAME` 与 `QQ_EMAIL_AUTH_CODE`（SMTP 授权码，不是登录密码）。收件人默认是发件人自己。

字段、默认值和退出码见 `skills/notify/references/configuration.md`。

### 用法

```bash
python3 skills/notify/scripts/notify.py check
python3 skills/notify/scripts/notify.py send --title "标题" --message "正文" --dry-run
python3 skills/notify/scripts/notify.py send --title "标题" --message "正文"
```

`--channel` 可选 `all`（默认）、`feishu`、`qq_email`。`all` 会跳过完全未配置的渠道；某个渠道只填了一部分或填错时直接失败，不会悄悄跳过。任一渠道发送失败则退出码为 1，且不会自动重试。

真实发送需在本地填好 `.env` 后自行验证。仓库内的检查只覆盖离线单测、`check` 和 `--dry-run`。

## 技能：wallpaper-reference-studio（生成壁纸）

流程：上传参考图 → 分析构图、材质、配色和锁屏分层并反推提示词 → 用户给出更改方案 → 生成第一版 → 基于最新成功版本局部迭代。

### 来源

基于 [Huai9248/wallpaper-reference-studio](https://github.com/Huai9248/wallpaper-reference-studio)（MIT）。上游 `LICENSE` 保留在技能目录内。

相对上游，本仓库合并了本机已验证的用法：

- MiniMax `image-01` 通过 baoyu-image-gen 调用的命令与尺寸限制（9:20 取 `920x2040`）。
- 参考图只用于反推提示词；MiniMax 的 `subject_reference` 仅支持人物，不能做风格参考。
- 新增 `scripts/lockscreen_preview.py`：本地 Chrome 渲染锁屏预览，检查时间留白与主体是否贴边。
- 计费规则：未获用户同意，不追加计费调用。

### 安装

推荐用 npx，见上文「用 npx 安装」：`npx skills add sword-demon/wujie-skills --skill wallpaper-reference-studio`。

也可以把 `skills/wallpaper-reference-studio/` 整个文件夹复制到平台技能目录，例如：

- Claude Code：`~/.claude/skills/wallpaper-reference-studio/`
- Codex：`~/.agents/skills/wallpaper-reference-studio/`

其他平台见 `references/portability.md`。

### 生图通道

- 首选平台内置生图。
- 本机已验证通道：MiniMax `image-01`（需 `MINIMAX_API_KEY` 环境变量和 baoyu-image-gen 脚本），见 `references/local-minimax.md`。
- 也可用 `configs/*.example.json` 自配 API，见 `references/api.md`。

## 安全与隐私

本仓库不包含任何密钥、token、本地偏好文件、会话壁纸图片或提示词记录。API 密钥通过环境变量提供；本地配置（如 `wallpaper-api.local.json`）已被 `.gitignore` 排除。

通知密钥只放在进程环境变量或根目录 `.env`。`.gitignore` 忽略 `.env` 和 `.env.*`，并单独放行 `.env.example`。`notify` 的终端输出会脱敏 Webhook（只保留协议和主机）和邮箱地址，不会打印 Webhook 全文或 SMTP 授权码。

## 待验证内容

- `references/local-minimax.md` 末尾“画布边缘/黑边修正”：提示词修法尚未用 MiniMax 实测。

## 许可证

本仓库自有内容使用根目录 [LICENSE](LICENSE) 的 MITNC-1.0（MIT + NO CLAUDE，SPDX：`LicenseRef-MITNC-1.0`）。版权人为 sword-demon。

`skills/wallpaper-reference-studio/` 来自上游，仍使用该目录内的 MIT 许可证，不随本仓库根许可证改变。分发该技能时保留其原有 `LICENSE`。
