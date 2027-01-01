#!/usr/bin/env python3
"""
Papa Pituitary auto-poster. Runs on the Mac mini.

Approved posts live in the public media repo under queue/<NNN-slug>/
(numbered JPEG slides + caption.txt), pushed there by Claude after approval.
At each slot (launchd: Tue/Wed/Fri 12:00 local, plus every day from the 12:10 extra job when DAILY) this script pulls the repo and
publishes the oldest queued post that has not been posted yet. The mini needs
no GitHub push access: slides are already public on raw.githubusercontent.com.

  python3 papa_scheduler.py --scheduled   # what launchd runs (time-window guarded)
  python3 papa_scheduler.py --dry-run     # show what would post next, check slide URLs
  python3 papa_scheduler.py --now         # post the next one right now (asks first)

Dated extras (e.g. holiday posts): a queue folder whose post.json has
"post_on": "YYYY-MM-DD" (and optional "time": "HH:MM", default 09:00) is never
picked by the normal slot. It posts on that date at or after that time, from the
daily extra job (launchd com.papapituitary.extra, 9:00, 12:10 and 17:00, runs --extra),
and doesn't count as the day's slot post. One JPEG = single-image post.

Reels: a dated folder with "type": "reel" in post.json holds reel.mp4, an optional
cover.jpg (9:16) and caption.txt instead of numbered slides.

Video stories: video-stories/<name>/post.json {"post_on","time","type":"story","video_url",
"video_bytes"} is shared as a STORY (never a feed post or Reel) at the extra run on that date.

Collab posts: "collaborators": ["username", ...] (max 3) in any folder's post.json
invites those accounts as co-authors when it posts. If Instagram refuses the
invite, the post goes out without it.

Pause all automatic posting: create ~/papa-pituitary/PAUSE
Posted history: ~/papa-pituitary/posted.json   Log: scheduler.log

X (Twitter): after each Instagram post, the same queue folder also goes to X
(text below the "---- X / Twitter ----" divider in caption.txt, first 4 slides)
when config.json has "x_enabled": true and x_keys.json holds the X login. An X
failure never blocks or undoes the Instagram post. X history: x_posted.json.
"""
import datetime, json, os, re, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import papa_post as pp  # graph(), wait_ready(), load_config(), CONF_DIR, CLONE_PATH
try:
    import papa_x as px
except Exception as _e:  # X support missing or broken: Instagram still posts
    px, PX_IMPORT_ERROR = None, _e

POSTED = os.path.join(pp.CONF_DIR, "posted.json")
LOG = os.path.join(pp.CONF_DIR, "scheduler.log")
PAUSE = os.path.join(pp.CONF_DIR, "PAUSE")
X_POSTED = os.path.join(pp.CONF_DIR, "x_posted.json")
DAILY = True  # regular slot every day (via the 12:10 extra job), not only Tue/Wed/Fri
# Second daily slot (Jan 1 2027): a dated folder with post.json time "17:00" posts at the 5 PM extra run.
WINDOW = (11, 15)  # only auto-post between 11:00 and 14:59 local (covers a late wake)


