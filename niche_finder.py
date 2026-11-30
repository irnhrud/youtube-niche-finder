#!/usr/bin/env python3
"""YouTube niche finder.

Collects public data through the official YouTube Data API v3 for a list of
seed topics and ranks the topics by how open they look for a new channel.

Usage:
    python3 niche_finder.py --seeds seeds.txt
    python3 niche_finder.py "home espresso" "budget travel japan"
    python3 niche_finder.py --demo            # synthetic data, no API key

Standard library only. The API key is read from .env (YOUTUBE_API_KEY).
"""
import argparse
import csv
import json
import math
import os
import random
import re
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, parse, request

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "cache"
REPORTS = ROOT / "reports"
API = "https://www.googleapis.com/youtube/v3/"

MIN_LONG_SECONDS = 180      # Shorts can be up to 3 minutes; skip them
OUTLIER_MULTIPLE = 3.0      # video views >= 3x its channel's median
SMALL_CHANNEL_SUBS = 20_000
CACHE_MAX_AGE_DAYS = 7      # API terms: do not keep stale data (30 days max)
CACHE_VERSION = 3           # bump when the collected data changes shape or meaning


class QuotaExceeded(Exception):
    pass


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- API client

class YouTube:
    def __init__(self, key):
        self.key = key
        self.units = 0

    def get(self, endpoint, cost, allow_404=False, **params):
        params["key"] = self.key
        url = API + endpoint + "?" + parse.urlencode(params)
        # YouTube sometimes answers 5xx (backendError) for a moment: retry.
        for attempt in range(4):
            try:
                with request.urlopen(url, timeout=30) as resp:
                    data = json.load(resp)
                self.units += cost
                return data
            except error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                try:
                    reason = json.loads(body)["error"]["errors"][0]["reason"]
                except Exception:
                    reason = ""
                if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
                    raise QuotaExceeded(reason)
                if exc.code == 404 and allow_404:
                    return None
                if exc.code >= 500 and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                # never print the URL: it contains the API key
                raise ApiError(f"YouTube API error {exc.code} ({reason or 'unknown'}) on {endpoint}")
            except (error.URLError, TimeoutError) as exc:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise ApiError(f"Network error on {endpoint}: {getattr(exc, 'reason', exc)}")


