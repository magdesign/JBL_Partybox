#!/bin/sh
# Installs PartyBox Remote for the current user. Run it on the phone.
# Needs only what the image has: python3, GTK 4 (python3-gobject), BlueZ.
set -e
cd "$(dirname "$0")"
bin="$HOME/.local/bin"
apps="$HOME/.local/share/applications"
mkdir -p "$apps"
install -D -m 755 partybox-remote.py "$bin/partybox-remote"
sed "s|^Exec=.*|Exec=$bin/partybox-remote|" org.magi.partyboxRemote.desktop \
	> "$apps/org.magi.partyboxRemote.desktop"
echo "PartyBox Remote is installed, open it from the app menu"