def log(msg):
    line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def notify(msg):
    try:
        subprocess.run(["osascript", "-e", 'display notification %s with title "Papa Pituitary"' % json.dumps(msg)],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def load_posted():
    return json.load(open(POSTED)) if os.path.exists(POSTED) else {}


def pull(conf):
    url = "https://github.com/%s.git" % conf["media_repo"]
    if not os.path.isdir(os.path.join(pp.CLONE_PATH, ".git")):
        pp.run(["git", "clone", "--depth", "1", url, pp.CLONE_PATH])
    else:
        pp.run(["git", "-C", pp.CLONE_PATH, "fetch", "--depth", "1", "origin", conf["media_branch"]])
        pp.run(["git", "-C", pp.CLONE_PATH, "reset", "--hard", "origin/" + conf["media_branch"]])


def next_post(conf, posted):
    qdir = os.path.join(pp.CLONE_PATH, "queue")
    if not os.path.isdir(qdir):
        return None
    for name in sorted(os.listdir(qdir)):
        folder = os.path.join(qdir, name)
        if not os.path.isdir(folder) or name in posted:
            continue
        meta = {}
        if os.path.exists(os.path.join(folder, "post.json")):
            meta = json.load(open(os.path.join(folder, "post.json")))
        if meta.get("post_on"):
            continue  # dated extras post only on their date (see dated_post)
        nb = meta.get("not_before")
        if nb and datetime.date.today().isoformat() < nb:
            continue
        slides = sorted(f for f in os.listdir(folder) if re.match(r"^\d+[-_].*\.jpe?g$", f, re.I))
        cap = open(os.path.join(folder, "caption.txt")).read()
        cap = re.split(r"\n-+\s*X\s*/\s*Twitter\s*-+\n", cap)[0].strip()
        if not slides or not cap:
            log("skip %s: missing slides or caption" % name)
            continue
        if len(cap) > 2200:
            log("skip %s: caption is %d characters (Instagram max 2200); fix caption.txt" % (name, len(cap)))
            notify("Skipped %s: caption too long" % name)
            continue
        base = "https://raw.githubusercontent.com/%s/%s/queue/%s" % (
            conf["media_repo"], conf["media_branch"], urllib.parse.quote(name))
        return name, [base + "/" + urllib.parse.quote(s) for s in slides[:10]], cap
    return None


def check_urls(urls):
    for u in urls:
        req = urllib.request.Request(u, method="HEAD")
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 200:
                raise RuntimeError("slide not reachable: %s" % u)


EXPECTED_USERNAME = "matthew__goldman_md"


def check_account(conf, token):
    ig = str(conf["ig_user_id"])
    name = pp.graph(conf, token, ig, {"fields": "username"}).get("username", "")
    if name.lower() != conf.get("expected_username", EXPECTED_USERNAME).lower():
        raise RuntimeError("token/account is @%s, expected @%s; refusing to post" % (name, EXPECTED_USERNAME))
    return name


def collaborators(name):
    """Instagram usernames to invite as co-authors: "collaborators" in the folder's post.json (max 3)."""
    try:
        pj = os.path.join(pp.CLONE_PATH, "queue", name, "post.json")
        raw = json.load(open(pj)).get("collaborators") or [] if os.path.exists(pj) else []
        out = []
        for u in raw:
            u = str(u).strip().lstrip("@").lower()
            if re.match(r"^[a-z0-9._]{1,30}$", u) and u != EXPECTED_USERNAME and u not in out:
                out.append(u)
        return out[:3]  # the API accepts at most 3 on creation
    except Exception as e:
        log("collab: could not read collaborators for %s (%s)" % (name, e))
        return []


def ready_container(conf, token, params, collabs, wait):
    """Create a feed container and wait until it is ready, inviting collabs.

    Nothing is public until media_publish, so if Instagram refuses the invite
    (renamed account, collabs turned off...) it is safe to build the container
    again without it: an invite problem must never cost the post its slot.
    """
    ig = str(conf["ig_user_id"])
    # One bad account refuses the whole list, so drop names from the end: list
    # the author first in post.json and they are the last to lose the invite.
    names = list(collabs)
    while names:
        try:
            c = pp.graph(conf, token, "%s/media" % ig, dict(params, collaborators=json.dumps(names)), method="POST")
            wait(c["id"])
            log("collab: inviting %s" % ", ".join("@" + u for u in names))
            return c["id"]
        except (SystemExit, Exception) as e:
            log("collab: invite refused for %s (%s)" % (", ".join(names), e))
            names.pop()
            notify("Collab invite failed; trying %s" % (", ".join(names) or "without it"))
    c = pp.graph(conf, token, "%s/media" % ig, params, method="POST")
    wait(c["id"])
    return c["id"]


def permalink(conf, token, mid):
    try:  # it is live now: a failed lookup must not make the next run post it again
        return pp.graph(conf, token, mid, {"fields": "permalink"}).get("permalink", "")
    except (SystemExit, Exception):
        return ""


def publish(conf, token, urls, caption, collabs=()):
    ig = str(conf["ig_user_id"])
    check_account(conf, token)
    if len(urls) == 1:  # single-image post (a carousel needs at least 2)
        cid = ready_container(conf, token, {"image_url": urls[0], "caption": caption}, collabs,
                              lambda i: pp.wait_ready(conf, token, i, "Image"))
        mid = pp.graph(conf, token, "%s/media_publish" % ig, {"creation_id": cid}, method="POST")["id"]
        return permalink(conf, token, mid)
    kids = []
    for i, u in enumerate(urls, 1):
        r = pp.graph(conf, token, "%s/media" % ig, {"image_url": u, "is_carousel_item": "true"}, method="POST")
        pp.wait_ready(conf, token, r["id"], "Slide %d" % i)
        kids.append(r["id"])
    cid = ready_container(conf, token, {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption},
                          collabs, lambda i: pp.wait_ready(conf, token, i, "Carousel"))
    mid = pp.graph(conf, token, "%s/media_publish" % ig, {"creation_id": cid}, method="POST")["id"]
    return permalink(conf, token, mid)


def publish_reel(conf, token, video_url, cover_url, caption, collabs=()):
    """Publish a Reel that also shows in the feed. Video processing can take minutes."""
    ig = str(conf["ig_user_id"])
    check_account(conf, token)
    params = {"media_type": "REELS", "video_url": video_url, "caption": caption, "share_to_feed": "true"}
    if cover_url:
        params["cover_url"] = cover_url

    def wait(cid):
        for _ in range(60):
            status = pp.graph(conf, token, cid, {"fields": "status_code"}).get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError("Reel container ended as %s" % status)
            time.sleep(10)
        raise RuntimeError("Reel never finished processing")

    cid = ready_container(conf, token, params, collabs, wait)
    mid = pp.graph(conf, token, "%s/media_publish" % ig, {"creation_id": cid}, method="POST")["id"]
    return permalink(conf, token, mid)


def x_post(conf, name):
    """Send a queue folder to X after it went to Instagram. Never raises."""
    if not conf.get("x_enabled"):
        return
    if px is None:
        log("X: not posted, papa_x.py failed to load (%s)" % PX_IMPORT_ERROR); notify("X post failed: %s" % name); return
    xposted = json.load(open(X_POSTED)) if os.path.exists(X_POSTED) else {}
    if name in xposted:
        log("X: %s already posted" % name); return
    try:
        url = px.post(os.path.join(pp.CLONE_PATH, "queue", name), conf)
    except Exception as e:
        log("X: FAILED posting %s: %s" % (name, e)); notify("X post failed: %s" % name); return
    xposted[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "url": url}
    json.dump(xposted, open(X_POSTED, "w"), indent=2)
    log("X: posted %s %s" % (name, url)); notify("Posted to X: %s" % name)


def x_dry_run(conf, name):
    if not (conf.get("x_enabled") or os.path.exists(os.path.join(pp.CONF_DIR, "x_keys.json"))):
        return
    if px is None:
        log("X dry run: papa_x.py failed to load (%s)" % PX_IMPORT_ERROR); return
    try:
        text, images = px.prepare(os.path.join(pp.CLONE_PATH, "queue", name), conf)
        who = px.check_account(px.load_keys(), conf)
        log("X dry run OK: @%s, %d/280 chars, %d images, x_enabled=%s"
            % (who, px.weighted_len(text), len(images), bool(conf.get("x_enabled"))))
    except Exception as e:
        log("X dry run problem: %s" % e)


def read_folder(conf, name):
    folder = os.path.join(pp.CLONE_PATH, "queue", name)
    slides = sorted(f for f in os.listdir(folder) if re.match(r"^\d+[-_].*\.jpe?g$", f, re.I))
    cap = open(os.path.join(folder, "caption.txt")).read()
    cap = re.split(r"\n-+\s*X\s*/\s*Twitter\s*-+\n", cap)[0].strip()
    base = "https://raw.githubusercontent.com/%s/%s/queue/%s" % (
        conf["media_repo"], conf["media_branch"], urllib.parse.quote(name))
    return slides, cap, [base + "/" + urllib.parse.quote(x) for x in slides[:10]]


def pick_video_url(cands, size):
    """First URL that answers 200 with a video/* type and the right length (Meta wants a real video type)."""
    for u in cands:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                ct, ln = r.headers.get("Content-Type", ""), r.headers.get("Content-Length")
                if r.status == 200 and ct.startswith("video/") and (ln is None or int(ln) == size):
                    return u
                log("reel url not usable (%s, %s, %s): %s" % (r.status, ct, ln, u))
        except Exception as e:
            log("reel url not reachable (%s): %s" % (e, u))
    return None


def dated_post(conf, posted):
    """The next dated extra due now (post_on == today and time reached), or None."""
    qdir = os.path.join(pp.CLONE_PATH, "queue")
    if not os.path.isdir(qdir):
        return None
    today, now = datetime.date.today().isoformat(), datetime.datetime.now().strftime("%H:%M")
    for name in sorted(os.listdir(qdir)):
        pj = os.path.join(qdir, name, "post.json")
        if name in posted or not os.path.exists(pj):
            continue
        meta = json.load(open(pj))
        if meta.get("post_on") != today or now < meta.get("time", "09:00"):
            continue
        slides, cap, urls = read_folder(conf, name)
        if meta.get("type") == "reel":
            folder = os.path.join(qdir, name)
            files = [f for f in ("reel.mp4", "cover.jpg") if os.path.exists(os.path.join(folder, f))]
            local = "reel.mp4" in files
            remote = bool(meta.get("video_url") and meta.get("video_bytes"))
            if not (local or remote) or not cap or len(cap) > 2200:
                log("skip dated reel %s: no reel.mp4 or video_url+video_bytes, or caption missing/over 2200" % name)
                continue
            q = urllib.parse.quote(name)
            raw = "https://raw.githubusercontent.com/%s/%s/queue/%s/" % (conf["media_repo"], conf["media_branch"], q)
            size = int(meta["video_bytes"]) if meta.get("video_bytes") else os.path.getsize(os.path.join(folder, "reel.mp4"))
            cands = ([meta["video_url"]] if meta.get("video_url") else []) + ([
                "https://cdn.jsdelivr.net/gh/%s@%s/queue/%s/reel.mp4" % (conf["media_repo"], conf["media_branch"], q)] if local else [])
            video = pick_video_url(cands, size) or (raw + "reel.mp4" if local else meta["video_url"])
            log("reel %s: video from %s" % (name, video))
            return name, [video] + ([raw + "cover.jpg"] if "cover.jpg" in files else []), cap
        if not slides or not cap or len(cap) > 2200:
            log("skip dated %s: missing slides/caption or caption over 2200" % name)
            continue
        return name, urls, cap
    return None


EXTRA_PLIST = os.path.expanduser("~/Library/LaunchAgents/com.papapituitary.extra.plist")


def ensure_extra_agent():
    """Install the daily 9:00 / 12:10 / 17:00 job that posts dated extras. Never raises."""
    try:
        if os.path.exists(EXTRA_PLIST):
            return
        out = os.path.join(pp.CONF_DIR, "extra.out")
        with open(EXTRA_PLIST, "w") as f:
            f.write('''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.papapituitary.extra</string>
  <key>ProgramArguments</key><array><string>%s</string><string>%s</string><string>--extra</string></array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>10</integer></dict>
    <dict><key>Hour</key><integer>17</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key><string>%s</string>
  <key>StandardErrorPath</key><string>%s</string>
</dict></plist>
''' % (sys.executable, os.path.abspath(__file__), out, out))
        r = subprocess.run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), EXTRA_PLIST],
                           capture_output=True, text=True, timeout=30)
        log("extra: installed daily dated-post job (launchctl exit %d)" % r.returncode)
    except Exception as e:
        log("extra: install problem %s" % e)