def parse_duration(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def video_details(yt, ids):
    out = []
    for batch in chunks(ids, 50):
        data = yt.get("videos", 1, part="snippet,statistics,contentDetails",
                      id=",".join(batch), maxResults=50)
        for item in data.get("items", []):
            stats = item.get("statistics", {})
            out.append({
                "id": item["id"],
                "title": item["snippet"]["title"],
                "channel_id": item["snippet"]["channelId"],
                "published_at": item["snippet"]["publishedAt"],
                "views": to_int(stats.get("viewCount")) or 0,
                "likes": to_int(stats.get("likeCount")),
                "comments": to_int(stats.get("commentCount")),
                "duration_s": parse_duration(item["contentDetails"].get("duration")),
            })
    return out


def channel_median(yt, channel_id):
    """Median views of the channel's recent long videos (out of its last 50 uploads).

    Shorts and videos younger than a week are left out: both drag the median
    down and make ordinary long videos look like outliers. Returns None when
    fewer than 3 long videos remain.
    """
    uploads = "UU" + channel_id[2:]
    data = yt.get("playlistItems", 1, allow_404=True, part="contentDetails",
                  playlistId=uploads, maxResults=50)
    if not data:
        return None
    ids = [i["contentDetails"]["videoId"] for i in data.get("items", [])]
    if not ids:
        return None
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    views = [v["views"] for v in video_details(yt, ids)
             if v["duration_s"] >= MIN_LONG_SECONDS and parse_time(v["published_at"]) <= week_ago]
    return statistics.median(views) if len(views) >= 3 else None


def collect_niche(yt, seed, days, region, lang, order, max_channels):
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Two searches (4-20 min and 20+ min) so that Shorts do not eat the sample.
    ids = []
    for duration in ("medium", "long"):
        search = yt.get("search", 100, part="snippet", q=seed, type="video", order=order,
                        publishedAfter=after, maxResults=50, regionCode=region,
                        relevanceLanguage=lang, videoDuration=duration)
        ids += [i["id"]["videoId"] for i in search.get("items", []) if i["id"].get("videoId")]
    ids = list(dict.fromkeys(ids))
    videos = video_details(yt, ids)

    channel_ids = list(dict.fromkeys(v["channel_id"] for v in videos))
    channels = {}
    for batch in chunks(channel_ids, 50):
        data = yt.get("channels", 1, part="snippet,statistics", id=",".join(batch), maxResults=50)
        for item in data.get("items", []):
            stats = item.get("statistics", {})
            channels[item["id"]] = {
                "title": item["snippet"]["title"],
                "created_at": item["snippet"]["publishedAt"],
                "subs": None if stats.get("hiddenSubscriberCount") else to_int(stats.get("subscriberCount")),
                "total_views": to_int(stats.get("viewCount")),
                "video_count": to_int(stats.get("videoCount")),
                "median_views": None,
            }
    # Median needs 2 quota units per channel, so cap it. Channels of the
    # most-viewed videos go first.
    by_views = sorted(videos, key=lambda v: -v["views"])
    ordered = list(dict.fromkeys(v["channel_id"] for v in by_views))
    for cid in ordered[:max_channels]:
        if cid in channels:
            try:
                channels[cid]["median_views"] = channel_median(yt, cid)
            except ApiError:
                pass    # median stays unknown for this channel

    return {
        "v": CACHE_VERSION,
        "seed": seed,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "params": {"days": days, "region": region, "lang": lang, "order": order},
        "videos": videos,
        "channels": channels,
    }


# --------------------------------------------------------------------- cache

def cache_path(seed, days, region, lang, order):
    slug = re.sub(r"[^a-z0-9]+", "-", seed.lower()).strip("-")[:60] or "seed"
    return CACHE / f"{slug}__{days}d_{region}_{lang}_{order}.json"


def load_cached(path):
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["collected_at"])
    except Exception:
        return None
    if data.get("v") != CACHE_VERSION:
        return None
    return data if age <= timedelta(days=CACHE_MAX_AGE_DAYS) else None


# ------------------------------------------------------------------- metrics

def clip01(x):
    return max(0.0, min(1.0, x))


def parse_time(value):
    # drop fractional seconds: Python < 3.11 rejects some of YouTube's formats
    value = re.sub(r"\.\d+", "", value.replace("Z", "+00:00"))
    return datetime.fromisoformat(value)


def niche_metrics(niche):
    now = datetime.now(timezone.utc)
    channels = niche["channels"]
    videos = [v for v in niche["videos"]
              if v["duration_s"] >= MIN_LONG_SECONDS and v["channel_id"] in channels]
    result = {"seed": niche["seed"], "videos": len(videos), "enough_data": len(videos) >= 10}
    if not videos:
        result.update(score=0.0, channels=0, median_views=0, outlier_rate=None,
                      small_wins=0.0, young_share=0.0, concentration=1.0, top=[])
        return result

    rows = []
    for v in videos:
        ch = channels[v["channel_id"]]
        med = ch.get("median_views")
        multiple = (v["views"] / med) if med else None
        subs = ch.get("subs")
        small_win = (subs is not None and subs < SMALL_CHANNEL_SUBS
                     and v["views"] >= max(10_000, 2 * subs))
        rows.append({**v, "channel": ch["title"], "subs": subs,
                     "multiple": multiple, "small_win": small_win})

    with_multiple = [r for r in rows if r["multiple"] is not None]
    outlier_rate = (sum(r["multiple"] >= OUTLIER_MULTIPLE for r in with_multiple)
                    / len(with_multiple)) if with_multiple else None
    small_wins = sum(r["small_win"] for r in rows) / len(rows)

    cids = {r["channel_id"] for r in rows}
    young = sum((now - parse_time(channels[c]["created_at"])).days <= 365 for c in cids)
    young_share = young / len(cids)

    per_channel = {}
    for r in rows:
        per_channel[r["channel_id"]] = per_channel.get(r["channel_id"], 0) + r["views"]
    total = sum(per_channel.values())
    concentration = (sum(sorted(per_channel.values(), reverse=True)[:3]) / total) if total else 1.0

    median_views = statistics.median(r["views"] for r in rows)
    demand = clip01((math.log10(max(median_views, 1)) - 3) / 3)   # 1k -> 0, 1M -> 1

    # Transparent heuristic, not a prediction. Each part is scaled to 0..1.
    score = 100 * (0.25 * demand
                   + 0.25 * clip01((outlier_rate or 0) / 0.4)
                   + 0.25 * clip01(small_wins / 0.3)
                   + 0.15 * clip01(young_share / 0.3)
                   + 0.10 * (1 - clip01(concentration)))

    top = sorted(rows, key=lambda r: (r["multiple"] or 0, r["views"]), reverse=True)[:5]
    result.update(score=round(score, 1), channels=len(cids), median_views=int(median_views),
                  outlier_rate=outlier_rate, small_wins=small_wins, young_share=young_share,
                  concentration=concentration, top=top)
    return result


