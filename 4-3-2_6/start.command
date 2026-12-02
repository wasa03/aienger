#!/bin/zsh
# ダブルクリックで YouTube 動画検索アプリを起動する。止めるときはこのウィンドウを閉じる。
cd "$(dirname "$0")"

URL="http://127.0.0.1:5070"

# すでに起動していればブラウザを開くだけ
if curl -s -o /dev/null "$URL"; then
  open "$URL"
  exit 0
fi

# 必要な部品を準備(初回と、部品が増えたときだけ時間がかかる)
if [ ! -x .venv/bin/python ]; then
  echo "初回の準備をしています…"
  python3 -m venv .venv
fi
if ! .venv/bin/python -c "import flask, dotenv, googleapiclient" 2>/dev/null; then
  echo "必要な部品をインストールしています…"
  .venv/bin/pip install -q -r requirements.txt
fi

echo "YouTube 動画検索アプリを起動しました: $URL"
echo "終了するときは、このウィンドウを閉じてください。"
# サーバーが応答するまで待ってからブラウザを開く(最大 30 秒)
(for i in {1..60}; do
  if curl -s -o /dev/null "$URL"; then open "$URL"; exit 0; fi
  sleep 0.5
done) &
.venv/bin/python -W ignore app.py
