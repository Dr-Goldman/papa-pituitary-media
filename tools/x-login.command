#!/bin/bash
# One-time X (Twitter) sign-in for the Papa Pituitary auto-poster.
# Paste the app's OAuth 2.0 Client ID and Client Secret, then approve in the browser.
# Everything is saved only in ~/papa-pituitary/x_keys.json on this Mac.
cd "$HOME/papa-pituitary" || exit 1
/usr/bin/python3 papa_x.py --login
read -n 1 -s -r -p "  Press any key to close."