def extra():
    """Post a dated extra if one is due. Doesn't touch the normal slot."""
    if os.path.exists(PAUSE):
        log("paused (PAUSE file present); no dated post"); return
    token, conf = pp.load_config()
    posted = load_posted()
    pull(conf)
    video_stories(conf, token)
    nxt = dated_post(conf, posted)
    if not nxt:
        return
    name, urls, caption = nxt
    check_urls(urls)
    try:
        if urls[0].split("?")[0].endswith(".mp4"):
            link = publish_reel(conf, token, urls[0], urls[1] if len(urls) > 1 else None, caption, collaborators(name))
        else:
            link = publish(conf, token, urls, caption, collaborators(name))
    except (SystemExit, RuntimeError) as e:
        if isinstance(e, RuntimeError): log(str(e))
        log("FAILED dated post %s" % name); notify("Posting failed: %s" % name); return
    posted = load_posted()
    posted[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "permalink": link, "kind": "dated"}
    json.dump(posted, open(POSTED, "w"), indent=2)
    log("posted dated %s %s" % (name, link)); notify("Posted: %s" % name)
    if not name.startswith("x-"):  # a dated research post (e.g. the 5 PM second slot) gets its story now
        stories()


def main():
    mode = "--scheduled" if "--scheduled" in sys.argv else "--dry-run" if "--dry-run" in sys.argv else "--now"
    if mode == "--scheduled":
        if os.path.exists(PAUSE):
            log("paused (PAUSE file present); nothing posted"); return
        h = datetime.datetime.now().hour
        if not (WINDOW[0] <= h < WINDOW[1]):
            log("outside posting window (%d:00); nothing posted" % h); return
    token, conf = pp.load_config()
    posted = load_posted()
    today = datetime.date.today().isoformat()
    if mode == "--scheduled" and any(v.get("date", "").startswith(today) and v.get("kind") != "dated" for v in posted.values()):
        log("already posted today; nothing posted"); return
    pull(conf)
    if mode == "--scheduled":
        sched = os.path.join(pp.CLONE_PATH, "schedule.json")  # repo-managed: {"skip_dates": ["YYYY-MM-DD"]}
        try:
            skip = json.load(open(sched)).get("skip_dates", []) if os.path.exists(sched) else []
        except Exception as e:
            skip = []; log("schedule.json unreadable: %s" % e)
        if today in skip:
            log("regular slot skipped today (schedule.json skip_dates)"); return
    nxt = next_post(conf, posted)
    if not nxt:
        log("queue empty; nothing posted"); return
    name, urls, caption = nxt
    print("\n  Next:     %s (%d slides)\n  Caption:  %s ...\n" % (name, len(urls), caption.split("\n")[0][:80]))
    check_urls(urls)
    if mode == "--dry-run":
        log("account check: @%s" % check_account(conf, token))
        log("dry run OK: next is %s, %d slides reachable, collab invites: %s"
            % (name, len(urls), ", ".join("@" + u for u in collaborators(name)) or "none"))
        x_dry_run(conf, name); return
    if mode == "--now" and "--yes" not in sys.argv:
        if input("  Publish this now? [y/N] ").strip().lower() != "y":
            print("  Nothing posted."); return
    try:
        link = publish(conf, token, urls, caption, collaborators(name))
    except (SystemExit, RuntimeError) as e:
        if isinstance(e, RuntimeError): log(str(e))
        log("FAILED posting %s (see output above)" % name); notify("Posting failed: %s" % name); raise
    posted[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "permalink": link}
    json.dump(posted, open(POSTED, "w"), indent=2)
    log("posted %s %s" % (name, link)); notify("Posted: %s" % name)
    x_post(conf, name)


