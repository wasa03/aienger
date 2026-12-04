"""Discord API を使って、特定のサーバー内のチャンネルにボット または Webhook から通知を送るスクリプト。

前提:
  1. https://discord.com/developers/applications でアプリを作成し、「Bot」でトークンを取得する。
  2. 「OAuth2」→ URL Generator で scopes=bot, 権限=View Channels / Send Messages / Embed Links
     を選んで生成した URL から、ボットを通知先サーバーに招待する。
  3. .env.example を .env にコピーして DISCORD_BOT_TOKEN / DISCORD_GUILD_ID を設定する。
  4. pip install -r requirements.txt
  (Webhook で自分の名前・アイコンで送る場合)
  5. チャンネルの編集 → 連携サービス → ウェブフック で Webhook を作り、名前とアイコンを自分に合わせる。
  6. 「ウェブフックURLをコピー」して .env の DISCORD_WEBHOOK_URL に設定する。

使い方:
  python notify_discord.py "こんにちは"                     # .env の DISCORD_DEFAULT_CHANNEL に通知
  python notify_discord.py "定例のお知らせ" -c general --title "📢 お知らせ"
  python notify_discord.py -c 123456789012345678 --text-file message.txt
  echo "標準入力から" | python notify_discord.py -c general
  python notify_discord.py --list-channels                 # サーバー内のチャンネル一覧
  python notify_discord.py --schedule schedule.json        # 決まった時刻に自動通知 (常駐)
  python notify_discord.py                                 # 質問に答えて通知 (対話モード)
  python notify_discord.py "代わりに送ります" --webhook     # Webhook (自分の名前・アイコン) で送る
  python notify_discord.py "出欠確認です" -r "👍 👎"          # 送ったメッセージにボットがリアクションを付ける
  python notify_discord.py --react-to <メッセージのリンク> -r "🎉"  # 既存のメッセージにボットがリアクション

※ 送信だけなら常時接続 (Gateway) は不要なので、REST API (POST /channels/{id}/messages) を直接呼ぶ。
※ ユーザー本人のトークンで送る「セルフボット」は Discord の規約違反なので使わない。
  本人の代わりに送りたいときは Webhook (POST /webhooks/{id}/{token}) で名前・アイコンを合わせて送る。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

API_BASE = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://discord.com/developers/docs, 1.0)"
MAX_CONTENT = 2000  # 通常メッセージの上限文字数
MAX_EMBED_DESC = 4096  # 埋め込みの本文の上限文字数

# 送信できるテキストチャンネルの種類 (0=テキスト, 5=アナウンス)
TEXT_CHANNEL_TYPES = {0, 5}

# よくあるエラーの日本語説明 (Discord の JSON エラーコード → 説明)
ERROR_HINTS = {
    0: "トークンが無効です。.env の DISCORD_BOT_TOKEN を確認してください。",
    10003: "チャンネルが見つかりません。チャンネル ID を確認してください。",
    10004: "サーバーが見つかりません。DISCORD_GUILD_ID を確認し、ボットがそのサーバーに参加しているか確認してください。",
    50001: "ボットがこのチャンネルを見る権限がありません。チャンネルの権限でボット (またはそのロール) に「チャンネルを見る」を許可してください。",
    50013: "権限が足りません。ボットに「メッセージを送信」「埋め込みリンク」(リアクションするなら「リアクションの追加」「メッセージ履歴を読む」) の権限があるか確認してください。",
    50035: "送信内容が不正です (文字数オーバーなど)。",
    10015: "Webhook が見つかりません。削除された可能性があります。作り直して .env の DISCORD_WEBHOOK_URL を更新してください。",
    10008: "メッセージが見つかりません。リンクが正しいか、メッセージが削除されていないか確認してください。",
    10014: "その絵文字は使えません。絵文字そのもの (👍 など) か、このサーバーのカスタム絵文字を指定してください。",
    30010: "このメッセージに付けられるリアクションの種類の上限 (20 種類) に達しています。",
    90001: "リアクションできません (メッセージの送信者がボットをブロックしている可能性があります)。",
    50027: "Webhook の URL が正しくありません。.env の DISCORD_WEBHOOK_URL をコピーし直してください。",
}
STATUS_HINTS = {
    401: ERROR_HINTS[0],
    403: "権限がありません。ボットがサーバーに招待されているか、チャンネルの権限を確認してください。",
    404: "見つかりません。サーバー ID・チャンネル ID を確認してください。",
}


class DiscordError(Exception):
    """Discord API のエラー。説明付きで表示できるようにする。"""

    def __init__(self, status: int, code: int | None, message: str):
        self.status = status
        self.code = code
        hint = ERROR_HINTS.get(code) if code is not None else None
        hint = hint or STATUS_HINTS.get(status)
        text = f"HTTP {status}"
        if code is not None:
            text += f" / code {code}"
        text += f": {message}"
        if hint:
            text += f"\n  → {hint}"
        super().__init__(text)


# ---------------------------------------------------------------- API 呼び出し


def _token(token: str | None = None) -> str:
    token = token or os.environ.get("DISCORD_BOT_TOKEN")
    if not token or token == "your-bot-token":
        raise RuntimeError("DISCORD_BOT_TOKEN が設定されていません (.env を確認してください)。")
    return token


def _call(method: str, url: str, *, headers: dict | None = None, json_body: dict | None = None, params: dict | None = None):
    """Discord API を呼ぶ。レート制限 (429) のときは待ってから再試行する。"""
    headers = {"User-Agent": USER_AGENT, **(headers or {})}
    for _ in range(5):
        res = requests.request(method, url, headers=headers, json=json_body, params=params, timeout=15)
        if res.status_code == 429:
            wait = float(res.json().get("retry_after", 1))
            time.sleep(wait + 0.1)
            continue
        if res.ok:
            return res.json() if res.content else None
        try:
            data = res.json()
        except ValueError:
            data = {}
        raise DiscordError(res.status_code, data.get("code"), data.get("message", res.text))
    raise DiscordError(429, None, "レート制限が続いています。しばらく待ってから再実行してください。")


def _request(method: str, path: str, *, token: str | None = None, json_body: dict | None = None):
    """ボットのトークンで Discord API を呼ぶ。"""
    headers = {"Authorization": f"Bot {_token(token)}"}
    return _call(method, API_BASE + path, headers=headers, json_body=json_body)


def list_channels(guild_id: str | None = None, *, token: str | None = None) -> list[dict]:
    """サーバー内の、メッセージを送れるテキストチャンネル一覧を返す (表示順)。"""
    guild_id = guild_id or os.environ.get("DISCORD_GUILD_ID")
    if not guild_id or not guild_id.isdigit():
        raise RuntimeError("DISCORD_GUILD_ID が設定されていません (.env を確認してください)。")
    channels = _request("GET", f"/guilds/{guild_id}/channels", token=token)
    texts = [c for c in channels if c.get("type") in TEXT_CHANNEL_TYPES]
    return sorted(texts, key=lambda c: c.get("position", 0))


def resolve_channel(channel: str, guild_id: str | None = None, *, token: str | None = None) -> dict:
    """チャンネル名 または ID から、指定サーバー内のチャンネルを探す。

    他のサーバーのチャンネルに誤って送らないよう、必ず DISCORD_GUILD_ID のサーバー内から探す。
    """
    key = channel.strip().lstrip("#")
    channels = list_channels(guild_id, token=token)
    for c in channels:
        if c["id"] == key:
            return c
    matches = [c for c in channels if c["name"] == key.lower() or c["name"] == key]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = ", ".join(c["id"] for c in matches)
        raise RuntimeError(f"#{key} という名前のチャンネルが複数あります。ID で指定してください ({ids})。")
    names = ", ".join(f"#{c['name']}" for c in channels) or "(なし)"
    raise RuntimeError(f"サーバー内に #{key} が見つかりません。送信できるチャンネル: {names}")


def send_message(
    channel: str,
    text: str,
    *,
    title: str | None = None,
    guild_id: str | None = None,
    token: str | None = None,
) -> dict:
    """指定サーバー内のチャンネルにメッセージを送り、API のレスポンス (メッセージ) を返す。

    title を指定すると、色付きの枠 (埋め込み) で見出し付きの通知として送る。
    """
    ch = resolve_channel(channel, guild_id, token=token)
    msg = _request("POST", f"/channels/{ch['id']}/messages", token=token, json_body=build_body(text, title))
    msg["channel_name"] = ch["name"]
    return msg


def build_body(text: str, title: str | None = None) -> dict:
    """送信する中身を作る。title があれば色付きの枠 (埋め込み) にする。"""
    if title:
        if len(text) > MAX_EMBED_DESC:
            raise RuntimeError(f"本文が長すぎます ({len(text)} 文字 / 上限 {MAX_EMBED_DESC} 文字)。")
        body = {
            "embeds": [
                {
                    "title": title[:256],
                    "description": text,
                    "color": 0x5865F2,
                    "timestamp": datetime.now().astimezone().isoformat(),
                }
            ]
        }
    else:
        if len(text) > MAX_CONTENT:
            raise RuntimeError(f"本文が長すぎます ({len(text)} 文字 / 上限 {MAX_CONTENT} 文字)。--title を付けると 4096 文字まで送れます。")
        body = {"content": text}
    # @everyone / @here / ロール / ユーザーへのメンションを本文どおりに有効にする
    body["allowed_mentions"] = {"parse": ["everyone", "roles", "users"]}
    return body


# ---------------------------------------------------------------- Webhook (自分の名前・アイコンで送る)


def _webhook_url(url: str | None = None) -> str:
    url = (url or os.environ.get("DISCORD_WEBHOOK_URL") or "").strip()
    if not url or "your-webhook" in url:
        raise RuntimeError("DISCORD_WEBHOOK_URL が設定されていません (.env を確認してください)。")
    if not url.startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/",
                           "https://ptb.discord.com/api/webhooks/", "https://canary.discord.com/api/webhooks/")):
        raise RuntimeError("DISCORD_WEBHOOK_URL の形が正しくありません (https://discord.com/api/webhooks/... の URL を貼ってください)。")
    return url


def webhook_configured() -> bool:
    try:
        _webhook_url()
        return True
    except RuntimeError:
        return False


def _channel_name(channel_id: str) -> str:
    """チャンネル ID から名前を調べる (ボットが使えなければ ID のまま返す)。"""
    try:
        for c in list_channels():
            if c["id"] == channel_id:
                return c["name"]
    except (DiscordError, RuntimeError, requests.RequestException):
        pass
    return channel_id


def webhook_info(url: str | None = None) -> dict:
    """Webhook の名前・送信先チャンネル・サーバーを調べる。

    誤送信防止のため、DISCORD_GUILD_ID が設定されていれば、そのサーバーの Webhook かも確認する。
    """
    info = _call("GET", _webhook_url(url))
    guild_id = os.environ.get("DISCORD_GUILD_ID", "")
    if guild_id.isdigit() and info.get("guild_id") and info["guild_id"] != guild_id:
        raise RuntimeError("この Webhook は DISCORD_GUILD_ID とは別のサーバーのものです。URL を確認してください。")
    info["channel_name"] = _channel_name(info.get("channel_id", ""))
    return info


def send_webhook(
    text: str,
    *,
    title: str | None = None,
    username: str | None = None,
    avatar_url: str | None = None,
    url: str | None = None,
) -> dict:
    """Webhook でメッセージを送り、送ったメッセージを返す。

    送信者の名前・アイコンは、Discord の Webhook 設定で決めたものが使われる。
    username / avatar_url (または .env の DISCORD_WEBHOOK_NAME / DISCORD_WEBHOOK_AVATAR_URL) で上書きもできる。
    """
    body = build_body(text, title)
    username = username or os.environ.get("DISCORD_WEBHOOK_NAME")
    avatar_url = avatar_url or os.environ.get("DISCORD_WEBHOOK_AVATAR_URL")
    if username:
        body["username"] = username[:80]
    if avatar_url:
        body["avatar_url"] = avatar_url
    # wait=true で、送ったメッセージの情報 (ID・送信者名など) を返してもらう
    msg = _call("POST", _webhook_url(url), json_body=body, params={"wait": "true"})
    msg["channel_name"] = _channel_name(msg.get("channel_id", ""))
    return msg


def send(
    item_channel: str | None,
    text: str,
    *,
    title: str | None = None,
    webhook: bool = False,
    reactions: list[str] | None = None,
) -> dict:
    """ボット または Webhook で送り、指定があれば送ったメッセージにボットがリアクションを付ける。

    リアクションに失敗しても送信は済んでいるので、エラーにはせず msg["reaction_error"] に理由を入れる。
    """
    if webhook:
        msg = send_webhook(text, title=title)
    else:
        msg = send_message(item_channel, text, title=title)
    if reactions:
        try:
            add_reactions(msg["channel_id"], msg["id"], reactions)
        except (DiscordError, RuntimeError, requests.RequestException) as e:
            msg["reaction_error"] = str(e)
    return msg


def sender_label(msg: dict, webhook: bool) -> str:
    if webhook:
        name = (msg.get("author") or {}).get("username", "Webhook")
        text = f"#{msg['channel_name']} に「{name}」として通知しました"
    else:
        text = f"#{msg['channel_name']} に通知しました"
    if msg.get("reaction_error"):
        text += f"\n  ⚠️ ただしリアクションは付けられませんでした: {msg['reaction_error']}"
    return text


# ---------------------------------------------------------------- リアクション

MESSAGE_LINK = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)")


def parse_emojis(value: str | list | None) -> list[str]:
    """ "👍 👎" / "👍,👎" / ["👍", "👎"] を絵文字のリストにする。

    カスタム絵文字は <:名前:ID> (Discord で \\:名前: と入力して送ると表示される形) か 名前:ID で書く。
    """
    if not value:
        return []
    parts = value if isinstance(value, list) else re.split(r"[\s,、，]+", str(value))
    emojis = []
    for e in (str(x).strip() for x in parts):
        if not e:
            continue
        m = re.fullmatch(r"<a?:(\w+):(\d+)>", e)
        if m:
            e = f"{m.group(1)}:{m.group(2)}"
        elif re.fullmatch(r":\w+:", e):
            raise RuntimeError(f"{e} の形は使えません。絵文字そのもの (👍 など) を入力してください。")
        elif re.fullmatch(r"[\w-]+", e) and not re.fullmatch(r"\w+:\d+", e):
            raise RuntimeError(f"「{e}」は絵文字ではありません。絵文字そのもの (👍 など) を入力してください。")
        emojis.append(e)
    if len(emojis) > 20:
        raise RuntimeError("リアクションは 1 つのメッセージに 20 種類までです。")
    return emojis


def parse_message_link(link: str) -> tuple[str, str]:
    """メッセージのリンクから (チャンネル ID, メッセージ ID) を取り出す。"""
    m = MESSAGE_LINK.search(link.strip())
    if not m:
        raise RuntimeError(
            "メッセージのリンクの形が正しくありません。Discord でメッセージを右クリック →「メッセージリンクをコピー」したものを貼ってください。"
        )
    guild_id = os.environ.get("DISCORD_GUILD_ID", "")
    if guild_id.isdigit() and m.group(1) != guild_id:
        raise RuntimeError("このメッセージは DISCORD_GUILD_ID とは別のサーバーのものです。")
    return m.group(2), m.group(3)


def add_reactions(channel_id: str, message_id: str, emojis: list[str], *, token: str | None = None) -> None:
    """ボットとしてメッセージにリアクションを付ける (付けた順に並ぶ)。"""
    for e in emojis:
        _request("PUT", f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(e, safe='')}/@me", token=token)


def react_to_link(link: str, emojis: list[str]) -> str:
    """メッセージのリンクを指定してリアクションし、チャンネル名を返す。"""
    if not emojis:
        raise RuntimeError("付けるリアクションを -r で指定してください (例: -r \"👍 🎉\")。")
    channel_id, message_id = parse_message_link(link)
    add_reactions(channel_id, message_id, emojis)
    return _channel_name(channel_id)


# ---------------------------------------------------------------- 自動通知 (スケジュール)

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LATE_LIMIT_MINUTES = 30  # スリープ明けなどでこれ以上遅れた予定は、大きく遅れた通知を避けるため送らない


def load_schedule(path: str | Path) -> list[dict]:
    """スケジュール JSON を読み込み、内容をチェックする。"""
    items = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(items, list) or not items:
        raise ValueError("スケジュールは [ {...}, {...} ] の形で 1 件以上書いてください。")
    for i, item in enumerate(items, 1):
        try:
            # "8:37" や全角コロン "8：37" も受け付け、"08:37" の形にそろえる
            t = datetime.strptime(str(item["time"]).strip().replace("：", ":"), "%H:%M")
        except (KeyError, ValueError):
            raise ValueError(f"{i} 件目: \"time\" は \"09:00\" の形で書いてください。")
        item["time"] = t.strftime("%H:%M")
        if not isinstance(item.get("webhook", False), bool):
            raise ValueError(f"{i} 件目: \"webhook\" は true か false で書いてください (\"\" で囲まない)。")
        if not item.get("message"):
            raise ValueError(f"{i} 件目: \"message\" がありません。")
        try:
            item["reactions"] = parse_emojis(item.get("reactions"))
        except RuntimeError as e:
            raise ValueError(f"{i} 件目: \"reactions\": {e}")
        if item.get("date"):
            # 日付指定 (1 回だけ送る)。"2026/12/10" のようなスラッシュ区切りも受け付ける
            try:
                d = datetime.strptime(item["date"].replace("/", "-"), "%Y-%m-%d")
            except (AttributeError, ValueError):
                raise ValueError(f"{i} 件目: \"date\" は \"2026-12-10\" の形で書いてください。")
            item["date"] = d.strftime("%Y-%m-%d")
            continue
        days = item.get("days") or DAY_NAMES
        bad = [d for d in days if d not in DAY_NAMES]
        if bad:
            raise ValueError(f"{i} 件目: \"days\" に使えない値があります {bad} (mon〜sun で書いてください)。")
        item["days"] = days
    return items


def run_schedule(path: str | Path, default_channel: str | None) -> int:
    """スケジュールに書いた時刻になったら通知する。control + C で終了するまで動き続ける。"""
    items = load_schedule(path)
    hook = None
    for item in items:
        if item.get("webhook"):
            # Webhook の送り先チャンネルは Webhook 側で決まっている。起動時に使えるか確認しておく
            hook = hook or webhook_info()
            item["channel"] = hook["channel_name"]
            continue
        channel = item.get("channel") or default_channel
        if not channel:
            raise ValueError("\"channel\" がない予定があります。書くか、.env に DISCORD_DEFAULT_CHANNEL を設定してください。")
        resolve_channel(channel)  # 起動時にチャンネルが存在するか確認しておく
        item["channel"] = channel

    now = datetime.now()
    print(f"=== Discord 自動通知 === {len(items)} 件の予定を読み込みました（止めるときは control + C）")
    for item in items:
        if item.get("date"):
            when = f"{item['date']} {item['time']}"
            if datetime.strptime(when, "%Y-%m-%d %H:%M") < now.replace(second=0, microsecond=0):
                when += " (過ぎているので送りません)"
        else:
            when = f"毎週 {','.join(item['days'])} {item['time']}"
        who = f" (Webhook「{hook['name']}」)" if item.get("webhook") else ""
        react = f" [{' '.join(item['reactions'])}]" if item["reactions"] else ""
        print(f"  {when}  #{item['channel'].lstrip('#')}{who}: {item['message'][:30]}{react}")
    print()

    # 起動した分 (秒は切り捨て) より前の時刻は送らない。起動した 1 分の予定は送る
    started = now.replace(second=0, microsecond=0)
    sent: set[tuple[int, str]] = set()  # (予定番号, 日付) 同じ日に二重送信しない
    while True:
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        day = DAY_NAMES[now.weekday()]
        for i, item in enumerate(items):
            if (i, today) in sent:
                continue
            if item.get("date"):
                if item["date"] != today:
                    continue
            elif day not in item["days"]:
                continue
            target = datetime.strptime(f"{today} {item['time']}", "%Y-%m-%d %H:%M")
            # 「ちょうどその分」ではなく「時刻を過ぎていてまだ送っていない」で判定する。
            # (スリープや処理の遅れで 1 分を見逃しても送れるように)
            if not (started <= target <= now):
                continue
            sent.add((i, today))
            late = (now - target).total_seconds() / 60
            if late > LATE_LIMIT_MINUTES:
                print(f"[{now:%m/%d %H:%M}] ⚠️ {item['time']} の予定は {int(late)} 分遅れたため送りませんでした (スリープしていた可能性があります)")
                continue
            try:
                msg = send(
                    item["channel"], item["message"], title=item.get("title"),
                    webhook=item.get("webhook", False), reactions=item["reactions"],
                )
                print(f"[{now:%m/%d %H:%M}] ✅ {sender_label(msg, item.get('webhook', False))}")
            except (DiscordError, RuntimeError, requests.RequestException) as e:
                print(f"[{now:%m/%d %H:%M}] ❌ 通知に失敗しました: {e}", file=sys.stderr)
        sent = {s for s in sent if s[1] == today}
        time.sleep(10)


# ---------------------------------------------------------------- 入力まわり


def read_text(args: argparse.Namespace) -> str:
    """引数・ファイル・標準入力の順でメッセージ本文を決める。"""
    if args.text and args.text_file:
        raise ValueError("メッセージ本文と --text-file は同時に指定できません。")
    if args.text_file:
        return Path(args.text_file).read_text(encoding="utf-8")
    if args.text:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise ValueError("メッセージ本文を指定してください (引数 / --text-file / 標準入力)。")


def ask_message() -> str:
    """ターミナルで複数行のメッセージを入力してもらう。空行で入力終了。"""
    print("メッセージを入力してください（改行できます。何も入力せずに return を押すと入力終了）")
    lines: list[str] = []
    while True:
        line = input("> " if not lines else "  ")
        if line == "" and lines:
            break
        if line == "" and not lines:
            continue
        lines.append(line)
    return "\n".join(lines)


def yes(prompt: str) -> bool:
    return input(prompt).strip().lower() in ("y", "yes", "はい")


def interactive(default_channel: str | None) -> int:
    """質問に答えながら通知する対話モード。"""
    print("=== Discord 通知ツール ===（やめるときは control + C）\n")
    hook = None
    if webhook_configured():
        try:
            hook = webhook_info()
        except (DiscordError, RuntimeError, requests.RequestException) as e:
            print(f"⚠️ Webhook が使えません（ボットでの送信だけできます）: {e}\n", file=sys.stderr)
    bot_ok = True
    try:
        names = ", ".join(f"#{c['name']}" for c in list_channels())
        print(f"ボットで送信できるチャンネル: {names}")
    except (DiscordError, RuntimeError, requests.RequestException) as e:
        bot_ok = False
        if not hook:
            print(f"❌ {e}", file=sys.stderr)
            return 1
    if hook:
        print(f"Webhook「{hook['name']}」の送信先: #{hook['channel_name']}")
    print()

    while True:
        if bot_ok and input("やること 1: 通知を送る  2: メッセージにリアクションする [1]: ").strip() in ("2", "２"):
            interactive_react()
            if not yes("\n続けますか？ (y/n): "):
                print("終了します。")
                return 0
            print()
            continue

        use_hook = False
        if hook and bot_ok:
            ans = input(f"送信者を選んでください 1: ボット  2: {hook['name']}（Webhook） [1]: ").strip()
            use_hook = ans in ("2", "２")
        elif hook:
            use_hook = True

        if use_hook:
            channel = hook["channel_name"]
        else:
            hint = f"（何も入力しなければ #{default_channel.lstrip('#')}）" if default_channel else ""
            channel = input(f"通知先チャンネル{hint}: ").strip() or (default_channel or "")
            if not channel:
                print("チャンネル名を入力してください。\n")
                continue
        title = input("見出し（なくてよければそのまま return）: ").strip() or None
        text = ask_message().strip()
        reactions: list[str] = []
        if bot_ok:
            while True:
                try:
                    reactions = parse_emojis(input("ボットが付けるリアクション（例: 👍 👎。なければそのまま return）: "))
                    break
                except RuntimeError as e:
                    print(f"  {e}")

        print("\n----- 通知内容 -----")
        print(f"チャンネル: #{channel.lstrip('#')}")
        print(f"送信者: {hook['name'] + '（Webhook）' if use_hook else 'ボット'}")
        if title:
            print(f"見出し: {title}")
        print(text)
        if reactions:
            print(f"リアクション: {' '.join(reactions)}")
        print("--------------------")
        if yes("この内容で通知しますか？ (y/n): "):
            try:
                msg = send(channel, text, title=title, webhook=use_hook, reactions=reactions)
                print(f"✅ {sender_label(msg, use_hook)}")
            except (DiscordError, RuntimeError, requests.RequestException) as e:
                print(f"❌ 通知に失敗しました: {e}", file=sys.stderr)
        else:
            print("通知を取り消しました。")

        if not yes("\n続けて通知しますか？ (y/n): "):
            print("終了します。")
            return 0
        print()


def interactive_react() -> None:
    """メッセージのリンクと絵文字を聞いて、ボットがリアクションする。"""
    print("Discord でメッセージを右クリック →「メッセージリンクをコピー」して貼り付けてください。")
    link = input("メッセージのリンク: ").strip()
    try:
        emojis = parse_emojis(input("付けるリアクション（例: 👍 🎉）: "))
        name = react_to_link(link, emojis)
        print(f"✅ #{name} のメッセージに {' '.join(emojis)} を付けました")
    except (DiscordError, RuntimeError, requests.RequestException) as e:
        print(f"❌ リアクションできませんでした: {e}", file=sys.stderr)


# ---------------------------------------------------------------- main


def main() -> int:
    parser = argparse.ArgumentParser(description="Discord の特定サーバー内のチャンネルにボット または Webhook から通知します。")
    parser.add_argument("text", nargs="?", help="通知するメッセージ (省略時は --text-file か標準入力)")
    parser.add_argument(
        "-c",
        "--channel",
        default=os.environ.get("DISCORD_DEFAULT_CHANNEL"),
        help="通知先のチャンネル名 または チャンネル ID (既定: .env の DISCORD_DEFAULT_CHANNEL)",
    )
    parser.add_argument("-t", "--title", help="見出し。付けると色付きの枠 (埋め込み) で送る")
    parser.add_argument("-f", "--text-file", help="本文を読み込むテキストファイル (UTF-8)")
    parser.add_argument(
        "-w", "--webhook", action="store_true",
        help="ボットではなく Webhook (.env の DISCORD_WEBHOOK_URL) で、自分の名前・アイコンで送る",
    )
    parser.add_argument(
        "-r", "--reactions", metavar="絵文字",
        help="ボットが付けるリアクション (例: \"👍 👎\")。送信時は送ったメッセージに、--react-to のときはそのメッセージに付ける",
    )
    parser.add_argument("--react-to", metavar="リンク", help="このメッセージ (メッセージリンク) にリアクションだけ付ける")
    parser.add_argument("--list-channels", action="store_true", help="サーバー内の送信できるチャンネル一覧を表示")
    parser.add_argument("--schedule", metavar="JSON", help="スケジュールファイルに従って自動通知し続ける")
    args = parser.parse_args()

    try:
        if args.list_channels:
            for c in list_channels():
                print(f"{c['id']}  #{c['name']}")
            return 0

        if args.schedule:
            return run_schedule(args.schedule, args.channel)

        reactions = parse_emojis(args.reactions)
        if args.react_to:
            name = react_to_link(args.react_to, reactions)
            print(f"#{name} のメッセージに {' '.join(reactions)} を付けました")
            return 0

        # 本文の指定がなくターミナルから起動された場合は対話モード
        if not args.text and not args.text_file and sys.stdin.isatty():
            return interactive(args.channel)

        if not args.channel and not args.webhook:
            parser.error("通知先チャンネルを -c で指定するか、.env に DISCORD_DEFAULT_CHANNEL を設定してください。")
        try:
            text = read_text(args).strip()
        except (ValueError, OSError) as e:
            parser.error(str(e))
        if not text:
            parser.error("メッセージ本文が空です。")

        msg = send(args.channel, text, title=args.title, webhook=args.webhook, reactions=reactions)
        print(f"{sender_label(msg, args.webhook)} (message_id={msg['id']})")
        return 1 if msg.get("reaction_error") else 0

    except (KeyboardInterrupt, EOFError):
        print("\n終了します。")
        return 0
    except (DiscordError, RuntimeError, ValueError, OSError, requests.RequestException) as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