# -------------------------------------------------------------------- report

def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def num(n):
    if n is None:
        return "?"
    for limit, suffix in ((1_000_000, "M"), (1_000, "K")):
        if n >= limit:
            return f"{n / limit:.1f}{suffix}"
    return str(int(n))


def write_report(metrics, label):
    REPORTS.mkdir(parents=True, exist_ok=True)
    ranked = sorted(metrics, key=lambda m: -m["score"])
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    md_path = REPORTS / f"report_{label}_{stamp}.md"
    csv_path = REPORTS / f"report_{label}_{stamp}.csv"

    lines = [f"# Рейтинг ніш ({stamp})", "",
             "Бал — евристика 0–100, а не прогноз: попит 25%, частка «вистрілів» 25%, "
             "перемоги малих каналів 25%, молоді канали 15%, розпорошеність переглядів 10%.", "",
             "| # | Ніша | Бал | Відео | Канали | Медіана переглядів | Вистріли ≥3× | Перемоги малих | Молоді канали | Топ-3 тримають |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for i, m in enumerate(ranked, 1):
        flag = "" if m["enough_data"] else " ⚠ мало даних"
        lines.append(f"| {i} | {m['seed']}{flag} | {m['score']} | {m['videos']} | {m['channels']} | "
                     f"{num(m['median_views'])} | {pct(m['outlier_rate'])} | {pct(m['small_wins'])} | "
                     f"{pct(m['young_share'])} | {pct(m['concentration'])} |")
    lines += ["", "## Найсильніші відео в кожній ніші", ""]
    for m in ranked:
        lines += [f"### {m['seed']}", ""]
        if not m["top"]:
            lines += ["Немає довгих відео у вибірці.", ""]
            continue
        for r in m["top"]:
            mult = f"{r['multiple']:.1f}× медіани каналу" if r["multiple"] else "медіана невідома"
            lines.append(f"- [{r['title']}](https://www.youtube.com/watch?v={r['id']}) — "
                         f"{r['channel']} ({num(r['subs'])} підписників), "
                         f"{num(r['views'])} переглядів, {mult}")
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["rank", "seed", "score", "videos", "channels", "median_views",
                    "outlier_rate", "small_wins", "young_share", "concentration", "enough_data"])
        for i, m in enumerate(ranked, 1):
            w.writerow([i, m["seed"], m["score"], m["videos"], m["channels"], m["median_views"],
                        "" if m["outlier_rate"] is None else round(m["outlier_rate"], 3),
                        round(m["small_wins"], 3), round(m["young_share"], 3),
                        round(m["concentration"], 3), m["enough_data"]])
    return md_path, csv_path, ranked


# ---------------------------------------------------------------------- demo

def demo_niche(seed, rng, median, spread, small_share, young_share, n_channels):
    now = datetime.now(timezone.utc)
    channels, videos = {}, []
    for c in range(n_channels):
        small = rng.random() < small_share
        subs = int(rng.uniform(200, 15_000)) if small else int(rng.uniform(30_000, 2_000_000))
        age = rng.randint(30, 360) if rng.random() < young_share else rng.randint(400, 4000)
        cid = f"UCdemo{abs(hash((seed, c))) % 10**12:012d}"
        channels[cid] = {"title": f"{seed.title()} Channel {c + 1}", "subs": subs,
                         "created_at": (now - timedelta(days=age)).isoformat(),
                         "total_views": subs * 80, "video_count": rng.randint(10, 400),
                         "median_views": max(200, int(rng.lognormvariate(math.log(median), 0.8)))}
    cids = list(channels)
    for i in range(45):
        cid = rng.choice(cids)
        base = channels[cid]["median_views"]
        videos.append({"id": f"demo{abs(hash((seed, i))) % 10**7:07d}",
                       "title": f"{seed.title()} video {i + 1}", "channel_id": cid,
                       "published_at": (now - timedelta(days=rng.randint(1, 90))).isoformat(),
                       "views": int(base * rng.lognormvariate(0, spread)), "likes": None,
                       "comments": None, "duration_s": rng.choice([45, 420, 600, 780, 1200])})
    return {"seed": seed, "collected_at": now.isoformat(), "params": {"demo": True},
            "videos": videos, "channels": channels}


