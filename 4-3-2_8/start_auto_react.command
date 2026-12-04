#!/bin/zsh
# ダブルクリックで自動リアクションを起動する。いつものチャンネルに届いたメッセージ全てにボットが 👍 を付ける(ウィンドウを開いている間ずっと動く)。
cd "$(dirname "$0")"

# 必要な部品を準備(初回だけ時間がかかる)
if [ ! -x .venv/bin/python ]; then
  echo "初回の準備をしています…"
  python3 -m venv .venv
fi
if ! .venv/bin/python -c "import requests, dotenv, discord" 2>/dev/null; then
  echo "必要な部品をインストールしています…"
  .venv/bin/pip install -q -r requirements.txt
fi

.venv/bin/python -W ignore auto_react.py
echo ""
echo "このウィンドウは閉じてかまいません。"
