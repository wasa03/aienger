"""AI を使わないルールベースの判定。

スレッドのやり取りの順番・差出人・メールのヘッダー情報・本文のキーワードから、
対応状況・期限の候補・クライアント候補を判定する。AI(STEP 2b)はこの結果を補う位置づけ。
"""

import re
from datetime import date, datetime, timedelta

# 対応状況
REPLY = "要返信"
ACTION = "要確認・対応"
WAITING = "相手の返信待ち"
DONE = "対応済み"
FYI = "確認のみ"
DELETE = "削除候補"

# 削除候補から除外する(大事な可能性がある)キーワード
PROTECTED = re.compile(
    r"請求|領収|契約|決済|支払|振込|振り込み|入金|注文|購入|発送|配送|納品|見積|"
    r"セキュリティ|ログイン|パスワード|認証|本人確認|アカウント|"
    r"invoice|receipt|payment|billing|contract|security|password|verif|sign.?in|login",
    re.I,
)

# 相手に返事を求めている表現(自分が最後に送ったメールで使う)
QUESTION = re.compile(
    r"[?？]|ご確認|ご検討|ご返信|ご回答|ご連絡|ご教示|いかがでしょう|でしょうか|ませんか|"
    r"いただけ|頂け|いただきたく|ください|下さい"
)
# 定型のあいさつは「依頼」として数えない
CLOSING = re.compile(r"(どうぞ)?(引き続き)?(何卒)?よろしく(お願い|おねがい)[^\n。]*|ご査収[^\n。]*")

# 個人向けのメールサービス(ドメインではクライアントを判定できない)
FREE_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.co.jp", "ymail.ne.jp", "icloud.com", "me.com",
    "mac.com", "outlook.com", "outlook.jp", "hotmail.com", "hotmail.co.jp", "live.jp",
    "live.com", "docomo.ne.jp", "ezweb.ne.jp", "au.com", "softbank.ne.jp", "i.softbank.jp",
    "nifty.com", "biglobe.ne.jp",
}

# 引用部分の始まり(ここから下は過去のやり取りなので判定に使わない)
QUOTE_START = re.compile(
    r"^\s*(>|On .+ wrote:|.+(年|/).+(\d{1,2}:\d{2}).*(書きました|wrote)"
    r"|\d{4}\s*[年/]\s*\d{1,2}\s*[月/]\s*\d{1,2}.*\d{1,2}:\d{2}.*[:：]\s*$"  # 日本語版 Gmail「2026年12月1日(月) 10:00 山田 <…>:」
    r"|-{2,}\s*(Original Message|Forwarded message|元のメッセージ|転送)|From:\s|差出人:\s|送信元:\s)",
    re.I,
)

# 期限を表すキーワード(同じ行にあるときだけ日付を期限候補にする)
DEADLINE_WORD = re.compile(r"まで|迄|締切|締め切り|〆切|〆|期限|納期|期日|必着|納品|支払|ご返信|ご回答|ご提出|提出")
DATE_MD = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日")
DATE_SLASH = re.compile(r"(?<![\d/])(?:(\d{4})/)?(\d{1,2})/(\d{1,2})(?![\d/])")
RELATIVE = [(re.compile(r"本日中|今日中|本日まで|今日まで"), 0), (re.compile(r"明日"), 1), (re.compile(r"明後日"), 2)]


def strip_quoted(text):
    """返信メールから、引用された過去のやり取りを取り除く。"""
    lines = []
    for line in (text or "").splitlines():
        if QUOTE_START.match(line):
            break
        lines.append(line)
    return "\n".join(lines).strip()


class Prefs:
    """画面の設定(localStorage)から渡される判定の好み。"""

    def __init__(self, names=(), ignore_to=(), important=()):
        self.important = [k.lower() for k in important]
        self.ignore_to = [k.lower().lstrip("@") for k in ignore_to]
        # 「山田様」「山田 さま」などの宛名
        self.name_pattern = (
            re.compile("(" + "|".join(re.escape(n) for n in names) + r")\s*(様|さま|サマ|さん|殿|氏)")
            if names else None
        )

    def is_important(self, message):
        target = f"{message.sender.email} {message.sender.name}".lower()
        return any(k in target for k in self.important)

    def is_ignored_to(self, message):
        for a in message.to:
            email = a.email.lower()
            domain = email.rpartition("@")[2]
            if any(k == email or k == domain for k in self.ignore_to):
                return True
        return False


