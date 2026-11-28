"""WebSocket 运行指标。

指标存储在 Django 缓存（生产为 Redis），由 django-http 的
``/api/chat/metrics/`` 以 Prometheus 文本格式暴露。
使用缓存而非进程内变量，保证多副本 django-ws 的计数可汇总。
"""

import logging

from django.core.cache import cache

logger = logging.getLogger(__name__)

KEY_CONNECTIONS_TOTAL = 'ws:metrics:connections_total'
KEY_DISCONNECTIONS_TOTAL = 'ws:metrics:disconnections_total'
KEY_ACTIVE_CONNECTIONS = 'ws:metrics:active_connections'
KEY_MESSAGES_TOTAL = 'ws:metrics:messages_total'
KEY_PRIVATE_MESSAGES_TOTAL = 'ws:metrics:private_messages_total'
KEY_AUTH_FAILURES_TOTAL = 'ws:metrics:auth_failures_total'

METRIC_DEFINITIONS = (
    ('campus_ws_connections_total', 'counter', 'WebSocket 累计成功连接数', KEY_CONNECTIONS_TOTAL),
    ('campus_ws_disconnections_total', 'counter', 'WebSocket 累计断开连接数', KEY_DISCONNECTIONS_TOTAL),
    ('campus_ws_active_connections', 'gauge', '当前活跃 WebSocket 连接数', KEY_ACTIVE_CONNECTIONS),
    ('campus_ws_messages_total', 'counter', '公共聊天室累计消息数', KEY_MESSAGES_TOTAL),
    ('campus_ws_private_messages_total', 'counter', '私聊累计消息数', KEY_PRIVATE_MESSAGES_TOTAL),
    ('campus_ws_auth_failures_total', 'counter', 'WebSocket 认证失败次数', KEY_AUTH_FAILURES_TOTAL),
)


def _get(key):
    try:
        return int(cache.get(key) or 0)
    except Exception:
        logger.warning('读取 WebSocket 指标失败: %s', key, exc_info=True)
        return 0


def _incr(key, delta=1):
    try:
        return cache.incr(key, delta)
    except ValueError:
        # key 不存在时 incr 会抛 ValueError，先占位再自增
        try:
            # 指标不设过期时间，避免长连接空闲时 gauge 被误清空
            cache.add(key, 0, timeout=None)
            return cache.incr(key, delta)
        except ValueError:
            cache.set(key, delta, timeout=None)
            return delta
    except Exception:
        # 缓存不可用时不能影响 WebSocket 连接与消息收发
        logger.warning('递增 WebSocket 指标失败: %s', key, exc_info=True)
        return None


def record_connection():
    """记录一次成功建立连接。"""
    _incr(KEY_CONNECTIONS_TOTAL)
    _incr(KEY_ACTIVE_CONNECTIONS)


def record_disconnection():
    """记录一次断开，活跃连接数不会低于 0。"""
    _incr(KEY_DISCONNECTIONS_TOTAL)
    try:
        active = _get(KEY_ACTIVE_CONNECTIONS) - 1
        cache.set(KEY_ACTIVE_CONNECTIONS, max(active, 0), timeout=None)
    except Exception:
        logger.warning('更新活跃连接失败', exc_info=True)


def record_message(private=False):
    """记录一条聊天消息。"""
    _incr(KEY_PRIVATE_MESSAGES_TOTAL if private else KEY_MESSAGES_TOTAL)


def record_auth_failure():
    """记录一次 WebSocket 认证失败。"""
    _incr(KEY_AUTH_FAILURES_TOTAL)


def render_metrics():
    """输出 Prometheus 文本格式指标。"""
    lines = []
    for name, metric_type, help_text, key in METRIC_DEFINITIONS:
        lines.append(f'# HELP {name} {help_text}')
        lines.append(f'# TYPE {name} {metric_type}')
        lines.append(f'{name} {_get(key)}')
    return '\n'.join(lines) + '\n'