INSIGHTS_PLIST = os.path.expanduser("~/Library/LaunchAgents/com.papapituitary.insights.plist")


def insights():
    """Collect Instagram stats (read-only) and make sure they refresh twice a day. Never raises."""
    script = os.path.join(HERE, "papa_insights.py")
    if not os.path.exists(script):
        return
    try:
        if not os.path.exists(INSIGHTS_PLIST):
            out = os.path.join(pp.CONF_DIR, "insights.out")
            with open(INSIGHTS_PLIST, "w") as f:
                f.write('''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.papapituitary.insights</string>
  <key>ProgramArguments</key><array><string>%s</string><string>%s</string><string>--quiet</string></array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>StandardOutPath</key><string>%s</string>
  <key>StandardErrorPath</key><string>%s</string>
</dict></plist>
''' % (sys.executable, script, out, out))
            r = subprocess.run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), INSIGHTS_PLIST],
                               capture_output=True, text=True, timeout=30)
            log("insights: installed twice-daily job (launchctl exit %d)" % r.returncode)
        r = subprocess.run([sys.executable, script, "--quiet"], capture_output=True, text=True, timeout=600)
        log("insights: collected (exit %d)" % r.returncode)
    except Exception as e:
        log("insights: problem %s" % e)


STORIES_POSTED = os.path.join(pp.CONF_DIR, "stories_posted.json")
STORIES_PER_RUN = 4


