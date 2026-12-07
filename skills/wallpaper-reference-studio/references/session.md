# 会话、图片与版本

Agent有项目文件能力时，建议新参考建立新会话，不用一个永久文件覆盖所有作品。默认存`output/wallpapers/<会话名>/`；使用用户指定目录优先。

```text
<会话名>/
  session.json          相对路径、目标比例、原始参考、最新成功版本
  references/           最初的对标图副本
  analysis.md           画面分析、参考角色、哪些细节未知
  base-prompt.txt       基础反推提示词
  versions/
    v001/
      version.json      父版本、操作、通道/模型、实际尺寸
      prompt.txt        实际提交的完整提示词
      changes.md        用户原话、保留项、修改项、输入图角色
      qa.md             检查结论、偏差、实际比例
      wallpaper-01.png  原图（真实格式可能为jpg/webp）
      api-run/          可选API任务及结果；不覆盖上层交付图
```

“最新成功版本”指实际生成、检查并交付的图片，不要求用户说“满意”才能更新。请求失败或pending时仍指向上一成功图。用户说“回到v002”时下一版本父节点记为v002，但版本号继续递增。用户换全新的参考时另起会话；仅更新材质参考可在analysis.md记录图角色，不替换原始档案。

`scripts/wallpaper_session.py`只是文件管理，不能代替看图、分析或生图。先由Agent准备分析、基础提示词和每轮修改清单，脚本把它们持久化。

```bash
python3 skills/wallpaper-reference-studio/scripts/wallpaper_session.py init \
  --root output/wallpapers/magnolia-01 --reference reference.png \
  --analysis-file analysis.md --base-prompt-file base-prompt.txt

python3 skills/wallpaper-reference-studio/scripts/wallpaper_session.py plan \
  --root output/wallpapers/magnolia-01 \
  --prompt-file final-prompt.txt --changes-file changes.md

python3 skills/wallpaper-reference-studio/scripts/wallpaper_session.py record \
  --root output/wallpapers/magnolia-01 --version v001 \
  --image generated.png --qa-file qa.md --engine builtin

python3 skills/wallpaper-reference-studio/scripts/wallpaper_session.py plan \
  --root output/wallpapers/magnolia-01 --parent v001 \
  --prompt-file edit-prompt.txt --changes-file changes.md

python3 skills/wallpaper-reference-studio/scripts/wallpaper_session.py show \
  --root output/wallpapers/magnolia-01
```

init拒绝已有root；plan默认parent=latest，没有成功版本时基于reference，返回版本目录和输入图路径。plan不会自动构造提示词，调用者必须已把本轮父图及保留项写入prompt。API输出可直接写入plan返回目录下的新`api-run`，完成视觉检查后record实际图片。

record可重复传`--image`保存多个输出；成功记录后更新latest_successful。API生成填`--engine api --model <实际模型ID>`；内置未知模型用默认platform-managed，不编造ID。

PNG/JPEG/WebP头部检查仅用于尺寸/格式；不可声称已完全解码。图片必须由Agent再看一遍并写qa.md。脚本输出实际尺寸与宽高比，不强行裁切、缩放或转换格式。目录有中断留下的图片时拒绝覆盖，需要先检查人工/Agent恢复；管理脚本默认单Agent顺序调用，不支持并发写同一会话。

无文件能力时把基础分析、保留项、提示词、父版本和检查结论留在会话文字中，尽可能交付原生图片。在新平台继续时让用户带上原始参考、最新图片及这段摘要；不要假称已经写入文件。
