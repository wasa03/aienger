#!/bin/zsh
# ダブルクリックで Discord 通知ツールを起動する。schedule.json に書いた時刻に自動通知する(ウィンドウを開いている間ずっと動く)。
cd "$(dirname "$0")"

if [ ! -f schedule.json ]; then
  cp schedule.example.json schedule.json
  echo "schedule.json を作成しました。通知内容を書き換えて保存してから、もう一度ダブルクリックしてください。"
  open -e schedule.json
  exit 0
fi

# 必要な部品を準備(初回だけ時間がかかる)
if [ ! -x .venv/bin/python ]; then
  echo "初回の準備をしています…"
  python3 -m venv .venv
fi
if ! .venv/bin/python -c "import requests, dotenv, discord" 2>/dev/null; then
  echo "必要な部品をインストールしています…"
  .venv/bin/pip install -q -r requirements.txt
fi

.venv/bin/python -W ignore notify_discord.py --schedule schedule.json
echo ""
echo "このウィンドウは閉じてかまいません。"