def stories():
    """Share each posted research post to the Instagram story (cover art + printed DOI).

    Images come from the media repo's stories/<queue folder>.jpg (made by tools/make_story.py).
    Runs after the feed post, only for folders already in posted.json, at most
    STORIES_PER_RUN per run, and never raises: a story problem can't touch the post.
    Saving to the "Research Art" highlight is a phone tap (the API has no highlights).
    """
    try:
        posted = load_posted()
        done = json.load(open(STORIES_POSTED)) if os.path.exists(STORIES_POSTED) else {}
        todo = [n for n in sorted(posted) if n not in done or done[n].get("frame2") == "pending"]
        if not todo:
            return
        token, conf = pp.load_config()
        ig = str(conf["ig_user_id"])
        check_account(conf, token)

        def img(fname):
            return "https://raw.githubusercontent.com/%s/%s/stories/%s.jpg" % (
                conf["media_repo"], conf["media_branch"], urllib.parse.quote(fname))

        def share(url, label):
            c = pp.graph(conf, token, "%s/media" % ig, {"media_type": "STORIES", "image_url": url}, method="POST")
            pp.wait_ready(conf, token, c["id"], "Story %s" % label)
            return pp.graph(conf, token, "%s/media_publish" % ig, {"creation_id": c["id"]}, method="POST")["id"]

        def save():
            json.dump(done, open(STORIES_POSTED, "w"), indent=2)

        shared = 0
        for name in todo:
            if shared >= STORIES_PER_RUN:
                break
            if name not in done:
                url = img(name)
                try:
                    check_urls([url])
                except Exception:
                    if name.startswith("x-"):  # art-only extras have no story image: don't retry them
                        done[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "skipped": "no story image"}
                        save()
                    else:
                        log("story: no image yet for %s" % name)
                    continue
                # Optional second frame (e.g. a quiz answer): stories/<name>-2.jpg, shared right after.
                try:
                    check_urls([img(name + "-2")]); has2 = True
                except Exception:
                    has2 = False
                try:
                    sid = share(url, name)
                except (SystemExit, Exception) as e:
                    log("story: failed for %s (%s)" % (name, e))
                    break
                done[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "story_id": sid}
                if has2:
                    done[name]["frame2"] = "pending"
                save()
                log("story: shared %s" % name); shared += 1
            if done[name].get("frame2") == "pending":
                try:
                    sid2 = share(img(name + "-2"), name + "-2")
                except (SystemExit, Exception) as e:
                    log("story: frame 2 failed for %s (%s); will retry frame 2 only" % (name, e))
                    break
                done[name]["frame2"] = sid2
                save()
                log("story: shared %s-2" % name)
        if shared:
            notify("Story shared: add it to the Research Art highlight")
    except (SystemExit, Exception) as e:
        log("story: problem %s" % e)