def triage(thread, now, prefs=None, manual=None, manual_stale=False):
    """スレッド 1 件を判定して dict で返す。now はタイムゾーン付きの現在時刻。

    manual: 手動で設定した対応状況(あれば自動判定より優先する)
    manual_stale: 手動で設定したあとに新しいメールが届いた(自動判定に戻した)
    """
    prefs = prefs or Prefs()
    last = thread.last_message
    elapsed_days = (now.date() - last.date.astimezone(now.tzinfo).date()).days
    if manual:
        status, reason = manual, f"手動で「{manual}」に設定しました"
    else:
        status, reason = _status(thread, prefs)
        if manual_stale:
            reason += "(手動で設定したあとに新しいメールが届いたため、自動判定に戻しました)"
    deadlines = [] if status == DELETE else find_deadlines(last)
    return {
        "status": status,
        "reason": reason,
        "elapsed_days": max(0, elapsed_days),
        "deadlines": deadlines,
        "client": _client(thread),
        "manual": bool(manual),
    }


def is_delete_candidate(thread, prefs=None):
    """本文を読み込まなくても削除候補と分かるか(本文の取得を省くために使う)。"""
    return not thread.last_message.is_from_me and _status(thread, prefs or Prefs())[0] == DELETE


def _status(thread, prefs):
    last = thread.last_message

    if last.is_from_me:
        text = CLOSING.sub("", strip_quoted(last.body_text or last.snippet))
        if QUESTION.search(text):
            return WAITING, "自分が最後に送ったメールに、相手への質問・依頼が含まれています"
        return DONE, "自分が最後に返信しています"

    status, reason = _incoming_status(last, prefs)
    # 重要な差出人は、通知や宛名なしでも必ず確認対象にする
    if status != REPLY and prefs.is_important(last):
        return ACTION, "重要な差出人に登録されている相手からのメールです"
    return status, reason


def _incoming_status(last, prefs):
    subject_and_snippet = f"{last.subject}\n{last.snippet}"
    if last.category == "promotions" or (last.is_bulk and last.category != "updates"):
        if PROTECTED.search(subject_and_snippet):
            return FYI, "配信メールですが、請求・契約・セキュリティなどに関わる可能性があるため残します"
        return DELETE, "広告・メルマガとして配信されたメールです"
    if last.is_automated or last.is_bulk or last.category in ("social", "forums"):
        return FYI, "自動送信の通知メールです"
    if last.cc_only:
        return FYI, "CC で受け取ったメールです"
    if prefs.is_ignored_to(last):
        return FYI, "「要返信にしない宛先」に設定したアドレス宛てのメールです"
    if prefs.name_pattern and last.body_text is not None:
        if not prefs.name_pattern.search(strip_quoted(last.body_text)):
            return FYI, "本文に自分宛ての宛名(○○様など)がありません"
    return REPLY, "相手から届いたメールに、まだ返信していません"


def find_deadlines(message):
    """本文から期限の候補を探す。明記されたものだけを候補にし、推測で確定しない。"""
    text = strip_quoted(message.body_text or message.snippet)
    base = message.date.date()
    found = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or not DEADLINE_WORD.search(line):
            continue
        for d in _dates_in(line, base):
            found.setdefault(d, line[:100])
    return [{"date": d.isoformat(), "text": t} for d, t in sorted(found.items())]


def _dates_in(line, base):
    for pattern in (DATE_MD, DATE_SLASH):
        for m in pattern.finditer(line):
            year, month, day = m.group(1), int(m.group(2)), int(m.group(3))
            d = _make_date(int(year) if year else base.year, month, day)
            # 年の書かれていない日付が送信日より大きく前なら、翌年のこととみなす
            if d and not year and d < base - timedelta(days=60):
                d = _make_date(base.year + 1, month, day)
            if d:
                yield d
    for pattern, offset in RELATIVE:
        if pattern.search(line):
            yield base + timedelta(days=offset)


def _make_date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _client(thread):
    """クライアント候補(人から届いたメールの相手のドメイン)。通知や個人向けメールサービスなら None。"""
    people = [m for m in thread.messages if not m.is_from_me]
    if any(m.is_automated or m.is_bulk for m in people):
        return None
    counterpart = people[-1].sender.email if people else None
    if counterpart is None and thread.last_message.to:
        counterpart = thread.last_message.to[0].email
    domain = (counterpart or "").rpartition("@")[2].lower()
    if not domain or domain in FREE_DOMAINS:
        return None
    return domain
