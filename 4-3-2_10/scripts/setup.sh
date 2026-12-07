#!/bin/zsh
# 仮想環境を作り、必要な部品をインストールする(初回と requirements.txt を変えたとき)
set -e
cd "$(dirname "$0")/.."
# 新しい Python を優先する(3.9 は Google のライブラリのサポートが終了している)
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "準備ができました"