def demo_data():
    rng = random.Random(7)
    specs = [("demo: open niche", 40_000, 1.3, 0.6, 0.4, 30),
             ("demo: crowded giants", 300_000, 0.5, 0.05, 0.02, 6),
             ("demo: low demand", 1_500, 0.9, 0.7, 0.3, 25),
             ("demo: average", 20_000, 0.9, 0.3, 0.15, 18)]
    return [demo_niche(s, rng, *rest) for s, *rest in specs]


# ----------------------------------------------------------------------- CLI

def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def read_seeds(args):
    seeds = list(args.topics)
    if args.seeds:
        for line in Path(args.seeds).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                seeds.append(line)
    return list(dict.fromkeys(seeds))


def main():
    ap = argparse.ArgumentParser(description="Rank YouTube niches for a new channel.")
    ap.add_argument("topics", nargs="*", help="seed topics, e.g. \"home espresso\"")
    ap.add_argument("--seeds", help="text file with one seed topic per line")
    ap.add_argument("--days", type=int, default=90, help="look at videos from the last N days")
    ap.add_argument("--region", default="US")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--order", default="relevance", choices=["relevance", "viewCount", "date"])
    ap.add_argument("--max-channels", type=int, default=20,
                    help="channels per niche to compute a median for (2 quota units each)")
    ap.add_argument("--refresh", action="store_true", help="ignore cached data")
    ap.add_argument("--demo", action="store_true", help="synthetic data, no API key needed")
    args = ap.parse_args()

    if args.demo:
        md, csv_file, ranked = write_report([niche_metrics(n) for n in demo_data()], "demo")
    else:
        seeds = read_seeds(args)
        if not seeds:
            ap.error("give seed topics or --seeds seeds.txt (or try --demo)")
        load_env()
        key = os.environ.get("YOUTUBE_API_KEY", "").strip()
        if not key:
            raise SystemExit("YOUTUBE_API_KEY is not set. Copy .env.example to .env and add your key (see README).")
        yt = YouTube(key)
        per_seed = 204 + 2 * args.max_channels
        print(f"{len(seeds)} seeds, up to ~{per_seed} quota units each "
              f"(~{per_seed * len(seeds)} total, daily free quota is 10,000). Cached seeds cost 0.")
        CACHE.mkdir(parents=True, exist_ok=True)
        niches = []
        for seed in seeds:
            path = cache_path(seed, args.days, args.region, args.lang, args.order)
            data = None if args.refresh else load_cached(path)
            if data:
                print(f"  cache  {seed}")
            else:
                try:
                    data = collect_niche(yt, seed, args.days, args.region, args.lang,
                                         args.order, args.max_channels)
                except QuotaExceeded:
                    print(f"  quota exhausted at \"{seed}\" - reporting on what was collected. "
                          "Quota resets at midnight Pacific time.")
                    break
                except ApiError as exc:
                    print(f"  skip   {seed}  ({exc})")
                    continue
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                print(f"  fetch  {seed}  ({len(data['videos'])} videos)")
            niches.append(data)
        print(f"Quota used this run: ~{yt.units} units")
        if not niches:
            raise SystemExit("Nothing collected.")
        md, csv_file, ranked = write_report([niche_metrics(n) for n in niches], "niches")

    print("\nTop niches:")
    for i, m in enumerate(ranked[:10], 1):
        print(f"  {i:>2}. {m['score']:>5}  {m['seed']}")
    print(f"\nReport: {md}\nCSV:    {csv_file}")


if __name__ == "__main__":
    sys.exit(main())
