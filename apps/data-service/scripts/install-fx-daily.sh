#!/bin/zsh
# Install (or remove) the launchd agent that runs the daily FX job.
#
#   scripts/install-fx-daily.sh                 install, weekdays at 12:30 local time
#   scripts/install-fx-daily.sh 13 05           install at 13:05
#   scripts/install-fx-daily.sh --only-alerts   refresh daily, but notify only when an
#                                               alert fires or a source fails
#   scripts/install-fx-daily.sh --remove        unload and delete
#
# 12:30 is chosen for a machine on Australian eastern time: CFETS publishes at
# 09:15 Beijing, which is 12:15 AEDT and 11:15 AEST. If the Mac is asleep at
# that minute, launchd runs the job once when it wakes.
#
# Output goes to ~/Library/Logs/stockviewer-fx-daily.log. Notifications are
# posted through osascript, so macOS attributes them to Script Editor; allow
# its notifications in System Settings if none appear.
set -eu

LABEL="com.stockviewer.fx-daily"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
SCRIPT="${0:A:h}/fx-daily.sh"
LOG="$HOME/Library/Logs/stockviewer-fx-daily.log"

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed $LABEL"
  exit 0
fi

job_args=""
if [[ "${1:-}" == "--only-alerts" ]]; then
  job_args="
    <string>--only-alerts</string>"
  shift
fi

HOUR=${1:-12}
MINUTE=${2:-30}

chmod +x "$SCRIPT"

intervals=""
for weekday in 1 2 3 4 5; do
  intervals+="
    <dict>
      <key>Weekday</key><integer>$weekday</integer>
      <key>Hour</key><integer>$HOUR</integer>
      <key>Minute</key><integer>$MINUTE</integer>
    </dict>"
done

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>$SCRIPT</string>$job_args
  </array>
  <key>StartCalendarInterval</key>
  <array>$intervals
  </array>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID" "$PLIST"
echo "Installed $LABEL: weekdays at $(printf '%02d:%02d' $HOUR $MINUTE)${job_args:+, notifying only on alerts or errors}, log $LOG"
echo "Run it now with: launchctl kickstart gui/$UID/$LABEL"
