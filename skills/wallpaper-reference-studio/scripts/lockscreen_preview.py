#!/usr/bin/env python3
"""把壁纸叠上 iPhone 锁屏的时间/日期/底部按钮，渲染成预览图（仅预览，不是壁纸本身）。

用法: python3 lockscreen_preview.py <壁纸路径> <输出 png>
依赖: 本机 Chrome 无头截图；Chrome 不在默认路径时用环境变量 CHROME_BIN 指定。
"""
import base64
import os
import pathlib
import subprocess
import sys
import tempfile

CHROME = os.environ.get(
    "CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
W, H = 460, 1000  # 预览尺寸，按 9:19.5 的手机屏幕比例


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    src = pathlib.Path(sys.argv[1]).resolve()
    out = pathlib.Path(sys.argv[2]).resolve()
    if not src.is_file():
        print(f"壁纸文件不存在: {src}")
        return 1

    mime = "image/png" if src.suffix.lower() == ".png" else "image/jpeg"
    data = base64.b64encode(src.read_bytes()).decode("ascii")
    html = f"""<!doctype html><meta charset="utf-8"><style>
html,body{{margin:0;background:#000}}
.phone{{position:relative;width:{W}px;height:{H}px;overflow:hidden;
  background:#000 url(data:{mime};base64,{data}) center/cover no-repeat}}
.date{{position:absolute;top:9.5%;left:0;right:0;text-align:center;color:#fff;
  font:600 20px -apple-system,"PingFang SC",sans-serif;opacity:.92}}
.time{{position:absolute;top:12.5%;left:0;right:0;text-align:center;color:#fff;
  font:700 92px -apple-system,"Helvetica Neue",sans-serif;letter-spacing:-2px}}
.btn{{position:absolute;bottom:5.2%;width:46px;height:46px;border-radius:50%;
  background:rgba(255,255,255,.22)}}
.l{{left:11%}} .r{{right:11%}}
.bar{{position:absolute;bottom:1.4%;left:50%;width:130px;height:5px;margin-left:-65px;
  border-radius:3px;background:rgba(255,255,255,.85)}}
</style><div class="phone"><div class="date">12月7日 星期一</div><div class="time">9:41</div>
<div class="btn l"></div><div class="btn r"></div><div class="bar"></div></div>"""

    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(html)
        page = pathlib.Path(f.name)
    try:
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
             f"--window-size={W},{H}", f"--screenshot={out}", page.as_uri()],
            check=True, capture_output=True, timeout=120,
        )
    except FileNotFoundError:
        print("找不到本机 Chrome，无法渲染预览")
        return 1
    except subprocess.TimeoutExpired:
        print("Chrome 截图超时")
        return 1
    finally:
        page.unlink(missing_ok=True)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
