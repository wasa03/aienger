#!/bin/zsh
# 自動起動の登録を解除する
LABEL="local.unified-inbox"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "自動起動を解除しました"
