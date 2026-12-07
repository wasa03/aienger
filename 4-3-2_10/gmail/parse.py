"""Gmail API の生データを共通のメッセージ型に変換する。"""

import base64
import html
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

import config
from core.models import Address, Message, Thread

MANAGED_PREFIX = config.LABEL_ROOT + "/"

JST = timezone(timedelta(hours=9))
SERVICE = "gmail"

CATEGORIES = {
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_FORUMS": "forums",
}
AUTOMATED_SENDER = re.compile(
    r"(no-?reply|do-?not-?reply|donotreply|mailer-daemon|postmaster|notifications?@|news(letter)?@|magazine@|bounce)",
    re.I,
)


def parse_thread(raw_thread, account_id, my_addresses, label_names):
    messages = [
        parse_message(m, account_id, my_addresses, label_names)
        for m in raw_thread.get("messages", [])
        if "DRAFT" not in m.get("labelIds", [])  # 下書きはやり取りに含めない
    ]
    if not messages:
        return None
    messages.sort(key=lambda m: m.date)

    labels = []
    for m in messages:
        for name in m.labels:
            if name not in labels and not name.startswith(MANAGED_PREFIX):
                labels.append(name)

    thread_id = raw_thread["id"]
    return Thread(
        service=SERVICE,
        account_id=account_id,
        thread_id=thread_id,
        subject=messages[0].subject,
        messages=messages,
        labels=labels,
        link=gmail_link(account_id, thread_id),
    )


def parse_message(raw, account_id, my_addresses, label_names):
    payload = raw.get("payload", {})
    headers = {h["name"].lower(): _decode(h["value"]) for h in payload.get("headers", [])}
    label_ids = raw.get("labelIds", [])

    sender = _address(headers.get("from", ""))
    is_from_me = "SENT" in label_ids or sender.email.lower() in my_addresses
    to = _addresses(headers.get("to", ""))
    auto_submitted = headers.get("auto-submitted", "").strip().lower()
    precedence = headers.get("precedence", "").strip().lower()

    body_text = None
    attachments = []
    if payload.get("parts") or payload.get("body", {}).get("data"):
        plain, html_text, attachments = _collect_parts(payload)
        body_text = plain if plain.strip() else html_to_text(html_text)

    return Message(
        service=SERVICE,
        account_id=account_id,
        message_id=raw["id"],
        thread_id=raw["threadId"],
        sender=sender,
        to=to,
        cc=_addresses(headers.get("cc", "")),
        subject=headers.get("subject", "") or "(件名なし)",
        snippet=html.unescape(raw.get("snippet", "")),
        date=datetime.fromtimestamp(int(raw.get("internalDate", "0")) / 1000, tz=JST),
        labels=[label_names[i] for i in label_ids if i in label_names],
        is_unread="UNREAD" in label_ids,
        is_from_me=is_from_me,
        cc_only=not any(a.email.lower() in my_addresses for a in to)
        and any(a.email.lower() in my_addresses for a in _addresses(headers.get("cc", ""))),
        is_bulk=bool(headers.get("list-unsubscribe")) or precedence in ("bulk", "list", "junk"),
        is_automated=(auto_submitted not in ("", "no")) or bool(AUTOMATED_SENDER.search(sender.email)),
        category=next((CATEGORIES[i] for i in label_ids if i in CATEGORIES), None),
        body_text=body_text,
        attachments=attachments,
    )


def gmail_link(account_id, thread_id):
    return f"https://mail.google.com/mail/?authuser={urllib.parse.quote(account_id)}#all/{thread_id}"


def _decode(value):
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _address(value):
    name, email = parseaddr(value)
    return Address(name=name or email, email=email)


def _addresses(value):
    return [Address(name=n or e, email=e) for n, e in getaddresses([value]) if e]


def _collect_parts(part):
    """MIME の木をたどって、プレーンテキスト・HTML・添付ファイル名を集める。"""
    plain, html_parts, attachments = [], [], []

    def walk(p):
        mime = p.get("mimeType", "")
        filename = p.get("filename")
        body = p.get("body", {})
        if filename:
            attachments.append(filename)
        elif mime == "text/plain" and body.get("data"):
            plain.append(_b64(body["data"], p))
        elif mime == "text/html" and body.get("data"):
            html_parts.append(_b64(body["data"], p))
        for child in p.get("parts", []) or []:
            walk(child)

    walk(part)
    return "\n".join(plain), "\n".join(html_parts), attachments


def _b64(data, part):
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    charset = "utf-8"
    for h in part.get("headers", []):
        if h["name"].lower() == "content-type":
            m = re.search(r'charset="?([\w\-]+)"?', h["value"], re.I)
            if m:
                charset = m.group(1)
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


class _TextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(value):
    if not value:
        return ""
    parser = _TextExtractor()
    parser.feed(value)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()
