#!/bin/bash
# 家のMacを「いつでもClaudeがChromeでnoteに記事を入れられる」状態に保つ設定。
#
#   bash ~/note-auto/Spotify/scripts/note/mac_keepalive.sh            設定する
#   bash ~/note-auto/Spotify/scripts/note/mac_keepalive.sh --uninstall 元に戻す
#
# やること
#   1. 以前の自動投稿（noteに断られるもの）を止める
#   2. 電源につないでいる間はMacをスリープさせない（Macのパスワードを聞かれます）
#   3. Chromeが閉じていたら10分以内に自動で開き直す（ログイン時にも開く）
set -u

LABEL="com.paji.keep-chrome"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"
OLD_PLIST="$HOME/Library/LaunchAgents/com.paji.note-auto.plist"

if [ "${1:-}" = "--uninstall" ]; then
  launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Chromeを開き直す設定を外しました。"
  echo "スリープの設定を元に戻すときは: sudo pmset -c sleep 1"
  exit 0
fi

echo "1/3 以前の自動投稿を止めています…"
if [ -f "$OLD_PLIST" ]; then
  launchctl bootout "$DOMAIN" "$OLD_PLIST" 2>/dev/null || true
  rm -f "$OLD_PLIST"
  echo "   止めました。"
else
  echo "   もう止まっています。"
fi

echo "2/3 電源につないでいる間はスリープしないようにします。Macのパスワードを聞かれたら入れてください。"
sudo pmset -c sleep 0 disksleep 0 standby 0 powernap 1 && echo "   設定しました（画面は消えても大丈夫です）。"

echo "3/3 Chromeが閉じていたら自動で開き直すようにしています…"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>-c</string>
    <string>pgrep -xq "Google Chrome" || /usr/bin/open -g -a "Google Chrome"</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>600</integer>
</dict>
</plist>
PLIST
launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"

echo ""
echo "設定が終わりました。"
echo "・Macは電源につないだままにしてください（画面は閉じずに開いたままがおすすめです）。"
echo "・Chromeでnoteにログインしたままにしておいてください。"
