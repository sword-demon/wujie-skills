# 跨平台加载与能力边界

本包使用通用Agent Skills结构：`SKILL.md`仅有name和description；引用为相对路径；辅助脚本仅依赖Python 3.9+标准库。`agents/openai.yaml`是可选Codex展示信息，其他平台可以忽略。核心流程不要求Python，也不硬编码平台工具名。

## 有原生Skill机制的平台

把整个`wallpaper-reference-studio`文件夹复制到平台支持的位置，不能只复制SKILL.md，否则API和版本脚本会丢失。导入ZIP的平台使用完整文件夹包。下表根据官方资料整理（核实日期2026-10-14），版本、组织策略及沙箱权限仍需以当前环境为准。

| 平台 | 常见加载方式 | 官方依据 |
| --- | --- | --- |
| Codex | 项目`.agents/skills/wallpaper-reference-studio/`或用户`~/.agents/skills/wallpaper-reference-studio/`；本地既有安装也可能使用`~/.codex/skills`。 | [官方加载位置](https://learn.chatgpt.com/docs/build-skills) |
| Claude Code | 项目`.claude/skills/wallpaper-reference-studio/`或用户`~/.claude/skills/wallpaper-reference-studio/`。Cowork/云会话另用其导入机制。 | [Claude Code Skills](https://code.claude.com/docs/en/skills) |
| OpenCode | `.opencode/skills/wallpaper-reference-studio/`；也识别`.agents/skills`、`.claude/skills`等。 | [OpenCode Skills](https://opencode.ai/docs/skills/) |
| OpenClaw | 当前工作区`skills/wallpaper-reference-studio/`或`~/.openclaw/skills/wallpaper-reference-studio/`；亦可按本地Skill安装命令导入。 | [OpenClaw Skills](https://docs.openclaw.ai/tools/skills) |
| Qoder / Qoder CLI | 按Skill管理界面导入；CLI支持`~/.qoder/skills/wallpaper-reference-studio/`，项目方式查当前文档。 | [Qoder CLI](https://docs.qoder.com/cli/Skills)、[Qoder Skills](https://docs.qoder.com/qoder/skills) |
| Qoder Work | `~/.qoderwork/skills/wallpaper-reference-studio/`或界面导入；地区版本可能使用自己的目录。 | [Qoder Work Skills](https://docs.qoder.com/qoderwork/skills) |
| TRAE / Trae work | 使用当前产品的Skills管理入口；TRAE官方已介绍Agent Skills，但本文不将IDE安装路径直接当作work版路径。 | [TRAE官方Skills介绍](https://www.trae.ai/blog/trae_tutorial_0115) |

## 其他平台和版本：显式加载通用模式

WorkBuddy、豆包工作、Grok Bot、DeepSeek harness、zcode，以及上表平台中未开放Skill入口的版本，都可以在**能读取文件/附件并遵循任务说明的前提下**加载此流程。这里没有逐平台安装和实测；不保证所有同名产品都支持原生自动发现，也不臆造隐藏目录。

将完整文件夹放进项目，先发以下启动说明（把路径替换为该平台实际可读路径）：

```text
请读取 skills/wallpaper-reference-studio/SKILL.md，并按其中流程处理壁纸任务。
按需读取相对路径引用的文件；读取脚本不等于运行脚本。
当我上传参考图并说“现在我要做壁纸，这是我的参考图”时，先分析并反推提示词。
等我给出更改方案后再生成；后续默认基于最新成功版本局部修改。
生图优先用你的内置能力，没有时用我配置的API。
请先确认你实际能看图、读取项目文件、调用生图或运行Python的哪些能力。
```

仅能上传文档的平台，上传SKILL.md及需要的references；不能直接读取ZIP内容时先解压。仅能粘贴文本的平台，可粘贴SKILL.md与workflow.md；这属于手动指令模式，不是原生Skill安装。它需要每个新会话重新加载。

## 自动化能力分级

| 当前环境 | 可执行范围 |
| --- | --- |
| 能看图＋内置生图/编辑 | 直接运行完整视觉流程；保存能力不足时交付工具原生图片，说明文件持久化限制。 |
| 能看图＋文件＋Python＋外部网络 | 可运行自配API和版本脚本，完成全部流程。 |
| 能看图＋外部HTTP工具，不能运行Python | 按api.md构造等效HTTP调用，或由用户在本地运行脚本；不要假装已经执行。 |
| 能看图，无任何生图调用 | 可分析和产出提示词，需要用户接入生图工具或API才能自动生成。 |
| 不能看图 | 请用户描述参考画面；仅做描述分析，不能声称看过图片。 |

API密钥属于生图服务商，不能让聊天模型的API Key自动替代。无文件或代码工具的聊天机器人，单靠Skill不能获得文件执行和网络权限。密钥必须在实际执行脚本的沙箱/主机中可见；主机环境变量不会自动进入云沙箱。

迁移时复制整个Skill文件夹，以及需要继续编辑的会话目录。会话内路径为相对路径，不依赖原电脑用户名。不要复制密钥、私有供应商配置或无关项目历史。
