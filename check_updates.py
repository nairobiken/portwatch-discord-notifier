import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

TRACKER_URL = "https://portwatch-vi.xyz/data/tracker.json"
COMMUNITY_URL = "https://portwatch-vi.xyz/data/community.json"
MODS_URL = "https://portwatch-vi.xyz/data/mods.json"
PINNED_URL = "https://portwatch-vi.xyz/data/pinned.json"

SITE_URL = "https://portwatch-vi.xyz/"
LAB_URL = "https://portwatch-vi.xyz/lab/"
MODS_PAGE_URL = "https://portwatch-vi.xyz/mods/"
STATE_FILE = "state.json"

USER_AGENT = "PortWatchDiscordNotifier/4.0 (+https://portwatch-vi.xyz/)"

# --- Notification Toggles (True = ON, False = OFF) ---
NOTIFY_PINNED = True           # Creator's pinned messages, screenshots & GIFs
NOTIFY_NEWS = True             # News articles on PortWatch VI
NOTIFY_DMCA_AND_NUKES = True   # Take-Two DMCA notices & newly nuked builds
NOTIFY_MODS = True             # Newly listed mods in the Mods catalogue (mods.json)
NOTIFY_TEAM_BARS = True        # Team goal bars (e.g., Whiplash-style cards)
NOTIFY_CHANGELOG = True        # Verified "What changed" editorial notes
INCLUDE_UNVERIFIED_CLAIMS = False  # Hidden automated README claim flags

NOTIFY_LAB_UPDATES = False     # Per-build PortWatch Lab score changes (OFF = no spam)
NOTIFY_LAB_NEW_LEADER = False  # New #1 in PortWatch Lab race (OFF = no spam)
LAB_MIN_SCORE_DELTA = 1.0      # Only used if NOTIFY_LAB_UPDATES is True

CATEGORY_COLORS = {
    "Port": 0x7A5CFF,
    "Lab": 0x1ABC9C,
    "Mods": 0x9B59B6,
    "Takedown": 0xE74C3C,
    "Leak": 0xF39C12,
    "Safety": 0xE67E22,
    "Security": 0xE74C3C,
    "Legal": 0x3498DB,
}


def to_float(val, default: float = 0.0) -> float:
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def maybe_float(val) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        return round(float(val), 1)
    except (TypeError, ValueError):
        return None


def abs_url(path: str) -> str:
    path = (path or "").strip()
    if not path:
        return ""
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return f"{SITE_URL}{path.lstrip('/')}"


