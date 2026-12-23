#!/usr/bin/env python3
"""
Papa Pituitary insights collector. Runs on the Mac mini, next to papa_post.py.

Reads Instagram analytics for @matthew__goldman_md with the same token the
auto-poster uses (token.txt, never printed) and writes:

  insights.json          latest snapshot: account, follower-online hours,
                         daily account metrics, and per-post metrics
  insights_history.jsonl one line per run (followers + per-post numbers), so
                         growth can be charted over time

  python3 papa_insights.py            # collect now
  python3 papa_insights.py --quiet    # what launchd runs

Read-only: it never posts, edits or deletes anything on Instagram.
Metrics that the token or account can't get (for example, follower metrics
under 100 followers, or a token without insights permission) are recorded
under "errors" instead of stopping the run.
"""
import datetime, json, os, sys, time, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import papa_post as pp  # load_config(), _call(), GRAPH_HOSTS, CONF_DIR

OUT = os.path.join(pp.CONF_DIR, "insights.json")
HIST = os.path.join(pp.CONF_DIR, "insights_history.jsonl")
PAGE = os.path.join(pp.CONF_DIR, "analytics_page.json")   # compact shape the queue's Analytics tab reads
POSTED = os.path.join(pp.CONF_DIR, "posted.json")
QUIET = "--quiet" in sys.argv

# Per-post metrics, asked one by one so an unsupported one can't sink the rest.
MEDIA_METRICS = ["views", "reach", "likes", "comments", "saved", "shares",
                 "total_interactions", "follows", "profile_visits", "profile_activity"]
MAX_MEDIA = 60

_host = {"picked": None}
errors = []


def say(msg):
    if not QUIET:
        print(msg)


def api(conf, token, path, params):
    """GET with the poster's host fallback. Returns dict, or None on error (logged)."""
    hosts = [_host["picked"]] if _host["picked"] else list(pp.GRAPH_HOSTS)
    for host in hosts:
        try:
            out = pp._call(host, conf, token, path, params, "GET")
            _host["picked"] = host
            return out
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace").replace(token, "<token>")
            if _host["picked"] is None and host != hosts[-1]:
                continue
            try:
                msg = json.loads(body).get("error", {}).get("message", body)
            except ValueError:
                msg = body
            errors.append({"path": path.split("/")[-1], "params": {k: v for k, v in params.items()
                           if k in ("metric", "period", "metric_type", "breakdown", "fields")},
                           "status": e.code, "message": msg[:300]})
            return None
        except urllib.error.URLError as e:
            if _host["picked"] is None and host != hosts[-1]:
                continue
            errors.append({"path": path, "message": "network: %s" % e})
            return None
    return None


def value_of(item):
    if "total_value" in item:
        return item["total_value"].get("value")
    vals = item.get("values") or []
    return vals[-1].get("value") if vals else None


