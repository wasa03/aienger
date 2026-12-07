#!/bin/zsh
# ログイン時に自動で起動するよう登録する(落ちても自動で再起動する)
set -e
cd "$(dirname "$0")/.."
APP_DIR="$(pwd)"
LABEL="local.unified-inbox"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

[ -f .env ] || { echo ".env がありません。README の手順で作成してください。"; exit 1; }
[ -x .venv/bin/python ] || ./scripts/setup.sh
mkdir -p logs "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$APP_DIR/.venv/bin/python</string>
    <string>$APP_DIR/app.py</string>
  </array>
  <key>WorkingDirectory</key><string>$APP_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$APP_DIR/logs/app.log</string>
  <key>StandardErrorPath</key><string>$APP_DIR/logs/app.log</string>
</dict>
</plist>
PLIST

# 登録済みなら一度止める(止まりきるまで最大 10 秒待つ)
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
for i in {1..20}; do
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
  sleep 0.5
done
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "自動起動に登録しました。ログ: $APP_DIR/logs/app.log"
