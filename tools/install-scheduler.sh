#!/bin/bash
# Installs the Papa Pituitary auto-poster on this Mac (Tue/Wed/Fri 12:00 local time).
set -e
D="$HOME/papa-pituitary"
REPO="$D/media"
mkdir -p "$D"
if [ ! -d "$REPO/.git" ]; then git clone --depth 1 https://github.com/Dr-Goldman/papa-pituitary-media.git "$REPO"; else git -C "$REPO" fetch --depth 1 origin main && git -C "$REPO" reset --hard origin/main; fi
cp "$REPO/tools/papa_post.py" "$REPO/tools/papa_scheduler.py" "$REPO/tools/papa_x.py" "$REPO/tools/save-x-keys.command" "$D/"
chmod +x "$D/save-x-keys.command"
PY=$(command -v python3)
PLIST="$HOME/Library/LaunchAgents/com.papapituitary.scheduler.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.papapituitary.scheduler</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$D/papa_scheduler.py</string><string>--scheduled</string></array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>12</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>12</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>12</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$D/scheduler.out</string>
  <key>StandardErrorPath</key><string>$D/scheduler.out</string>
</dict></plist>
PL
launchctl bootout gui/$(id -u) "$PLIST" 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
echo "Installed. Slots: Tue/Wed/Fri 12:00. Dry run:"
"$PY" "$D/papa_scheduler.py" --dry-run || true