def collect():
    token, conf = pp.load_config()
    ig = str(conf["ig_user_id"])
    now = int(time.time())
    snap = {"fetched_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "ig_user_id": ig}

    acct = api(conf, token, ig, {"fields": "username,followers_count,follows_count,media_count"})
    if acct:
        acct.pop("id", None)
    snap["account"] = acct or {}
    say("  account: %s" % json.dumps(snap["account"]))

    # Daily account metrics for the last 28 full days.
    daily = {}
    since, until = now - 28 * 86400, now
    r = api(conf, token, ig + "/insights", {"metric": "reach", "period": "day",
                                            "metric_type": "time_series", "since": since, "until": until})
    for it in (r or {}).get("data", []):
        for v in it.get("values", []):
            daily.setdefault(v["end_time"][:10], {})[it["name"]] = v.get("value")
    r = api(conf, token, ig + "/insights", {"metric": "follower_count", "period": "day",
                                            "since": now - 29 * 86400, "until": now - 86400})
    for it in (r or {}).get("data", []):
        for v in it.get("values", []):
            daily.setdefault(v["end_time"][:10], {})["new_followers"] = v.get("value")
    # Day-by-day totals (one call per day for the last 14 days).
    for d in range(14, 0, -1):
        s = now - d * 86400
        r = api(conf, token, ig + "/insights", {
            "metric": "views,accounts_engaged,profile_views,total_interactions",
            "period": "day", "metric_type": "total_value", "since": s, "until": s + 86400})
        if not r:
            break
        key = datetime.datetime.fromtimestamp(s + 86400).strftime("%Y-%m-%d")
        for it in r.get("data", []):
            daily.setdefault(key, {})[it["name"]] = value_of(it)
    snap["daily"] = dict(sorted(daily.items()))

    # Reach split: followers vs non-followers (last 28 days).
    r = api(conf, token, ig + "/insights", {"metric": "reach", "period": "day", "metric_type": "total_value",
                                            "breakdown": "follow_type", "since": since, "until": until})
    split = {}
    for it in (r or {}).get("data", []):
        for b in it.get("total_value", {}).get("breakdowns", []):
            for res in b.get("results", []):
                split[res["dimension_values"][0]] = res.get("value")
    snap["reach_by_follow_type_28d"] = split

    # When followers are online: hour-of-day (account's local time per Meta), last 7 days.
    r = api(conf, token, ig + "/insights", {"metric": "online_followers", "period": "lifetime",
                                            "since": now - 8 * 86400, "until": now - 86400})
    online = []
    for it in (r or {}).get("data", []):
        for v in it.get("values", []):
            if v.get("value"):
                online.append({"date": v["end_time"][:10], "hours": v["value"]})
    snap["online_followers"] = online

    # Audience (needs 100+ followers).
    aud = {}
    for bd in ("country", "city", "age", "gender"):
        r = api(conf, token, ig + "/insights", {"metric": "follower_demographics", "period": "lifetime",
                                                "metric_type": "total_value", "timeframe": "this_month",
                                                "breakdown": bd})
        for it in (r or {}).get("data", []):
            for b in it.get("total_value", {}).get("breakdowns", []):
                aud[bd] = sorted(({"k": x["dimension_values"][0], "v": x["value"]} for x in b.get("results", [])),
                                 key=lambda x: -x["v"])[:10]
    snap["audience"] = aud

    # Posts.
    media, after = [], None
    while len(media) < MAX_MEDIA:
        p = {"fields": "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count",
             "limit": 25}
        if after:
            p["after"] = after
        r = api(conf, token, ig + "/media", p)
        if not r:
            break
        media.extend(r.get("data", []))
        after = r.get("paging", {}).get("cursors", {}).get("after")
        if not r.get("paging", {}).get("next"):
            break
    posts = []
    for m in media[:MAX_MEDIA]:
        ins, bad = {}, []
        r = api(conf, token, m["id"] + "/insights", {"metric": ",".join(MEDIA_METRICS)})
        if r is None:
            errors.pop()  # batch failed; retry one by one and keep only real failures
            for met in MEDIA_METRICS:
                rr = api(conf, token, m["id"] + "/insights", {"metric": met})
                if rr is None:
                    bad.append(met); last = errors.pop()
                for it in (rr or {}).get("data", []):
                    ins[it["name"]] = value_of(it)
        else:
            for it in r.get("data", []):
                ins[it["name"]] = value_of(it)
        m["insights"] = ins
        if bad:
            m["unavailable"] = bad
            m["unavailable_reason"] = last.get("message", "")[:200]
        posts.append(m)
    if posts and all(not p["insights"] for p in posts):
        errors.append({"path": "media/insights", "message": "no per-post insights returned for any post "
                       "(the token may lack the insights permission)"})
    snap["posts"] = posts
    snap["errors"] = errors
    say("  posts: %d, errors: %d" % (len(posts), len(errors)))
    return snap


def page_doc(snap):
    """Compact document for the queue artifact's Analytics tab (db analytics/latest + growth points)."""
    import re
    posted = json.load(open(POSTED)) if os.path.exists(POSTED) else {}
    by_link = {v.get("permalink"): k for k, v in posted.items()}
    posts = []
    for p in snap["posts"]:
        cap = p.get("caption") or ""
        first = next((l.strip() for l in cap.splitlines() if l.strip()), "")
        m = dict(p.get("insights") or {})
        m.setdefault("likes", p.get("like_count"))
        m.setdefault("comments", p.get("comments_count"))
        posts.append({"id": p["id"], "timestamp": p.get("timestamp"), "permalink": p.get("permalink"),
                      "mediaType": p.get("media_type"), "title": first[:110],
                      "hashtags": sorted(set(t.lower() for t in re.findall(r"#\w+", cap))),
                      "queueFolder": by_link.get(p.get("permalink")), "metrics": m})
    # online_followers hours come keyed 0-23 in Pacific time; shift to Central (+2).
    hours = [0.0] * 24
    days = snap.get("online_followers") or []
    for d in days:
        for h, v in d["hours"].items():
            hours[(int(h) + 2) % 24] += v
    online = [round(v / len(days)) for v in hours] if days else None
    split = snap.get("reach_by_follow_type_28d") or {}
    notes = sorted(set(e.get("params", {}).get("metric", e.get("path", "")) + ": " + e["message"][:90]
                       for e in snap["errors"]))[:12]
    return {"fetchedAt": snap["fetched_at"], "account": snap["account"], "posts": posts,
            "daily": snap.get("daily", {}), "onlineByHour": online, "reachSplit": split,
            "audience": snap.get("audience", {}), "notes": notes}


def main():
    snap = collect()
    with open(PAGE, "w") as f:
        json.dump(page_doc(snap), f, separators=(",", ":"))
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(snap, f, indent=1)
    os.replace(tmp, OUT)
    line = {"t": snap["fetched_at"], "followers": snap["account"].get("followers_count"),
            "media_count": snap["account"].get("media_count"),
            "posts": {p["id"]: dict(p["insights"], likes_f=p.get("like_count"), comments_f=p.get("comments_count"))
                      for p in snap["posts"]}}
    with open(HIST, "a") as f:
        f.write(json.dumps(line) + "\n")
    say("  wrote %s" % OUT)
    for e in snap["errors"][:8]:
        say("  note: %s %s" % (e.get("params", {}).get("metric", e.get("path")), e["message"][:140]))


if __name__ == "__main__":
    try:  # make sure the daily dated-post job exists (installed once, never blocks insights)
        import subprocess
        subprocess.run([sys.executable, os.path.join(HERE, "papa_scheduler.py"), "--ensure-agents"],
                       capture_output=True, timeout=60)
    except Exception:
        pass
    main()
