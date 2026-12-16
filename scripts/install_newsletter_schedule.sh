#!/bin/bash
# Instaluje na Macu: podsumowanie newsletterow w kazdy poniedzialek o 7:54.
# Jesli Mac spi o tej porze, zadanie uruchomi sie po obudzeniu.
# Wylaczenie: launchctl unload ~/Library/LaunchAgents/ch.vad.newsletter.plist
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PLIST=~/Library/LaunchAgents/ch.vad.newsletter.plist
chmod +x "$REPO/scripts/newsletter_digest.sh"
mkdir -p ~/Library/LaunchAgents
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ch.vad.newsletter</string>
  <key>ProgramArguments</key><array><string>$REPO/scripts/newsletter_digest.sh</string></array>
  <key>StartCalendarInterval</key><dict>
    <key>Weekday</key><integer>1</integer><key>Hour</key><integer>7</integer><key>Minute</key><integer>54</integer>
  </dict>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null
launchctl load "$PLIST" && echo "OK: podsumowanie w kazdy poniedzialek 7:54. Raporty: $REPO/raporty/"
