#!/bin/bash
# Instaluje na Macu automatyczna aktualizacje co 14 dni (launchd).
# Jesli Mac spi o tej porze, zadanie uruchomi sie po obudzeniu.
# Wylaczenie: launchctl unload ~/Library/LaunchAgents/ch.vad.update.plist
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PLIST=~/Library/LaunchAgents/ch.vad.update.plist
chmod +x "$REPO/scripts/update_all.sh"
mkdir -p ~/Library/LaunchAgents
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ch.vad.update</string>
  <key>ProgramArguments</key><array><string>$REPO/scripts/update_all.sh</string></array>
  <key>StartInterval</key><integer>1209600</integer>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null
launchctl load "$PLIST" && echo "OK: aktualizacja co 14 dni. Log: $REPO/data/update.log"
