#!/bin/zsh
# ダブルクリックで LINE 送信ツールを起動する。質問に答えて入力すると送信できる。
cd "$(dirname "$0")"

# 必要な部品を準備(初回だけ時間がかかる)
if [ ! -x .venv/bin/python ]; then
  echo "初回の準備をしています…"
  python3 -m venv .venv
fi
if ! .venv/bin/python -c "import requests, dotenv" 2>/dev/null; then
  echo "必要な部品をインストールしています…"
  .venv/bin/pip install -q -r requirements.txt
fi

.venv/bin/python -W ignore send_line.py
echo ""
echo "このウィンドウは閉じてかまいません。"
