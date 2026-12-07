# wujie-skills

吾界的 Agent 技能集合。每个技能放在 `skills/<名称>/`，按通用 Agent Skills 结构组织，可复制到 Claude Code、Codex、OpenCode 等平台的技能目录使用。

## 目录结构

```text
wujie-skills/
├── README.md
├── .gitignore
└── skills/
    └── wallpaper-reference-studio/   生成手机壁纸：参考图反推提示词 → 按方案生图 → 锁屏预览 → 局部迭代
        ├── SKILL.md
        ├── LICENSE                   上游 MIT 许可证
        ├── agents/                   平台展示信息（可选）
        ├── configs/                  自配生图 API 示例配置
        ├── references/               流程、API、会话、本机 MiniMax 说明
        └── scripts/                  API 客户端、会话管理、锁屏预览
```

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

把 `skills/wallpaper-reference-studio/` 整个文件夹复制到平台技能目录，例如：

- Claude Code：`~/.claude/skills/wallpaper-reference-studio/`
- Codex：`~/.agents/skills/wallpaper-reference-studio/`

其他平台见 `references/portability.md`。

### 生图通道

- 首选平台内置生图。
- 本机已验证通道：MiniMax `image-01`（需 `MINIMAX_API_KEY` 环境变量和 baoyu-image-gen 脚本），见 `references/local-minimax.md`。
- 也可用 `configs/*.example.json` 自配 API，见 `references/api.md`。

## 安全与隐私

本仓库不包含任何密钥、token、本地偏好文件、会话壁纸图片或提示词记录。API 密钥通过环境变量提供；本地配置（如 `wallpaper-api.local.json`）已被 `.gitignore` 排除。

## 待验证内容

- `references/local-minimax.md` 末尾“画布边缘/黑边修正”：提示词修法尚未用 MiniMax 实测。

## 许可证

`skills/wallpaper-reference-studio/` 继承上游 MIT 许可证，见该目录 `LICENSE`。
