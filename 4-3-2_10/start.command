#!/bin/zsh
# ダブルクリックで起動する(自動起動に登録済みなら、ブラウザで開くだけ)
cd "$(dirname "$0")"
PORT=$(grep -E '^PORT=' .env 2>/dev/null | cut -d= -f2)
URL="http://127.0.0.1:${PORT:-5070}"

if curl -s -o /dev/null "$URL"; then
  open "$URL"
  exit 0
fi

[ -x .venv/bin/python ] || ./scripts/setup.sh

echo "Unified Inbox を起動しました: $URL"
echo "終了するときは、このウィンドウを閉じてください。"
(sleep 1.5 && open "$URL") &
.venv/bin/python app.py
