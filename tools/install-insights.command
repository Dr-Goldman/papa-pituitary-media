#!/bin/bash
# Papa Pituitary: install the read-only Instagram insights collector on this Mac mini.
# Double-click to run. It never prints or copies the token.
set -e
D="$HOME/papa-pituitary"
[ -d "$D" ] || { echo "No $D folder here. Run this on the Mac mini."; read -n1; exit 1; }
curl -fsSL https://raw.githubusercontent.com/Dr-Goldman/papa-pituitary-media/claude/project-thread-lzaq6w/tools/papa_insights.py -o "$D/papa_insights.py"
PY=$(/usr/libexec/PlistBuddy -c "Print :ProgramArguments:0" "$HOME/Library/LaunchAgents/com.papapituitary.scheduler.plist" 2>/dev/null || command -v python3)
echo "Collecting insights with $PY ..."
"$PY" "$D/papa_insights.py" || true
PLIST="$HOME/Library/LaunchAgents/com.papapituitary.insights.plist"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.papapituitary.insights</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$D/papa_insights.py</string><string>--quiet</string></array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$D/insights.out</string>
  <key>StandardErrorPath</key><string>$D/insights.out</string>
</dict></plist>
PL
launchctl bootout gui/$(id -u) "$PLIST" 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
echo
echo "Done. Insights now refresh at 6:30 AM and 6:30 PM. You can close this window."
