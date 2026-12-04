"""指定したチャンネルに届いたメッセージ全てに、ボットが自動でリアクション (既定は 👍) を付けるスクリプト。

notify_discord.py は「送るだけ」なので REST API で済むが、こちらは「届いたこと」を知る必要があるため、
discord.py で Discord に常時接続 (Gateway) してメッセージの到着を受け取る。

前提:
  - notify_discord.py と同じ .env (DISCORD_BOT_TOKEN / DISCORD_GUILD_ID / DISCORD_DEFAULT_CHANNEL)
  - ボットの権限: View Channels / Add Reactions / Read Message History
  - 本文は読まないので、開発者サイトの Privileged Gateway Intents (MESSAGE CONTENT など) は不要

使い方:
  python auto_react.py                          # .env の DISCORD_DEFAULT_CHANNEL に届くメッセージに 👍
  python auto_react.py -c お知らせ -c 一般        # 複数チャンネル
  python auto_react.py -r "👍 🎉"                # 付けるリアクションを変える
  python auto_react.py --skip-bots              # ボット・Webhook のメッセージには付けない

止めるときは control + C。動いている間だけリアクションする (止めていた間に届いたメッセージには付けない)。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

import discord
import requests

from notify_discord import DiscordError, parse_emojis, resolve_channel


def now() -> str:
    return datetime.now().strftime("%m/%d %H:%M:%S")


class AutoReactBot(discord.Client):
    def __init__(self, channels: dict[int, str], emojis: list[str], skip_bots: bool):
        # 必要最小限の受信設定: サーバー情報 + サーバー内のメッセージ到着 (本文は不要なので message_content は使わない)
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        super().__init__(intents=intents)
        self.channels = channels  # {チャンネルID: チャンネル名}
        self.reactions = emojis
        self.skip_bots = skip_bots

    async def on_ready(self) -> None:
        names = ", ".join(f"#{n}" for n in self.channels.values())
        print(f"=== 自動リアクション === {self.user} として接続しました（止めるときは control + C）")
        print(f"  対象チャンネル: {names}")
        print(f"  付けるリアクション: {' '.join(self.reactions)}")
        if self.skip_bots:
            print("  ボット・Webhook のメッセージには付けません")
        print("  メッセージが届くのを待っています…\n")

    async def on_message(self, message: discord.Message) -> None:
        if message.channel.id not in self.channels:
            return
        if self.skip_bots and (message.author.bot or message.webhook_id):
            return
        # 参加・ピン留めなどのシステムメッセージは対象外 (通常のメッセージと返信だけ)
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return

        channel_name = self.channels[message.channel.id]
        try:
            for emoji in self.reactions:
                await message.add_reaction(emoji)
            print(f"[{now()}] 👍 #{channel_name} の {message.author.display_name} さんのメッセージに {' '.join(self.reactions)} を付けました")
        except discord.Forbidden:
            print(
                f"[{now()}] ❌ #{channel_name}: 権限が足りません。ボットに「リアクションの追加」「メッセージ履歴を読む」を許可してください。",
                file=sys.stderr,
            )
        except discord.NotFound:
            pass  # リアクションする前にメッセージが消された
        except discord.HTTPException as e:
            print(f"[{now()}] ❌ #{channel_name}: リアクションできませんでした ({e.status} {e.text})", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="指定チャンネルに届いたメッセージ全てに、ボットが自動でリアクションします。")
    parser.add_argument(
        "-c", "--channel", action="append",
        help="対象のチャンネル名 または ID。複数指定可 (既定: .env の DISCORD_DEFAULT_CHANNEL)",
    )
    parser.add_argument("-r", "--reactions", default="👍", metavar="絵文字", help="付けるリアクション (既定: 👍)")
    parser.add_argument("--skip-bots", action="store_true", help="ボット・Webhook のメッセージには付けない")
    args = parser.parse_args()

    token = os.environ.get("DISCORD_BOT_TOKEN")  # notify_discord の import 時に .env を読み込み済み
    channel_keys = args.channel or [c for c in [os.environ.get("DISCORD_DEFAULT_CHANNEL")] if c]
    try:
        if not token or token == "your-bot-token":
            raise RuntimeError("DISCORD_BOT_TOKEN が設定されていません (.env を確認してください)。")
        if not channel_keys:
            raise RuntimeError("対象チャンネルを -c で指定するか、.env に DISCORD_DEFAULT_CHANNEL を設定してください。")
        emojis = parse_emojis(args.reactions)
        if not emojis:
            raise RuntimeError("付けるリアクションを -r で指定してください。")
        # DISCORD_GUILD_ID のサーバー内のチャンネルだけを対象にする (誤操作防止)
        channels = {}
        for key in channel_keys:
            ch = resolve_channel(key)
            channels[int(ch["id"])] = ch["name"]
    except (DiscordError, RuntimeError, requests.RequestException) as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1

    bot = AutoReactBot(channels, emojis, args.skip_bots)
    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        print("❌ トークンが無効です。.env の DISCORD_BOT_TOKEN を確認してください。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    print("\n終了しました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