def fetch_json(url: str):
    sep = "&" if "?" in url else "?"
    bust_url = f"{url}{sep}_={int(time.time())}"
    req = urllib.request.Request(
        bust_url,
        headers={
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        print(f"[WARN] HTTP {e.code} fetching {url}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"[WARN] Failed fetching {url}: {e}", file=sys.stderr)
        return None


def truncate(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def make_bar(pct: float, width: int = 12) -> str:
    filled = max(0, min(width, round((pct / 100.0) * width)))
    return "█" * filled + "░" * (width - filled)


def part_ratio(part: dict) -> float:
    if "value" in part and part["value"] is not None:
        return max(0.0, min(1.0, to_float(part["value"], 0.0)))
    target = to_float(part.get("target"), 0.0)
    if target > 0:
        return max(0.0, min(1.0, to_float(part.get("current"), 0.0) / target))
    return 0.0


def format_part_value(part: dict) -> str:
    if "current" in part and "target" in part:
        unit = f" {part['unit']}" if part.get("unit") else ""
        return f"{part['current']}/{part['target']}{unit}"
    return f"{int(round(part_ratio(part) * 100))}%"


def compute_team_bar_score(team: dict) -> float:
    parts = [p for p in (team.get("parts") or []) if isinstance(p, dict)]
    total_w = sum(to_float(p.get("weight"), 1.0) for p in parts)
    if total_w <= 0:
        return 0.0
    weighted = sum(part_ratio(p) * to_float(p.get("weight"), 1.0) for p in parts)
    return round((weighted / total_w) * 100.0, 1)


def snapshot_team_bar(team: dict) -> dict:
    parts = {}
    for p in (team.get("parts") or []):
        if isinstance(p, dict) and p.get("label"):
            parts[p["label"]] = {
                "display": format_part_value(p),
                "ratio": round(part_ratio(p), 4),
            }
    return {
        "name": team.get("name") or team.get("id"),
        "avatar": (team.get("avatar") or "").strip(),
        "summary": (team.get("summary") or "").strip(),
        "access": (team.get("access") or "").strip(),
        "updated_at": (team.get("updatedAt") or "").strip(),
        "score": compute_team_bar_score(team),
        "parts": parts,
    }


def snapshot_lab_builds(community) -> dict:
    if not isinstance(community, dict):
        return {}
    raw_builds = community.get("builds")
    if not isinstance(raw_builds, dict):
        return {}

    result = {}
    for bid, b in raw_builds.items():
        if not isinstance(b, dict):
            continue
        lab = b.get("lab") if isinstance(b.get("lab"), dict) else {}
        gta = b.get("gta") if isinstance(b.get("gta"), dict) else {}
        modes = b.get("modes") if isinstance(b.get("modes"), dict) else {}
        rt_on = modes.get("on") if isinstance(modes.get("on"), dict) else {}
        rt_off = modes.get("off") if isinstance(modes.get("off"), dict) else {}

        repo = (b.get("repo") or "").strip()
        rt_pref = (b.get("rt") or "").strip()
        best_mode = f"RT {rt_pref}" if rt_pref in ("on", "off") else ""

        result[str(bid)] = {
            "name": (b.get("name") or str(bid)).strip(),
            "repo": repo,
            "status": (b.get("status") or "").strip(),
            "score": maybe_float(lab.get("score")),
            "stage": (lab.get("reached") or "").strip(),
            "fps": maybe_float(gta.get("fps")),
            "best_mode": best_mode,
            "rt_on_score": maybe_float(rt_on.get("score")),
            "rt_off_score": maybe_float(rt_off.get("score")),
            "testers": int(to_float(b.get("testers"), 0)),
            "reports": int(to_float(b.get("reports"), 0)),
            "url": f"https://github.com/{repo}" if repo else LAB_URL,
        }
    return result


def get_lab_leader(lab_builds: dict[str, dict]) -> tuple[str, float] | None:
    active = [
        (bid, b["score"])
        for bid, b in lab_builds.items()
        if b.get("status") not in ("retired", "held")
        and isinstance(b.get("score"), (int, float))
    ]
    return max(active, key=lambda kv: kv[1], default=None)


def snapshot_pinned(pinned) -> dict:
    if not isinstance(pinned, dict) or not pinned.get("show"):
        return {"show": False, "text": "", "gif": "", "updated": "", "name": "", "avatar": ""}
    return {
        "show": True,
        "text": (pinned.get("text") or "").strip(),
        "gif": (pinned.get("gif") or "").strip(),
        "updated": (pinned.get("updated") or "").strip(),
        "name": (pinned.get("name") or "4lwayz").strip(),
        "avatar": (pinned.get("avatar") or "").strip(),
    }


def nuked_key(entry: dict) -> str:
    return str(
        entry.get("repo")
        or entry.get("lab")
        or entry.get("effort")
        or entry.get("name")
        or ""
    ).strip().lower()


def change_hash(entry: dict) -> str:
    raw = f"{entry.get('date', '')}|{entry.get('kind', '')}|{entry.get('text', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_editorial_change(entry: dict) -> bool:
    text = (entry.get("text") or "").strip()
    if not text:
        return False
    if not INCLUDE_UNVERIFIED_CLAIMS and entry.get("kind") == "claim":
        return False
    if entry.get("kind") == "new" and text.startswith("Scout spotted "):
        return False
    return True


def build_state(tracker: dict, community, mods_data, pinned) -> dict:
    team_bars = {
        t["id"]: snapshot_team_bar(t)
        for t in (tracker.get("teamBars") or [])
        if isinstance(t, dict) and t.get("id")
    }
    news_ids = [
        n["id"] for n in (tracker.get("news") or [])
        if isinstance(n, dict) and n.get("id")
    ]
    dmca_paths = [
        d["path"] for d in (tracker.get("dmca") or [])
        if isinstance(d, dict) and d.get("path")
    ]
    nuked_keys = [
        nuked_key(nb) for nb in (tracker.get("nukedBuilds") or [])
        if isinstance(nb, dict) and nuked_key(nb)
    ]
    editorial_hashes = [
        change_hash(c) for c in (tracker.get("changes") or [])
        if isinstance(c, dict) and is_editorial_change(c)
    ]
    mod_ids = (
        [
            m["id"] for m in (mods_data.get("mods") or [])
            if isinstance(m, dict) and m.get("id")
        ]
        if isinstance(mods_data, dict)
        else []
    )
    return {
        "schema_version": 4,
        "updated": tracker.get("updated"),
        "community_updated": community.get("updated") if isinstance(community, dict) else None,
        "mods_updated": mods_data.get("updated") if isinstance(mods_data, dict) else None,
        "team_bars": team_bars,
        "lab_builds": snapshot_lab_builds(community),
        "news_ids": news_ids,
        "dmca_paths": dmca_paths,
        "nuked_keys": nuked_keys,
        "mod_ids": mod_ids,
        "editorial_hashes": editorial_hashes,
        "pinned": snapshot_pinned(pinned),
    }


def load_old_state() -> dict | None:
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    if data.get("schema_version") not in (2, 3, 4):
        return None

    data.setdefault("team_bars", {})
    data.setdefault("pinned", {"show": False, "text": "", "gif": "", "updated": "", "name": "", "avatar": ""})
    # None = silently baseline on first v4 run so we don't spam existing items
    data.setdefault("mod_ids", None)
    data.setdefault("nuked_keys", None)
    data.setdefault("lab_builds", None)
    return data


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def send_discord(embeds: list[dict]) -> None:
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    bot_token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    channel_id = os.environ.get("DISCORD_CHANNEL_ID", "").strip()

    if not webhook_url and not (bot_token and channel_id):
        print(
            "[ERROR] Set DISCORD_WEBHOOK_URL or both DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID.",
            file=sys.stderr,
        )
        sys.exit(1)

    for i in range(0, len(embeds), 10):
        batch = embeds[i : i + 10]
        if webhook_url:
            url = webhook_url
            payload = {"username": "PortWatch VI", "embeds": batch}
            headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        else:
            url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
            payload = {"embeds": batch}
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bot {bot_token}",
                "User-Agent": USER_AGENT,
            }

        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                print(f"[OK] Sent {len(batch)} embed(s) to Discord (HTTP {resp.status})")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            print(f"[ERROR] Discord API HTTP {e.code}: {body}", file=sys.stderr)
            sys.exit(1)

        if i + 10 < len(embeds):
            time.sleep(1.5)


def main() -> None:
    tracker = fetch_json(TRACKER_URL)
    if not isinstance(tracker, dict):
        print("[WARN] Could not fetch tracker.json; skipping run.", file=sys.stderr)
        sys.exit(0)

    community = fetch_json(COMMUNITY_URL) if (NOTIFY_LAB_UPDATES or NOTIFY_LAB_NEW_LEADER) else None
    mods_data = fetch_json(MODS_URL) if NOTIFY_MODS else None
    pinned = fetch_json(PINNED_URL) if NOTIFY_PINNED else None

    old_state = load_old_state()
    new_state = build_state(tracker, community, mods_data, pinned)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Keep previous mod_ids / lab_builds if an optional endpoint temporarily failed
    if old_state:
        if mods_data is None and old_state.get("mod_ids") is not None:
            new_state["mod_ids"] = old_state["mod_ids"]
        if community is None and isinstance(old_state.get("lab_builds"), dict):
            new_state["lab_builds"] = old_state["lab_builds"]

    if old_state is None:
        save_state(new_state)
        send_discord([{
            "title": "✅ PortWatch VI Tracker Connected",
            "url": SITE_URL,
            "description": (
                "Watching PortWatch VI for:\n"
                "• 📌 Pinned announcements\n"
                "• 📰 News articles\n"
                "• ⚖️ DMCA notices & nuked builds\n"
                "• 🧩 Newly listed mods\n"
                "• 🎯 Team bars & verified changelog notes"
            ),
            "color": 0x7A5CFF,
            "timestamp": now_iso,
        }])
        return

    embeds = []

    # 1. Pinned announcement (text, image/GIF, or both)
    if NOTIFY_PINNED and pinned is not None:
        old_pin = old_state.get("pinned") or {}
        new_pin = new_state["pinned"]
        pin_sig_old = (old_pin.get("text", ""), old_pin.get("gif", ""), old_pin.get("updated", ""))
        pin_sig_new = (new_pin.get("text", ""), new_pin.get("gif", ""), new_pin.get("updated", ""))
        if new_pin["show"] and (new_pin["text"] or new_pin["gif"]) and pin_sig_new != pin_sig_old:
            pin_embed = {
                "title": f"📌 New Pinned Message from {new_pin['name']}",
                "url": SITE_URL,
                "color": 0xFF8A3D,
                "timestamp": new_pin["updated"] or now_iso,
            }
            if new_pin["text"]:
                pin_embed["description"] = truncate(new_pin["text"], 1500)
            if new_pin["avatar"]:
                pin_embed["author"] = {
                    "name": f"{new_pin['name']} (Creator)",
                    "icon_url": abs_url(new_pin["avatar"]),
                }
            if new_pin["gif"]:
                pin_embed["image"] = {"url": abs_url(new_pin["gif"])}
            embeds.append(pin_embed)

    # 2. News articles
    if NOTIFY_NEWS:
        seen_news = set(old_state.get("news_ids") or [])
        fresh_news = [
            n for n in (tracker.get("news") or [])
            if isinstance(n, dict) and n.get("id") and n["id"] not in seen_news
        ]
        for item in reversed(fresh_news[:5]):
            cat = item.get("category") or "News"
            article_url = f"{SITE_URL}news/{item['id']}.html"
            embed = {
                "title": f"📰 [{cat}] {truncate(item.get('title', 'New Article'), 220)}",
                "url": article_url,
                "description": truncate(item.get("dek") or "", 500),
                "color": CATEGORY_COLORS.get(cat, 0xFF2E7E),
                "footer": {"text": f"PortWatch VI News • {item.get('date', '')}"},
                "timestamp": now_iso,
            }
            img = item.get("image")
            if isinstance(img, dict) and isinstance(img.get("url"), str) and img["url"].startswith("https://"):
                embed["image"] = {"url": img["url"]}
            embeds.append(embed)

    # 3. DMCA notices & newly nuked builds
    if NOTIFY_DMCA_AND_NUKES:
        seen_dmca = set(old_state.get("dmca_paths") or [])
        for d in (tracker.get("dmca") or []):
            if isinstance(d, dict) and d.get("path") and d["path"] not in seen_dmca:
                affected = ", ".join(d.get("tracked") or []) or "See notice"
                embeds.append({
                    "title": "⚖️ New DMCA Notice Logged",
                    "url": d.get("url") or SITE_URL,
                    "description": (
                        f"**Date:** {d.get('date', 'Unknown')}\n"
                        f"**Affected tracked projects:** {affected}\n"
                        f"**GTA VI related:** {'Yes' if d.get('gta6') else 'No'}"
                    ),
                    "color": 0xE74C3C,
                    "timestamp": now_iso,
                })

        old_nuked = old_state.get("nuked_keys")
        if isinstance(old_nuked, list):
            seen_nuked = set(old_nuked)
            for nb in (tracker.get("nukedBuilds") or []):
                if not isinstance(nb, dict):
                    continue
                k = nuked_key(nb)
                if k and k not in seen_nuked:
                    cause = (nb.get("cause") or "removed").upper()
                    repo_line = f"\n**Repo:** `{nb['repo']}`" if nb.get("repo") else ""
                    last = nb.get("last") if isinstance(nb.get("last"), dict) else {}
                    score_line = f"\n**Last Lab Score:** `{last['score']}%`" if last.get("score") is not None else ""
                    embeds.append({
                        "title": f"💀 Build Nuked ({cause}): {nb.get('name', 'Unknown')}",
                        "url": nb.get("url") or SITE_URL,
                        "description": f"**Date:** {nb.get('at', 'Unknown')}{repo_line}{score_line}",
                        "color": 0xE74C3C,
                        "timestamp": now_iso,
                    })

    # 4. Newly listed mods in the Mods catalogue (mods.json)
    if NOTIFY_MODS and isinstance(mods_data, dict):
        old_mods = old_state.get("mod_ids")
        if isinstance(old_mods, list):
            seen_mods = set(old_mods)
            fresh_mods = [
                m for m in (mods_data.get("mods") or [])
                if isinstance(m, dict) and m.get("id") and m["id"] not in seen_mods
            ]
            for m in reversed(fresh_mods[:5]):
                gh = m.get("gh") if isinstance(m.get("gh"), dict) else {}
                cat = (m.get("category") or "mod").capitalize()
                repo = m.get("repo") or gh.get("fullName") or ""
                desc = gh.get("description") or gh.get("lead") or "Newly listed in the PortWatch VI Mods catalogue."
                meta_parts = [p for p in (repo, gh.get("language"), gh.get("licence")) if p]
                embed = {
                    "title": f"🧩 New Mod Listed [{cat}]: {truncate(m.get('name', m['id']), 200)}",
                    "url": f"https://github.com/{repo}" if repo else MODS_PAGE_URL,
                    "description": truncate(desc, 450),
                    "color": 0x9B59B6,
                    "footer": {"text": " • ".join(meta_parts) or "PortWatch VI Mods"},
                    "timestamp": m.get("listedAt") or now_iso,
                }
                img_url = gh.get("image")
                if isinstance(img_url, str) and img_url.startswith("https://"):
                    embed["image"] = {"url": img_url}
                embeds.append(embed)

    # 5. Team bars (if any are added to tracker.json -> teamBars)
    if NOTIFY_TEAM_BARS:
        old_teams = old_state.get("team_bars") or {}
        new_teams = new_state["team_bars"]
        for tid, cur in new_teams.items():
            if tid not in old_teams:
                parts_lines = [
                    f"• **{label}:** `{p['display']}`"
                    for label, p in (cur.get("parts") or {}).items()
                ]
                desc = (
                    f"`{make_bar(cur['score'])}` **{cur['score']}%**\n\n"
                    f"{truncate(cur['summary'], 350)}\n\n"
                    + "\n".join(parts_lines)
                )
                embed = {
                    "title": f"🎯 Team Bar Added: {cur['name']} ({cur['score']}%)",
                    "url": f"{SITE_URL}#team-bars",
                    "description": truncate(desc, 1500),
                    "color": 0x9B59B6,
                    "footer": {"text": f"Team goals tracker • Updated {cur['updated_at'] or 'recently'}"},
                    "timestamp": now_iso,
                }
                if cur.get("avatar"):
                    embed["thumbnail"] = {"url": abs_url(cur["avatar"])}
                embeds.append(embed)
                continue

            prev = old_teams[tid]
            prev_parts = prev.get("parts") or {}
            cur_parts = cur.get("parts") or {}
            part_changes = []
            for label, p in cur_parts.items():
                if label not in prev_parts:
                    part_changes.append(f"• **Added {label}:** `{p['display']}`")
                elif prev_parts[label].get("display") != p.get("display"):
                    part_changes.append(f"• **{label}:** `{prev_parts[label]['display']}` → **`{p['display']}`**")

            score_changed = abs(cur["score"] - to_float(prev.get("score"), 0.0)) >= 0.1
            summary_changed = cur.get("summary") != prev.get("summary")
            access_changed = cur.get("access") != prev.get("access")

            if score_changed or part_changes or summary_changed or access_changed:
                diff = round(cur["score"] - to_float(prev.get("score"), 0.0), 1)
                arrow = f"+{diff}%" if diff > 0 else f"{diff}%"
                score_line = (
                    f"`{make_bar(cur['score'])}` **{prev.get('score')}% → {cur['score']}%** (`{arrow}`)"
                    if score_changed
                    else f"`{make_bar(cur['score'])}` **{cur['score']}%**"
                )
                extra = []
                if access_changed and cur.get("access"):
                    extra.append(f"• **Access:** {truncate(cur['access'], 200)}")
                if summary_changed and cur.get("summary"):
                    extra.append(f"• **Summary:** {truncate(cur['summary'], 250)}")
                body = score_line + ("\n\n" + "\n".join(part_changes + extra) if (part_changes or extra) else "")
                embed = {
                    "title": f"🎯 Team Progress Updated: {cur['name']}",
                    "url": f"{SITE_URL}#team-bars",
                    "description": truncate(body, 1500),
                    "color": 0x2ECC71 if diff > 0 else (0xE67E22 if diff < 0 else 0x9B59B6),
                    "footer": {"text": f"Team goals tracker • Updated {cur['updated_at'] or 'recently'}"},
                    "timestamp": now_iso,
                }
                if cur.get("avatar"):
                    embed["thumbnail"] = {"url": abs_url(cur["avatar"])}
                embeds.append(embed)

    # 6. Optional PortWatch Lab updates (OFF by default — skips retired/held builds if enabled)
    if (NOTIFY_LAB_UPDATES or NOTIFY_LAB_NEW_LEADER) and isinstance(community, dict):
        old_lab = old_state.get("lab_builds")
        new_lab = new_state["lab_builds"]
        if isinstance(old_lab, dict):
            if NOTIFY_LAB_UPDATES:
                for bid, cur in new_lab.items():
                    if cur["status"] in ("retired", "held"):
                        continue
                    footer_text = f"PortWatch Lab • {cur['testers']} tester(s), {cur['reports']} report(s)"
                    if bid not in old_lab:
                        score_text = f"`{make_bar(cur['score'])}` **{cur['score']}%**" if cur["score"] is not None else "Awaiting reports"
                        embeds.append({
                            "title": f"🧪 New Active Lab Build: {cur['name']}",
                            "url": cur["url"],
                            "description": score_text,
                            "color": 0x1ABC9C,
                            "footer": {"text": footer_text},
                            "timestamp": now_iso,
                        })
                        continue
                    prev = old_lab[bid]
                    os_, ns_ = prev.get("score"), cur["score"]
                    if ns_ is not None and (os_ is None or abs(ns_ - os_) >= LAB_MIN_SCORE_DELTA):
                        diff = round(ns_ - (os_ or 0.0), 1)
                        arrow = f"+{diff}%" if diff > 0 else f"{diff}%"
                        header = (
                            f"`{make_bar(ns_)}` **{os_}% → {ns_}%** (`{arrow}`)"
                            if os_ is not None else f"`{make_bar(ns_)}` **{ns_}%**"
                        )
                        if cur["best_mode"]:
                            header += f" · *{cur['best_mode']}*"
                        embeds.append({
                            "title": f"🧪 PortWatch Lab Update: {cur['name']}",
                            "url": cur["url"],
                            "description": header,
                            "color": 0x2ECC71 if diff > 0 else 0xE67E22,
                            "footer": {"text": footer_text},
                            "timestamp": now_iso,
                        })

            if NOTIFY_LAB_NEW_LEADER:
                old_leader = get_lab_leader(old_lab)
                new_leader = get_lab_leader(new_lab)
                if new_leader and (not old_leader or new_leader[0] != old_leader[0]):
                    name = new_lab[new_leader[0]]["name"]
                    embeds.insert(0, {
                        "title": "🏆 New #1 in PortWatch Lab Race!",
                        "url": f"{SITE_URL}#race",
                        "description": f"🧪 **{name} ({new_leader[1]}%)** now leads the main progress bar!",
                        "color": 0xF1C40F,
                        "timestamp": now_iso,
                    })

    # 7. Editorial changelog notes (non-scout entries)
    if NOTIFY_CHANGELOG:
        seen_hashes = set(old_state.get("editorial_hashes") or [])
        fresh_editorial = [
            c for c in (tracker.get("changes") or [])
            if isinstance(c, dict) and is_editorial_change(c) and change_hash(c) not in seen_hashes
        ]
        if fresh_editorial:
            icons = {"up": "📈", "down": "📉", "flag": "🚩", "removed": "🗑️", "claim": "💬", "new": "✨"}
            lines = [
                f"{icons.get(c.get('kind'), '•')} {truncate(c.get('text', ''), 220)}"
                for c in fresh_editorial[-10:]
            ]
            embeds.append({
                "title": "📋 What Changed on PortWatch VI",
                "url": f"{SITE_URL}#changes",
                "description": truncate("\n".join(lines), 3500),
                "color": 0x7A5CFF,
                "timestamp": now_iso,
            })

    needs_migration = (
        old_state.get("schema_version") != 4
        or old_state.get("mod_ids") is None
        or old_state.get("nuked_keys") is None
    )

    if embeds:
        send_discord(embeds)
        save_state(new_state)
    else:
        if needs_migration:
            save_state(new_state)
        print(
            f"[OK] Checked PortWatch VI (tracker {tracker.get('updated')}) | "
            f"Mods: {len(new_state['mod_ids'])} | Lab alerts: OFF | No new updates."
        )


if __name__ == "__main__":
    main()
