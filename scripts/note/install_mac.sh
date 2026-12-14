#!/bin/bash
# Mac から note へ自動投稿するための設定（最初に1回だけ実行する）
#
#   git clone https://github.com/paji-eth/Spotify.git ~/note-auto/Spotify
#   bash ~/note-auto/Spotify/scripts/note/install_mac.sh
#
# noteのログインだけやり直すとき:  bash ~/note-auto/Spotify/scripts/note/install_mac.sh --login
# 自動投稿を止めるとき:            bash ~/note-auto/Spotify/scripts/note/install_mac.sh --uninstall
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
HOME_DIR="$HOME/note-auto"
VENV="$HOME_DIR/venv"
LABEL="com.paji.note-auto"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = "--uninstall" ]; then
  launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "自動投稿を止めました。記事やログは $HOME_DIR に残っています。"
  exit 0
fi

mkdir -p "$HOME_DIR"
chmod 700 "$HOME_DIR"

if [ "${1:-}" != "--login" ]; then
  echo "1/4 Python の準備をしています…"
  command -v python3 >/dev/null || { echo "python3 が見つかりません。xcode-select --install を実行してから、もう一度どうぞ。"; exit 1; }
  [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q playwright markdown requests
  echo "2/4 ブラウザ（Chromium）を入れています…"
  "$VENV/bin/python" -m playwright install chromium
  [ -f "$HOME_DIR/config.json" ] || echo '{"mode": "draft", "creator": "paji_showgo"}' > "$HOME_DIR/config.json"
fi

if [ "${1:-}" = "--login" ] || [ ! -f "$HOME_DIR/note_auth.json" ]; then
  echo "3/4 noteのログイン画面を開きます。ふつうにログインして、終わったらこの画面で Enter を押してください。"
  "$VENV/bin/python" "$REPO/scripts/note/save_login.py" "$HOME_DIR/note_auth.json"
  chmod 600 "$HOME_DIR/note_auth.json"
fi
[ "${1:-}" = "--login" ] && { echo "ログイン情報を更新しました。"; exit 0; }

echo "4/4 30分ごとに自動で動くように登録しています…"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$VENV/bin/python</string>
    <string>$REPO/scripts/note/mac_post.py</string>
  </array>
  <key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>$HOME_DIR/post.log</string>
  <key>StandardErrorPath</key><string>$HOME_DIR/post.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
</dict>
</plist>
PLIST
launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"

echo ""
echo "設定が終わりました。今は「下書き」モードです（公開はされません）。"
echo "すぐに1回試すときは:  $VENV/bin/python $REPO/scripts/note/mac_post.py"
echo "動いた記録:            $HOME_DIR/post.log"
