#!/usr/bin/env python3
"""
Post a queued Papa Pituitary post to X (Twitter). Runs on the Mac mini.

Uses the X API v2 with OAuth 2.0 (Authorization Code + PKCE; new X apps can no
longer use OAuth 1.0a). x-login.command does the one-time sign-in; the client
secret and tokens live only in ~/papa-pituitary/x_keys.json on the mini
(mode 600) and are never printed. Access tokens last 2 hours and are refreshed
automatically; X rotates the refresh token on every refresh, so the newest one is
always saved back.

The X text is the part of caption.txt below the "---- X / Twitter ----" divider.
Up to 4 slides (default: the first 4) are attached as images.

  python3 papa_x.py --login                 # one-time sign-in (x-login.command runs this)
  python3 papa_x.py --check                 # check login + account, spend ~1 cent, post nothing
  python3 papa_x.py --dry-run <post-folder> # show text, length and images; post nothing
  python3 papa_x.py --post <post-folder>    # post it now (asks first; --yes skips)

Standard library only (macOS python3 3.9).
"""
import base64, hashlib, http.server, json, os, re, secrets, sys, time, urllib.error, urllib.parse, urllib.request, webbrowser

HOME = os.path.expanduser("~")
CONF_DIR = os.path.join(HOME, "papa-pituitary")
KEYS_PATH = os.path.join(CONF_DIR, "x_keys.json")
CONF_PATH = os.path.join(CONF_DIR, "config.json")
API = "https://api.x.com"
KEY_NAMES = ("client_id", "client_secret")
SCOPES = "tweet.read tweet.write users.read media offline.access"
REDIRECT = "http://127.0.0.1:8765/callback"
MAX_IMAGES = 4
MAX_LEN = 280
DIVIDER = re.compile(r"\n-+\s*X\s*/\s*Twitter\s*-+\n")
URL_RE = re.compile(r"https?://\S+")


class XError(RuntimeError):
    pass


def load_keys():
    if not os.path.exists(KEYS_PATH):
        raise XError("No X login at %s (double-click x-login.command)." % KEYS_PATH)
    keys = json.load(open(KEYS_PATH))
    missing = [k for k in KEY_NAMES if not str(keys.get(k, "")).strip()]
    if missing:
        raise XError("x_keys.json is missing: %s" % ", ".join(missing))
    return keys


def load_conf():
    return json.load(open(CONF_PATH)) if os.path.exists(CONF_PATH) else {}


# ---------- text ----------

def x_text(caption_full):
    """The X section of caption.txt, or '' if there is none."""
    parts = DIVIDER.split(caption_full, maxsplit=1)
    return parts[1].strip() if len(parts) == 2 else ""


def weighted_len(text):
    """X's counting: every URL is 23; most CJK/emoji count 2; everything else 1."""
    n = 0
    for chunk in URL_RE.split(text):
        for ch in chunk:
            o = ord(ch)
            light = (o <= 0x10FF or 0x2000 <= o <= 0x200D or 0x2010 <= o <= 0x201F or 0x2032 <= o <= 0x2037)
            n += 1 if light else 2
    return n + 23 * len(URL_RE.findall(text))


def pick_images(folder, slides, conf):
    """Slides to attach: post.json "x_slides" (e.g. [1, 2, 7]) or the first 4."""
    meta_path = os.path.join(folder, "post.json")
    want = None
    if os.path.exists(meta_path):
        want = json.load(open(meta_path)).get("x_slides")
    if want:
        chosen = [slides[i - 1] for i in want if 1 <= i <= len(slides)]
    else:
        chosen = slides[:conf.get("x_images", MAX_IMAGES)]
    return chosen[:MAX_IMAGES]


# ---------- OAuth 2.0 (Authorization Code + PKCE, confidential client) ----------

def _basic(keys):
    raw = ("%s:%s" % (keys["client_id"], keys["client_secret"])).encode()
    return "Basic " + base64.b64encode(raw).decode()