def video_stories(conf, token):
    """Share a video as an Instagram STORY on its date (Dr Goldman, Dec 31: videos are stories only).

    Folders live in the media repo's video-stories/<name>/ with post.json
    {"post_on", "time", "type": "story", "video_url", "video_bytes"}. Shared at the
    first extra run on post_on once "time" has passed, recorded in stories_posted.json
    under the folder name. Never falls back to a feed post, a Reel or the cover image:
    if the video link or the story fails, it is logged and retried at the next run
    that same day. Never raises.
    """
    try:
        vdir = os.path.join(pp.CLONE_PATH, "video-stories")
        if not os.path.isdir(vdir):
            return
        today, now = time.strftime("%Y-%m-%d"), time.strftime("%H:%M")
        done = json.load(open(STORIES_POSTED)) if os.path.exists(STORIES_POSTED) else {}
        for name in sorted(os.listdir(vdir)):
            pj = os.path.join(vdir, name, "post.json")
            if name in done or not os.path.exists(pj):
                continue
            meta = json.load(open(pj))
            if meta.get("type") != "story" or meta.get("post_on") != today or now < meta.get("time", "12:00"):
                continue
            url = pick_video_url([meta.get("video_url", "")], int(meta.get("video_bytes") or 0))
            if not url:
                log("video story %s: video link not usable; not posted" % name)
                notify("Video story not posted: %s" % name); continue
            ig = str(conf["ig_user_id"])
            try:
                check_account(conf, token)
                c = pp.graph(conf, token, "%s/media" % ig, {"media_type": "STORIES", "video_url": url}, method="POST")
                for _ in range(60):
                    st = pp.graph(conf, token, c["id"], {"fields": "status_code"}).get("status_code")
                    if st == "FINISHED":
                        break
                    if st in ("ERROR", "EXPIRED"):
                        raise RuntimeError("video story container ended as %s" % st)
                    time.sleep(10)
                else:
                    raise RuntimeError("video story never finished processing")
                sid = pp.graph(conf, token, "%s/media_publish" % ig, {"creation_id": c["id"]}, method="POST")["id"]
            except (SystemExit, Exception) as e:
                log("video story %s: failed (%s); will retry at the next run today" % (name, e))
                notify("Video story failed: %s" % name); continue
            done = json.load(open(STORIES_POSTED)) if os.path.exists(STORIES_POSTED) else {}
            done[name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "story_id": sid, "kind": "video"}
            json.dump(done, open(STORIES_POSTED, "w"), indent=2)
            log("video story: shared %s" % name); notify("Video story shared: %s" % name)
    except (SystemExit, Exception) as e:
        log("video story: problem %s" % e)


if __name__ == "__main__":
    if "--ensure-agents" in sys.argv:
        ensure_extra_agent(); sys.exit(0)
    if "--extra" in sys.argv:
        extra()
        # DAILY research posts (Dr Goldman, Jan 1 2027): the regular slot also runs from the
        # 12:10 extra job, so every day gets one. On days the 12:00 job already posted, the
        # "already posted today" guard skips it; skip_dates still holds history-post days.
        if DAILY and datetime.datetime.now().hour == 12:
            sys.argv.append("--scheduled")
            try:
                main()
            except (SystemExit, Exception) as e:
                log("daily slot (from extra run): %s" % e)
            finally:
                stories(); insights()
        sys.exit(0)
    try:
        main()
    finally:
        if "--scheduled" in sys.argv:
            ensure_extra_agent()
        if "--scheduled" in sys.argv or "--stories" in sys.argv:
            stories()
        if "--scheduled" in sys.argv or "--insights" in sys.argv:
            insights()
