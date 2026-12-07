"""LINE Messaging API を使って、LINE 公式アカウントからメッセージを送るスクリプト。

前提:
  1. LINE 公式アカウントを作成し、Messaging API を有効にする。
  2. LINE Developers コンソールの「Messaging API設定」でチャネルアクセストークン(長期)を発行する。
  3. .env.example を .env にコピーして LINE_CHANNEL_ACCESS_TOKEN と LINE_DEFAULT_TO を設定する。
     (自分宛てに送るなら「チャネル基本設定」の「あなたのユーザーID」(U で始まる) を LINE_DEFAULT_TO に)
  4. 送り先の人が公式アカウントを友だち追加している (ブロックしていない) こと。
  5. pip install -r requirements.txt

送り方:
  push      : 指定したユーザー / グループ 1 件に送る        POST /v2/bot/message/push
  multicast : 複数ユーザー (最大 500 人) に同じ内容を送る   POST /v2/bot/message/multicast
  broadcast : 友だち全員に送る                               POST /v2/bot/message/broadcast

使い方:
  python send_line.py "こんにちは"                          # .env の LINE_DEFAULT_TO に送る
  python send_line.py "お知らせ" --to Uxxxxxxxx --to Uyyyyyyyy  # 複数人に送る (multicast)
  python send_line.py "全員へのお知らせ" --broadcast          # 友だち全員に送る
  python send_line.py --text-file message.txt
  echo "標準入力から" | python send_line.py
  python send_line.py --quota                                 # 今月の送信数と上限を表示
  python send_line.py                                         # 質問に答えて送る対話モード
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

API_BASE = "https://api.line.me/v2/bot"
MAX_TEXT_LENGTH = 5000  # テキストメッセージ 1 通の上限文字数
MAX_MESSAGES = 5  # 1 回のリクエストで送れる吹き出しの数
MAX_MULTICAST = 500  # multicast で一度に送れる人数


class LineApiError(Exception):
    """LINE API がエラーを返したときの例外。"""

    def __init__(self, status: int, message: str, details: list | None = None):
        self.status = status
        self.message = message
        self.details = details or []
        super().__init__(f"{status} {message}")


# よくあるエラーの日本語説明 (HTTP ステータスごと)
ERROR_HINTS = {
    400: "送り先 ID やメッセージの形式が正しくありません。ユーザー ID (U で始まる 33 文字) を確認してください。",
    401: "チャネルアクセストークンが無効です。.env の LINE_CHANNEL_ACCESS_TOKEN を確認してください (再発行した場合は古いものは使えません)。",
    403: "この操作をする権限がありません。プランや API の利用設定を確認してください。",
    409: "同じリトライキーのリクエストがすでに受け付けられています (二重送信を防止しました)。",
    429: "送信数の上限に達したか、短時間に送りすぎました。--quota で今月の送信数を確認してください。",
}


def _token(token: str | None) -> str:
    token = token or os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN が設定されていません (.env を確認してください)。")
    return token


def _request(method: str, path: str, token: str | None, *, json: dict | None = None, retry: bool = False) -> dict:
    headers = {"Authorization": f"Bearer {_token(token)}"}
    if retry:
        # 通信エラーで再送しても二重に届かないようにするためのキー
        headers["X-Line-Retry-Key"] = str(uuid.uuid4())
    res = requests.request(method, f"{API_BASE}{path}", headers=headers, json=json, timeout=15)
    if not res.ok:
        try:
            body = res.json()
        except ValueError:
            body = {"message": res.text}
        raise LineApiError(res.status_code, body.get("message", ""), body.get("details"))
    return res.json() if res.content else {}


def build_messages(texts: str | list[str]) -> list[dict]:
    """文字列 (または文字列のリスト) を LINE のテキストメッセージ形式に変換する。"""
    if isinstance(texts, str):
        texts = [texts]
    texts = [t for t in texts if t.strip()]
    if not texts:
        raise ValueError("メッセージ本文が空です。")
    if len(texts) > MAX_MESSAGES:
        raise ValueError(f"一度に送れる吹き出しは {MAX_MESSAGES} 個までです。")
    for t in texts:
        if len(t) > MAX_TEXT_LENGTH:
            raise ValueError(f"メッセージが長すぎます ({len(t)} 文字 / 上限 {MAX_TEXT_LENGTH} 文字)。")
    return [{"type": "text", "text": t} for t in texts]


def send_message(
    to: str | list[str] | None,
    text: str | list[str],
    *,
    broadcast: bool = False,
    token: str | None = None,
) -> dict:
    """メッセージを送る。

    to が 1 件なら push、複数なら multicast、broadcast=True なら友だち全員に送る。
    text にリストを渡すと、その数だけ吹き出しを分けて送る (最大 5 個)。
    """
    messages = build_messages(text)
    if broadcast:
        return _request("POST", "/message/broadcast", token, json={"messages": messages}, retry=True)

    if isinstance(to, str):
        to = [to]
    to = [t.strip() for t in (to or []) if t.strip()]
    if not to:
        raise ValueError("送り先 (ユーザー ID) を指定してください。")
    if len(to) == 1:
        return _request("POST", "/message/push", token, json={"to": to[0], "messages": messages}, retry=True)
    if any(not t.startswith("U") for t in to):
        raise ValueError("複数人に送る場合、送り先はユーザー ID (U で始まる) のみ指定できます。")
    if len(to) > MAX_MULTICAST:
        raise ValueError(f"一度に送れるのは {MAX_MULTICAST} 人までです。")
    return _request("POST", "/message/multicast", token, json={"to": to, "messages": messages}, retry=True)


def get_quota(token: str | None = None) -> tuple[int | None, int]:
    """(今月の上限, 今月の送信数) を返す。上限なしのプランでは上限は None。"""
    quota = _request("GET", "/message/quota", token)
    usage = _request("GET", "/message/quota/consumption", token)
    limit = quota.get("value") if quota.get("type") == "limited" else None
    return limit, usage.get("totalUsage", 0)


def quota_text(token: str | None = None) -> str:
    """今月の送信数を表示用の文字列にする。"""
    limit, used = get_quota(token)
    if limit is None:
        return f"今月 {used} 通送信済み (送信数の上限なし)"
    remaining = max(limit - used, 0)
    if remaining == 0:
        return f"今月の無料分 {limit} 通を使い切りました。来月 1 日にリセットされます ({used} 通送信済み)"
    return f"今月あと {remaining} 通 無料で送れます ({used} / {limit} 通 使用済み)"


def show_quota() -> None:
    """対話モード用。取得に失敗しても送信は続けられるようにする。"""
    try:
        print(f"📊 {quota_text()}")
    except LineApiError as e:
        print(f"📊 今月の送信数を取得できませんでした ({e.status} {e.message})")
    except requests.RequestException:
        print("📊 今月の送信数を取得できませんでした (通信エラー)")


def print_line_error(e: LineApiError) -> None:
    print(f"❌ 送信に失敗しました: {e.status} {e.message}", file=sys.stderr)
    for d in e.details:
        print(f"   - {d.get('property', '')}: {d.get('message', '')}", file=sys.stderr)
    if e.status in ERROR_HINTS:
        print(f"  → {ERROR_HINTS[e.status]}", file=sys.stderr)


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


def interactive(default_to: str | None) -> int:
    """質問に答えながら送る対話モード。"""
    print("=== LINE 送信ツール ===（やめるときは control + C）\n")
    _token(None)  # トークン未設定なら最初に知らせる
    show_quota()
    print()
    while True:
        print("送り先を選んでください")
        print("  1: いつもの送り先" + (f"（{default_to}）" if default_to else "（.env に未設定）"))
        print("  2: ユーザー ID を入力する")
        print("  3: 友だち全員（一斉送信）")
        choice = input("番号（何も入力しなければ 1）: ").strip() or "1"

        broadcast = choice == "3"
        to: list[str] = []
        if choice == "1":
            if not default_to:
                print("いつもの送り先が .env に設定されていません。2 を選んでください。\n")
                continue
            to = [default_to]
        elif choice == "2":
            to = input("ユーザー ID（複数の場合は , 区切り）: ").replace("，", ",").split(",")
        elif not broadcast:
            print("1〜3 の番号を入力してください。\n")
            continue

        text = ask_message().strip()
        label = "友だち全員" if broadcast else ", ".join(t.strip() for t in to if t.strip())
        print("\n----- 送信内容 -----")
        print(f"送り先: {label}")
        print(text)
        print("--------------------")
        if broadcast:
            print("⚠️  友だち全員に届きます。人数分だけ今月の送信数を消費します。")
        if yes("この内容で送りますか？ (y/n): "):
            try:
                send_message(to, text, broadcast=broadcast)
                print("✅ 送信しました")
                show_quota()
            except LineApiError as e:
                print_line_error(e)
            except ValueError as e:
                print(f"❌ {e}", file=sys.stderr)
            except RuntimeError as e:
                print(e, file=sys.stderr)
                return 1
            except requests.RequestException as e:
                print(f"❌ 通信エラー: {e}", file=sys.stderr)
        else:
            print("送信を取り消しました。")

        if not yes("\n続けて送りますか？ (y/n): "):
            print("終了します。")
            return 0
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description="LINE 公式アカウントからメッセージを送ります。")
    parser.add_argument("text", nargs="?", help="送るメッセージ (省略時は --text-file か標準入力)")
    parser.add_argument(
        "-t",
        "--to",
        action="append",
        help="送り先のユーザー ID / グループ ID。複数回指定すると全員に送る (既定: .env の LINE_DEFAULT_TO)",
    )
    parser.add_argument("-b", "--broadcast", action="store_true", help="友だち全員に送る")
    parser.add_argument("-f", "--text-file", help="本文を読み込むテキストファイル (UTF-8)")
    parser.add_argument("--quota", action="store_true", help="今月の送信数と上限を表示して終了")
    args = parser.parse_args()

    try:
        if args.quota:
            print(quota_text())
            return 0

        default_to = os.environ.get("LINE_DEFAULT_TO") or None
        # 本文の指定がなくターミナルから起動された場合は対話モード
        if not args.text and not args.text_file and sys.stdin.isatty():
            try:
                return interactive(default_to)
            except (KeyboardInterrupt, EOFError):
                print("\n終了します。")
                return 0

        if args.broadcast and args.to:
            parser.error("--broadcast と --to は同時に指定できません。")
        to = args.to or ([default_to] if default_to else None)
        if not args.broadcast and not to:
            parser.error("送り先を --to で指定するか、.env に LINE_DEFAULT_TO を設定してください。")

        try:
            text = read_text(args).strip()
        except (ValueError, OSError) as e:
            parser.error(str(e))

        send_message(to, text, broadcast=args.broadcast)
    except LineApiError as e:
        print_line_error(e)
        return 1
    except (RuntimeError, ValueError) as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1
    except requests.RequestException as e:
        print(f"❌ 通信エラー: {e}", file=sys.stderr)
        return 1

    print("送信しました: " + ("友だち全員" if args.broadcast else ", ".join(to)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
