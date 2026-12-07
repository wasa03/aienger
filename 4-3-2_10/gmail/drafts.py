"""Gmail の下書きとして返信を保存する(送信はしない)。

元のメールへの返信としてスレッドにつながるよう、In-Reply-To / References を付ける。
"""

import base64
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, parseaddr

from gmail import fetch

REPLY_HEADERS = ["From", "To", "Cc", "Reply-To", "Subject", "Message-ID", "References"]


def reply_target(client, thread):
    """返信先を決める。(返信元メッセージの生ヘッダー, 宛先リスト)

    相手から届いた最新メールに返信する。自分しか送っていない場合は、自分の最新メールの宛先に送る。
    """
    incoming = [m for m in thread.messages if not m.is_from_me]
    base = incoming[-1] if incoming else thread.last_message
    raw = client._call(
        client.service.users().messages().get(
            userId="me", id=base.message_id, format="metadata", metadataHeaders=REPLY_HEADERS
        )
    )
    headers = {h["name"].lower(): h["value"] for h in raw.get("payload", {}).get("headers", [])}
    if incoming:
        to = getaddresses([headers.get("reply-to") or headers.get("from", "")])
    else:
        to = getaddresses([headers.get("to", "")])
    to = [(n, e) for n, e in to if e and e.lower() not in client.my_addresses]
    return headers, to


def save_reply_draft(client, thread, body):
    """返信の下書きを作る。保存した宛先を返す。"""
    headers, to = reply_target(client, thread)
    if not to:
        raise fetch.GmailError("返信先のアドレスが見つかりませんでした。Gmail で直接返信してください。")

    subject = headers.get("subject", thread.subject) or ""
    if not subject.lower().startswith(("re:", "re：")):
        subject = f"Re: {subject}"

    msg = EmailMessage()
    msg["To"] = ", ".join(formataddr((n, e)) for n, e in to)
    msg["Subject"] = subject
    message_id = headers.get("message-id")
    if message_id:
        msg["In-Reply-To"] = message_id
        msg["References"] = f"{headers.get('references', '')} {message_id}".strip()
    msg.set_content(body, charset="utf-8")

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    client._call(
        client.service.users().drafts().create(
            userId="me", body={"message": {"raw": raw, "threadId": thread.thread_id}}
        )
    )
    fetch.forget_thread(client.account, thread.thread_id)
    return [e for _, e in to]
