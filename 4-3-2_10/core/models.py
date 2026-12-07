"""サービス共通のメッセージ型。

将来 Slack や Chatwork を足すときも、各サービスのモジュールがこの型に変換して返す。
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class Address:
    name: str
    email: str


@dataclass
class Message:
    service: str  # "gmail" など
    account_id: str  # 連携しているアカウント(Gmail ならメールアドレス)
    message_id: str
    thread_id: str
    sender: Address
    to: List[Address]
    cc: List[Address]
    subject: str
    snippet: str
    date: datetime
    labels: List[str]  # 表示用のラベル名(ユーザー作成ラベルのみ)
    is_unread: bool
    is_from_me: bool
    cc_only: bool = False  # 自分が To になく CC に入っている
    is_bulk: bool = False  # メルマガ・メーリングリスト(List-Unsubscribe / Precedence)
    is_automated: bool = False  # 自動送信(Auto-Submitted / noreply など)
    category: Optional[str] = None  # Gmail の自動分類(promotions / updates / social / forums)
    body_text: Optional[str] = None  # 本文を取得したときのみ
    attachments: List[str] = field(default_factory=list)  # ファイル名のみ


@dataclass
class Thread:
    service: str
    account_id: str
    thread_id: str
    subject: str
    messages: List[Message]
    labels: List[str]
    link: str  # 元のサービスで開くための URL

    @property
    def last_message(self):
        return self.messages[-1]

    @property
    def is_unread(self):
        return any(m.is_unread for m in self.messages)


def to_dict(obj):
    """dataclass を JSON にできる dict に変換する(datetime は ISO 形式)。"""

    def convert(value):
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, list):
            return [convert(v) for v in value]
        if isinstance(value, dict):
            return {k: convert(v) for k, v in value.items()}
        return value

    data = convert(asdict(obj))
    if isinstance(obj, Thread):
        last = obj.last_message
        data["last_date"] = last.date.isoformat()
        data["last_from_me"] = last.is_from_me
        data["is_unread"] = obj.is_unread
        data["message_count"] = len(obj.messages)
    return data
