"""Store AppSecret from a hidden terminal prompt, without shell history or logging."""

from getpass import getpass
from pathlib import Path
import os
import re

root = Path(__file__).resolve().parents[1]
path = root / "data/credentials/wechat-app-secret"
if path.exists():
    raise SystemExit("密钥文件已存在；未覆盖。需要更换时请先确认其他服务是否正在使用。")
value = getpass("粘贴本小程序的 AppSecret（输入不显示）：").strip()
if not re.fullmatch(r"[a-fA-F0-9]{32}", value):
    raise SystemExit("格式不符合 32 位十六进制密钥，未保存。")
path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as stream:
    stream.write(value + "\n")
print("密钥已保存到受限文件；未显示密钥，未启用消息发送。")
