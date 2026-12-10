#!/usr/bin/env python3
"""
Publish an approved Papa Pituitary carousel to Instagram.

Run it from a post folder, e.g.
    python3 papa_post.py ~/Downloads/papa-pituitary/gravitational-valves-children

The folder must contain numbered slides (01-*.jpg, 02-*.jpg, ...) and caption.txt.

Config lives in ~/Downloads/papa-pituitary/config.json:
    {
      "media_repo": "YOUR-GITHUB-USERNAME/papa-pituitary-media",
      "media_branch": "main",
      "graph_version": "v23.0",
      "ig_user_id": "17841451163805413"
    }

The access token lives in ~/Downloads/papa-pituitary/token.txt and is never printed.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
CONF_DIR = os.path.join(HOME, "Downloads", "papa-pituitary")
TOKEN_PATH = os.path.join(CONF_DIR, "token.txt")
CONF_PATH = os.path.join(CONF_DIR, "config.json")
CLONE_PATH = os.path.join(CONF_DIR, "media")

MAX_SLIDES = 10


def die(msg):
    print("\n  " + msg + "\n")
    sys.exit(1)


def load_config():
    if not os.path.exists(TOKEN_PATH):
        die("No token at %s\nPaste your long-lived Instagram token into that file." % TOKEN_PATH)
    token = open(TOKEN_PATH).read().strip()
    if not token:
        die("%s is empty." % TOKEN_PATH)
    if not os.path.exists(CONF_PATH):
        die("No config at %s" % CONF_PATH)
    conf = json.load(open(CONF_PATH))
    for key in ("media_repo",):
        if not conf.get(key):
            die('config.json is missing "%s".' % key)
    conf.setdefault("media_branch", "main")
    conf.setdefault("graph_version", "v23.0")
    return token, conf


def read_post(folder):
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        die("Not a folder: %s" % folder)

    slides = sorted(
        f for f in os.listdir(folder)
        if re.match(r"^\d+[-_].*\.jpe?g$", f, re.I)
    )
    if not slides:
        die("No numbered .jpg slides in %s" % folder)
    if len(slides) > MAX_SLIDES:
        die("Instagram allows at most %d slides; found %d." % (MAX_SLIDES, len(slides)))

    cap_path = os.path.join(folder, "caption.txt")
    if not os.path.exists(cap_path):
        die("No caption.txt in %s" % folder)
    caption = open(cap_path).read()
    # caption.txt also carries the X version below a divider; keep only the IG part
    caption = re.split(r"\n-+\s*X\s*/\s*Twitter\s*-+\n", caption)[0].strip()
    if not caption:
        die("caption.txt has no Instagram caption.")

    return folder, os.path.basename(folder), slides, caption


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        die("Command failed: %s\n%s" % (" ".join(cmd), (p.stderr or p.stdout).strip()))
    return p.stdout.strip()


def ensure_clone(conf):
    url = "https://github.com/%s.git" % conf["media_repo"]
    if not os.path.isdir(os.path.join(CLONE_PATH, ".git")):
        os.makedirs(CONF_DIR, exist_ok=True)
        print("  Cloning %s ..." % conf["media_repo"])
        run(["git", "clone", url, CLONE_PATH])
    else:
        run(["git", "-C", CLONE_PATH, "fetch", "origin"])
        run(["git", "-C", CLONE_PATH, "checkout", conf["media_branch"]])
        run(["git", "-C", CLONE_PATH, "reset", "--hard", "origin/" + conf["media_branch"]])


def push_slides(conf, folder, slug, slides):
    ensure_clone(conf)
    dest = os.path.join(CLONE_PATH, slug)
    os.makedirs(dest, exist_ok=True)
    for name in slides:
        with open(os.path.join(folder, name), "rb") as src, open(os.path.join(dest, name), "wb") as out:
            out.write(src.read())

    run(["git", "-C", CLONE_PATH, "add", "-A"])
    status = run(["git", "-C", CLONE_PATH, "status", "--porcelain"])
    if status:
        run(["git", "-C", CLONE_PATH, "commit", "-m", "slides: %s" % slug])
        print("  Pushing slides ...")
        run(["git", "-C", CLONE_PATH, "push", "origin", conf["media_branch"]])

    base = "https://raw.githubusercontent.com/%s/%s" % (conf["media_repo"], conf["media_branch"])
    return ["%s/%s/%s" % (base, urllib.parse.quote(slug), urllib.parse.quote(n)) for n in slides]


# Tokens issued through "Instagram API with Instagram login" live on
# graph.instagram.com; tokens issued through Unified login live on
# graph.facebook.com. Try the first, fall back to the second, remember which won.
GRAPH_HOSTS = ["graph.instagram.com", "graph.facebook.com"]
_host = {"picked": None}


def _call(host, conf, token, path, params, method):
    base = "https://%s/%s/%s" % (host, conf["graph_version"], path.lstrip("/"))
    params = dict(params or {})
    params["access_token"] = token
    if method == "POST":
        req = urllib.request.Request(base, data=urllib.parse.urlencode(params).encode())
    else:
        req = urllib.request.Request(base + "?" + urllib.parse.urlencode(params))
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def graph(conf, token, path, params, method="GET"):
    hosts = [_host["picked"]] if _host["picked"] else list(GRAPH_HOSTS)
    last = None
    for host in hosts:
        try:
            out = _call(host, conf, token, path, params, method)
            _host["picked"] = host
            return out
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            last = ("Instagram API error %s on %s (%s):\n%s"
                    % (e.code, path, host, body.replace(token, "<token>")))
            if _host["picked"] is None and host != hosts[-1]:
                continue   # wrong host for this token; try the other one
            die(last)
        except urllib.error.URLError as e:
            last = "Could not reach %s: %s" % (host, e)
            if _host["picked"] is None and host != hosts[-1]:
                continue
            die(last)
    die(last or "Instagram API call failed.")


def wait_ready(conf, token, container_id, label):
    for _ in range(30):
        status = graph(conf, token, container_id, {"fields": "status_code"}).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            die("%s ended as %s." % (label, status))
        time.sleep(5)
    die("%s never finished processing." % label)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    assume_yes = "--yes" in sys.argv or "-y" in sys.argv

    folder = args[0] if args else os.getcwd()
    folder, slug, slides, caption = read_post(folder)

    marker = os.path.join(folder, ".posted")
    if os.path.exists(marker) and not assume_yes:
        print("\n  This post was already published on %s" % open(marker).read().strip())
        if input("  Post it again? [y/N] ").strip().lower() != "y":
            sys.exit(0)

    token, conf = load_config()

    print("\n  Post:     %s" % slug)
    print("  Slides:   %d (%s)" % (len(slides), ", ".join(slides)))
    print("  Caption:  %s" % caption.split("\n")[0][:70].strip() + " ...")
    print("  Account:  resolving ...")

    if conf.get("ig_user_id"):
        ig_id = str(conf["ig_user_id"])
        username = graph(conf, token, ig_id, {"fields": "username"}).get("username", "?")
    else:
        me = graph(conf, token, "me", {"fields": "id,username"})
        ig_id, username = me["id"], me.get("username", "?")
    print("            @%s" % username)

    if not assume_yes:
        print()
        if input("  Publish this carousel to @%s? [y/N] " % username).strip().lower() != "y":
            print("\n  Nothing posted.\n")
            sys.exit(0)

    urls = push_slides(conf, folder, slug, slides)

    print("  Building carousel ...")
    children = []
    for i, url in enumerate(urls, 1):
        r = graph(conf, token, "%s/media" % ig_id,
                  {"image_url": url, "is_carousel_item": "true"}, method="POST")
        wait_ready(conf, token, r["id"], "Slide %d" % i)
        children.append(r["id"])
        print("    slide %d ready" % i)

    parent = graph(conf, token, "%s/media" % ig_id,
                   {"media_type": "CAROUSEL",
                    "children": ",".join(children),
                    "caption": caption}, method="POST")
    wait_ready(conf, token, parent["id"], "Carousel")

    published = graph(conf, token, "%s/media_publish" % ig_id,
                      {"creation_id": parent["id"]}, method="POST")
    media_id = published["id"]

    link = graph(conf, token, media_id, {"fields": "permalink"}).get("permalink", "")

    with open(marker, "w") as f:
        f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M"), link))

    print("\n  Posted.  %s\n" % link)


if __name__ == "__main__":
    main()
