#!/bin/bash
# Saves the four X (Twitter) API keys for the Papa Pituitary auto-poster.
# Paste each one when asked (nothing shows while you paste). They are stored only
# in ~/papa-pituitary/x_keys.json on this Mac and never leave it.
cd "$HOME/papa-pituitary" || exit 1
echo; echo "  Paste each key from the X Developer Console, then press Return."; echo
read -r -s -p "  API Key (Consumer Key): " K1; echo
read -r -s -p "  API Key Secret (Consumer Secret): " K2; echo
read -r -s -p "  Access Token: " K3; echo
read -r -s -p "  Access Token Secret: " K4; echo
umask 077
K1="$K1" K2="$K2" K3="$K3" K4="$K4" /usr/bin/python3 -c '
import json, os
v = {k: os.environ[e].strip() for k, e in (("api_key","K1"),("api_key_secret","K2"),("access_token","K3"),("access_token_secret","K4"))}
json.dump(v, open("x_keys.json", "w"), indent=2)
print("\n  Saved x_keys.json (lengths %s)." % ", ".join(str(len(x)) for x in v.values()))'
chmod 600 x_keys.json
echo "  Checking the keys with X (posts nothing) ..."
/usr/bin/python3 papa_x.py --check
read -n 1 -s -r -p "  Press any key to close."