def _save_keys(keys):
    tmp = KEYS_PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keys, f, indent=2)
    os.replace(tmp, KEYS_PATH)


def token_request(keys, form):
    """POST /2/oauth2/token (code exchange or refresh). Returns the JSON reply."""
    form = dict(form, client_id=keys["client_id"])
    req = urllib.request.Request(API + "/2/oauth2/token", data=urllib.parse.urlencode(form).encode())
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Authorization", _basic(keys))
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        for k in ("client_secret", "refresh_token", "access_token"):
            if keys.get(k):
                text = text.replace(keys[k], "<%s>" % k)
        raise XError("X login error %s: %s. If this keeps happening, double-click x-login.command again."
                     % (e.code, text[:300]))


def store_tokens(keys, reply):
    if not reply.get("access_token") or not reply.get("refresh_token"):
        raise XError("X login reply had no access/refresh token (is offline.access allowed?).")
    keys["access_token"] = reply["access_token"]
    keys["refresh_token"] = reply["refresh_token"]   # X rotates refresh tokens: always keep the newest
    keys["expires_at"] = int(time.time()) + int(reply.get("expires_in", 7200))
    _save_keys(keys)
    return keys


def access_token(keys):
    """A valid access token, refreshing (and saving the rotated refresh token) when needed."""
    if keys.get("access_token") and keys.get("expires_at", 0) - time.time() > 300:
        return keys["access_token"]
    if not keys.get("refresh_token"):
        raise XError("No X login saved yet. Double-click x-login.command on the mini.")
    store_tokens(keys, token_request(keys, {"grant_type": "refresh_token",
                                            "refresh_token": keys["refresh_token"]}))
    return keys["access_token"]


def call(keys, method, path, body=None, query=None):
    full = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(full, data=data, method=method)
    req.add_header("Authorization", "Bearer " + access_token(keys))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        for k in ("client_secret", "refresh_token", "access_token"):
            if keys.get(k):
                text = text.replace(keys[k], "<%s>" % k)
        raise XError("X API error %s on %s %s: %s" % (e.code, method, path, text[:600]))
    except urllib.error.URLError as e:
        raise XError("Could not reach api.x.com: %s" % e)


# ---------- actions ----------

def whoami(keys):
    return call(keys, "GET", "/2/users/me").get("data", {}).get("username", "")


def check_account(keys, conf):
    name = whoami(keys)
    expected = conf.get("x_expected_username", "").lstrip("@")
    if not expected:
        raise XError("X keys work for @%s, but config.json has no \"x_expected_username\"; refusing to post." % name)
    if name.lower() != expected.lower():
        raise XError("X keys are for @%s, expected @%s; refusing to post." % (name, expected))
    return name


def upload_image(keys, path):
    raw = open(path, "rb").read()
    if len(raw) > 5 * 1024 * 1024:
        raise XError("%s is over X's 5 MB image limit." % os.path.basename(path))
    r = call(keys, "POST", "/2/media/upload",
             body={"media": base64.b64encode(raw).decode(), "media_category": "tweet_image"})
    mid = r.get("data", {}).get("id")
    if not mid:
        raise XError("Upload of %s returned no media id: %s" % (os.path.basename(path), json.dumps(r)[:300]))
    return mid


def prepare(folder, conf=None):
    """Read a queue folder -> (text, [image paths]). Raises XError if it can't go to X."""
    conf = conf or load_conf()
    folder = os.path.abspath(os.path.expanduser(folder))
    slides = sorted(f for f in os.listdir(folder) if re.match(r"^\d+[-_].*\.jpe?g$", f, re.I))
    cap_path = os.path.join(folder, "caption.txt")
    text = x_text(open(cap_path).read()) if os.path.exists(cap_path) else ""
    if not text:
        raise XError("%s has no \"---- X / Twitter ----\" text; not posting to X." % os.path.basename(folder))
    n = weighted_len(text)
    if n > MAX_LEN:
        raise XError("%s X text is %d characters (limit %d); not posting to X." % (os.path.basename(folder), n, MAX_LEN))
    return text, [os.path.join(folder, s) for s in pick_images(folder, slides, conf)]


