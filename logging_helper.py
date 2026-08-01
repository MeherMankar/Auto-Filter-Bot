import sys
from logging import (
    ERROR,
    INFO,
    WARNING,
    FileHandler,
    StreamHandler,
    Formatter,
    getLogger,
)

getLogger("requests").setLevel(WARNING)
getLogger("pyrogram").setLevel(ERROR)
getLogger("aiohttp").setLevel(ERROR)
getLogger("pymongo").setLevel(WARNING)

_fmt = Formatter(
    fmt="[%(asctime)s] [%(levelname)s] - %(message)s",
    datefmt="%d-%b-%y %I:%M:%S %p",
)

# File handler — always UTF-8
_file_handler = FileHandler("log.txt", encoding="utf-8")
_file_handler.setFormatter(_fmt)

# Stream handler — force UTF-8 on Windows so emoji don't crash the console
_stream_handler = StreamHandler(stream=open(sys.stdout.fileno(), mode="w", encoding="utf-8", closefd=False, buffering=1))
_stream_handler.setFormatter(_fmt)

_root = getLogger()
_root.setLevel(INFO)
_root.addHandler(_file_handler)
_root.addHandler(_stream_handler)

LOGGER = getLogger(__name__)
