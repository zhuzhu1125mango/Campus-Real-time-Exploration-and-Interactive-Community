"""离线消息补推。

用户重新连接 WebSocket 时，推送离线期间产生的未读通知与未读私信摘要，
避免只能依赖轮询才能看到消息。
"""

from notifications.models import Notification
from private_messages.models import Message
from private_messages.websocket_service import websocket_service


def build_offline_payload(user, notification_limit=20, conversation_limit=20):
    """构建登录后补推的未读通知与私信摘要。"""
    notifications = list(
        Notification.objects.filter(recipient=user, is_read=False)
        .select_related('sender')
        .order_by('-created_at')[:notification_limit]
    )

    unread_messages = list(
        Message.objects.filter(receiver=user, is_read=False)
        .select_related('sender')
        .order_by('-created_at')
    )

    conversations = {}
    for message in unread_messages:
        bucket = conversations.get(message.sender_id)
        if bucket is None:
            conversations[message.sender_id] = {
                'sender_id': message.sender_id,
                'username': message.sender.username,
                'avatar': websocket_service.get_avatar_url(message.sender),
                'unread_count': 1,
                'last_message': message.content,
                'last_message_at': message.created_at.isoformat(),
            }
        else:
            bucket['unread_count'] += 1

    return {
        'notification_count': Notification.get_unread_count(user),
        'unread_message_count': len(unread_messages),
        'notifications': [
            {
                'id': item.id,
                'type': item.notification_type,
                'title': item.title,
                'content': item.content,
                'url': item.url,
                'sender_username': item.sender.username if item.sender else None,
                'created_at': item.created_at.isoformat(),
            }
            for item in notifications
        ],
        'conversations': list(conversations.values())[:conversation_limit],
    }


def build_pending_messages(user, peer, limit=50):
    """构建某位联系人尚未被读取的私信列表（按时间正序）。"""
    messages = (
        Message.objects.filter(receiver=user, sender=peer, is_read=False)
        .select_related('sender')
        .order_by('created_at')[:limit]
    )
    return [
        websocket_service.build_message_data(message.sender, user, message)
        for message in messages
    ]
