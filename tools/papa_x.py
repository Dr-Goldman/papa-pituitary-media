#!/usr/bin/env python3
"""
Post a queued Papa Pituitary post to X (Twitter). Runs on the Mac mini.

Uses the X API v2 with OAuth 1.0a user keys (they never expire). The four keys
live only in ~/papa-pituitary/x_keys.json on the mini (written by
save-x-keys.command) and are never printed.

The X text is the part of caption.txt below the "---- X / Twitter ----" divider.
Up to 4 slides (default: the first 4) are attached as images.

  python3 papa_x.py --check                 # check keys + account, spend ~1 cent, post nothing
  python3 papa_x.py --dry-run <post-folder> # show text, length and images; post nothing
  python3 papa_x.py --post <post-folder>    # post it now (asks first; --yes skips)

Standard library only (macOS python3 3.9).
"""
import base64, hashlib, hmac, json, os, re, secrets, sys, time, urllib.error, urllib.parse, urllib.request

HOME = os.path.expanduser("~")
CONF_DIR = os.path.join(HOME, "papa-pituitary")
KEYS_PATH = os.path.join(CONF_DIR, "x_keys.json")
CONF_PATH = os.path.join(CONF_DIR, "config.json")
API = "https://api.x.com"
KEY_NAMES = ("api_key", "api_key_secret", "access_token", "access_token_secret")
MAX_IMAGES = 4
MAX_LEN = 280
DIVIDER = re.compile(r"\n-+\s*X\s*/\s*Twitter\s*-+\n")
URL_RE = re.compile(r"https?://\S+")


class XError(RuntimeError):
    pass


def load_keys():
    if not os.path.exists(KEYS_PATH):
        raise XError("No X keys at %s (double-click save-x-keys.command)." % KEYS_PATH)
    keys = json.load(open(KEYS_PATH))
    missing = [k for k in KEY_NAMES if not str(keys.get(k, "")).strip()]
    if missing:
        raise XError("x_keys.json is missing: %s" % ", ".join(missing))
    return {k: str(keys[k]).strip() for k in KEY_NAMES}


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


# ---------- OAuth 1.0a ----------

def _pct(s):
    return urllib.parse.quote(str(s), safe="~-._")


def _auth_header(keys, method, url, query=None):
    oauth = {
        "oauth_consumer_key": keys["api_key"],
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": keys["access_token"],
        "oauth_version": "1.0",
    }
    params = dict(oauth)
    params.update(query or {})  # JSON / multipart bodies are not signed
    norm = "&".join("%s=%s" % kv for kv in sorted((_pct(k), _pct(v)) for k, v in params.items()))
    base = "&".join([method.upper(), _pct(url), _pct(norm)])
    signing_key = "%s&%s" % (_pct(keys["api_key_secret"]), _pct(keys["access_token_secret"]))
    sig = base64.b64encode(hmac.new(signing_key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    oauth["oauth_signature"] = sig
    return "OAuth " + ", ".join('%s="%s"' % (_pct(k), _pct(v)) for k, v in sorted(oauth.items()))


def call(keys, method, path, body=None, query=None):
    url = API + path
    full = url + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(full, data=data, method=method)
    req.add_header("Authorization", _auth_header(keys, method, url, query))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        for v in keys.values():
            text = text.replace(v, "<key>")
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


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    try:
        if "--check" in sys.argv:
            conf, keys = load_conf(), load_keys()
            name = whoami(keys)
            exp = conf.get("x_expected_username", "")
            print("\n  X keys work. Account: @%s" % name)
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
