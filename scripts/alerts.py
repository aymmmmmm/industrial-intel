"""监控状态变化时，通过钉钉或企业微信群机器人发送告警。"""

from datetime import datetime, timedelta
import json
import urllib.request
from urllib.parse import urlsplit

HOSTS = {"oapi.dingtalk.com", "qyapi.weixin.qq.com"}
# 状态需持续一段时间才告警，避免网络瞬时抖动反复通知；严重问题每天重复提醒一次。
CONFIRM_AFTER = timedelta(minutes=5)
REPEAT_AFTER = timedelta(hours=24)
# 这些项目处于提醒状态时也需要通知，其他项目只在严重时通知。
WARNING_KEYS = {"weekly_supply", "model_account", "local_disk", "backup", "offsite", "source_updates"}


def read_webhook(path):
    """返回机器人地址；未配置时返回 None，权限或地址不正确时抛出 ValueError。"""
    if not path.exists():
        return None
    if path.stat().st_mode & 0o077:
        raise ValueError("告警地址文件权限需为 600")
    url = path.read_text().strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise ValueError("告警地址需为钉钉或企业微信群机器人的 HTTPS 地址")
    return url


def plan(checks, state, at):
    """对照上次状态，返回需要发送的文字和新的状态。"""
    lines, updated = [], {}
    for check in checks:
        key, status = check["key"], check["status"]
        alerting = status == "critical" or (status == "warning" and key in WARNING_KEYS)
        old = state.get(key)
        if status == "unknown" and old:
            updated[key] = old  # 状态未知时不判断恢复。
            continue
        if not alerting:
            if old and old["alerted"]:
                lines.append(f"【已恢复】{check['label']}：{check['detail']}")
            continue
        if not old or old["status"] != status:
            alerted = bool(old and old["alerted"])
            old = {"status": status, "since": at.isoformat(), "sent_at": None, "alerted": alerted}
        elapsed = at - datetime.fromisoformat(old["since"])
        last = datetime.fromisoformat(old["sent_at"]) if old["sent_at"] else None
        repeat = status == "critical" and last and at - last >= REPEAT_AFTER
        if (not last and elapsed >= CONFIRM_AFTER) or repeat:
            word = "严重" if status == "critical" else "提醒"
            lines.append(f"【{word}】{check['label']}：{check['detail']}")
            old = {**old, "sent_at": at.isoformat(), "alerted": True}
        updated[key] = old
    return lines, updated


def send(url, lines):
    body = {"msgtype": "text", "text": {"content": "工业情报告警\n" + "\n".join(lines)}}
    request = urllib.request.Request(
        url, json.dumps(body, ensure_ascii=False).encode(), {"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=8) as response:
        result = json.loads(response.read(4096))
    if result.get("errcode") != 0:
        raise ValueError(f"群机器人拒绝告警，错误码 {result.get('errcode')}")


def notify(checks, at, webhook_path, state_path):
    """发送告警并保存状态，返回告警渠道自身的检查结果。发送失败时不更新状态，下次继续尝试。"""
    result = {"key": "alert_channel", "label": "告警通知"}
    try:
        url = read_webhook(webhook_path)
        if not url:
            return {**result, "status": "warning", "detail": "未配置群机器人地址，异常只在后台显示"}
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        lines, updated = plan(checks, state, at)
        if lines:
            send(url, lines)
        pending = state_path.with_suffix(".tmp")
        pending.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n")
        pending.replace(state_path)
        return {**result, "status": "ok", "detail": "群机器人已配置"}
    except ValueError as exc:
        return {**result, "status": "critical", "detail": str(exc)}
    except Exception as exc:
        # 异常内容可能带有机器人地址，只记录类型。
        return {**result, "status": "critical", "detail": f"告警发送失败（{type(exc).__name__}），将继续重试"}
