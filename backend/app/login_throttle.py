"""限制登录失败次数。接口只有一个进程，计数保存在内存中，重启后清零。"""

from collections import defaultdict, deque
from datetime import timedelta
from threading import Lock

from .models import now

WINDOW = timedelta(minutes=15)
# 按“账号 + 来源地址”限制，他人输错密码不会锁住本人；账号总上限用于防止多地址同时猜测。
CLIENT_LIMIT = 5
ACCOUNT_LIMIT = 50
MAX_KEYS = 10_000

_failures = defaultdict(deque)
_lock = Lock()


def _recent(key, at):
    attempts = _failures.get(key)
    if not attempts:
        return 0
    while attempts and at - attempts[0] >= WINDOW:
        attempts.popleft()
    if not attempts:
        del _failures[key]
        return 0
    return len(attempts)


def blocked(username, client):
    at = now()
    with _lock:
        return (
            _recent((username, client), at) >= CLIENT_LIMIT or _recent((username, None), at) >= ACCOUNT_LIMIT
        )


def record_failure(username, client):
    at = now()
    with _lock:
        if len(_failures) >= MAX_KEYS:
            for key in list(_failures):
                _recent(key, at)
        for key in ((username, client), (username, None)):
            _failures[key].append(at)


def clear(username, client):
    with _lock:
        _failures.pop((username, client), None)


def reset():
    with _lock:
        _failures.clear()
