"""Slack API (chat.postMessage) を使って、指定したチャンネルにメッセージを投稿するスクリプト。

前提:
  1. https://api.slack.com/apps で Slack アプリを作成し、
     「OAuth & Permissions」→ Bot Token Scopes に chat:write を追加する。
     (ボットを招待していない公開チャンネルにも投稿したい場合は chat:write.public も追加)
  2. ワークスペースにインストールし、Bot User OAuth Token (xoxb-...) を取得する。
  3. .env.example を .env にコピーして SLACK_BOT_TOKEN に設定する。
  4. 投稿先チャンネルでボットを招待する (チャンネルで /invite @アプリ名)。
  5. pip install -r requirements.txt

使い方:
  python post_slack.py "こんにちは"                        # .env の SLACK_DEFAULT_CHANNEL に投稿
  python post_slack.py "定例のお知らせ" -c general
  python post_slack.py -c C0123456789 --text-file message.txt
  echo "標準入力から" | python post_slack.py -c general
  python post_slack.py "スレッドへ返信" -c general --thread-ts 1700000000.123456
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# よくあるエラーコードの日本語説明
ERROR_HINTS = {
    "not_in_channel": "ボットがチャンネルに参加していません。チャンネルで /invite @アプリ名 を実行するか、chat:write.public スコープを追加してください。",
    "channel_not_found": "チャンネルが見つかりません。チャンネル名・ID を確認してください (非公開チャンネルはボットの招待が必要です)。",
    "invalid_auth": "トークンが無効です。.env の SLACK_BOT_TOKEN を確認してください。",
    "not_authed": "トークンが設定されていません。",
    "missing_scope": "スコープが不足しています。アプリに chat:write を追加して再インストールしてください。",
    "is_archived": "アーカイブ済みのチャンネルには投稿できません。",
    "msg_too_long": "メッセージが長すぎます (最大 40,000 文字)。",
    "ratelimited": "レート制限に達しました。しばらく待ってから再実行してください。",
}


def post_message(
    channel: str,
    text: str,
    *,
    thread_ts: str | None = None,
    token: str | None = None,
) -> dict:
    """指定チャンネルにメッセージを投稿し、API のレスポンスを返す。

    channel は "general" / "#general" のようなチャンネル名、またはチャンネル ID。
    thread_ts を指定するとそのメッセージのスレッドに返信する。
    """
    token = token or os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        raise RuntimeError("SLACK_BOT_TOKEN が設定されていません (.env を確認してください)。")

    client = WebClient(token=token)
    response = client.chat_postMessage(
        channel=channel.lstrip("#"),
        text=text,
        thread_ts=thread_ts,
    )
    return response.data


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


def interactive(default_channel: str | None) -> int:
    """質問に答えながら投稿する対話モード。"""
    print("=== Slack 投稿ツール ===（やめるときは control + C）\n")
    while True:
        hint = f"（何も入力しなければ #{default_channel.lstrip('#')}）" if default_channel else ""
        channel = input(f"投稿先チャンネル{hint}: ").strip() or (default_channel or "")
        if not channel:
            print("チャンネル名を入力してください。\n")
            continue

        text = ask_message().strip()
        print("\n----- 投稿内容 -----")
        print(f"チャンネル: #{channel.lstrip('#')}")
        print(text)
        print("--------------------")
        if input("この内容で投稿しますか？ (y/n): ").strip().lower() in ("y", "yes", "はい"):
            try:
                result = post_message(channel, text)
                print(f"✅ 投稿しました (ts={result['ts']})")
            except SlackApiError as e:
                print_slack_error(e)
            except RuntimeError as e:
                print(e, file=sys.stderr)
                return 1
        else:
            print("投稿を取り消しました。")

        if input("\n続けて投稿しますか？ (y/n): ").strip().lower() not in ("y", "yes", "はい"):
            print("終了します。")
            return 0
        print()


def print_slack_error(e: SlackApiError) -> None:
    code = e.response.get("error", "unknown_error")
    print(f"❌ 投稿に失敗しました: {code}", file=sys.stderr)
    if code in ERROR_HINTS:
        print(f"  → {ERROR_HINTS[code]}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Slack の指定チャンネルにメッセージを投稿します。")
    parser.add_argument("text", nargs="?", help="投稿するメッセージ (省略時は --text-file か標準入力)")
    parser.add_argument(
        "-c",
        "--channel",
        default=os.environ.get("SLACK_DEFAULT_CHANNEL"),
        help="投稿先のチャンネル名 または チャンネル ID (既定: .env の SLACK_DEFAULT_CHANNEL)",
    )
    parser.add_argument("-f", "--text-file", help="本文を読み込むテキストファイル (UTF-8)")
    parser.add_argument("--thread-ts", help="返信先メッセージの ts (スレッドに投稿する場合)")
    args = parser.parse_args()

    # 本文の指定がなくターミナルから起動された場合は対話モード
    if not args.text and not args.text_file and sys.stdin.isatty():
        try:
            return interactive(args.channel)
        except (KeyboardInterrupt, EOFError):
            print("\n終了します。")
            return 0

    if not args.channel:
        parser.error("投稿先チャンネルを -c で指定するか、.env に SLACK_DEFAULT_CHANNEL を設定してください。")

    try:
        text = read_text(args).strip()
    except (ValueError, OSError) as e:
        parser.error(str(e))
    if not text:
        parser.error("メッセージ本文が空です。")

    try:
        result = post_message(args.channel, text, thread_ts=args.thread_ts)
    except SlackApiError as e:
        print_slack_error(e)
        return 1
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1

    print(f"投稿しました: channel={result['channel']} ts={result['ts']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