def post(folder, conf=None, keys=None):
    """Post a queue folder to X. Returns the post URL."""
    conf = conf or load_conf()
    keys = keys or load_keys()
    text, images = prepare(folder, conf)
    name = check_account(keys, conf)
    media_ids = [upload_image(keys, p) for p in images]
    body = {"text": text}
    if media_ids:
        body["media"] = {"media_ids": media_ids}
    r = call(keys, "POST", "/2/tweets", body=body)
    tid = r.get("data", {}).get("id")
    if not tid:
        raise XError("Post returned no id: %s" % json.dumps(r)[:300])
    return "https://x.com/%s/status/%s" % (name, tid)


def login():
    """One-time: ask for Client ID/Secret, sign in at x.com in the browser, save tokens."""
    import getpass
    print("\n  From the X Developer Console (your app -> Keys and tokens -> OAuth 2.0):")
    cid = input("  Client ID: ").strip()
    csec = getpass.getpass("  Client Secret (hidden): ").strip()
    if not cid or not csec:
        raise XError("Client ID and Client Secret are both needed.")
    keys = {"client_id": cid, "client_secret": csec}
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(24)
    url = "https://x.com/i/oauth2/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": cid, "redirect_uri": REDIRECT, "scope": SCOPES,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if urllib.parse.urlparse(self.path).path != "/callback":
                self.send_response(404); self.end_headers(); return
            got.update({k: v[0] for k, v in q.items()})
            ok = q.get("state", [""])[0] == state and "code" in q
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(("<h2>%s</h2>You can close this tab and go back to Terminal." %
                              ("Signed in to X." if ok else "X sign-in did not finish.")).encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
    srv.timeout = 300
    print("\n  Opening x.com in your browser. Sign in as the account to post from and tap Authorize.\n")
    webbrowser.open(url)
    deadline = time.time() + 300
    while "code" not in got and "error" not in got and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if got.get("state") != state or "code" not in got:
        raise XError("X sign-in did not complete (%s)." % got.get("error", "timed out"))
    store_tokens(keys, token_request(keys, {"grant_type": "authorization_code", "code": got["code"],
                                            "redirect_uri": REDIRECT, "code_verifier": verifier}))
    return whoami(keys)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    try:
        if "--login" in sys.argv:
            name = login()
            print("\n  Saved. Signed in to X as @%s." % name)
            print('  Next: tell Claude in the Papa Pituitary thread that you are done.\n')
            return
        if "--check" in sys.argv:
            conf, keys = load_conf(), load_keys()
            name = whoami(keys)
            exp = conf.get("x_expected_username", "")
            print("\n  X login works. Account: @%s" % name)
            if not exp:
                print('  Set "x_expected_username": "%s" in config.json to allow posting.' % name)
            elif exp.lstrip("@").lower() != name.lower():
                print("  WARNING: config expects @%s; posting will be refused." % exp)
            print()
            return
        if not args:
            print(__doc__); return
        text, images = prepare(args[0])
        print("\n  X text (%d/280):\n\n%s\n\n  Images: %s\n" % (weighted_len(text), text,
              ", ".join(os.path.basename(p) for p in images) or "none"))
        if "--post" not in sys.argv:
            return
        if "--yes" not in sys.argv and input("  Post this to X now? [y/N] ").strip().lower() != "y":
            print("  Nothing posted."); return
        print("  Posted: %s\n" % post(args[0]))
    except XError as e:
        print("\n  " + str(e) + "\n"); sys.exit(1)


if __name__ == "__main__":
    main()
