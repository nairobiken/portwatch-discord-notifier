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
PINNED_URL = "https://portwatch-vi.xyz/data/pinned.json"
SITE_URL = "https://portwatch-vi.xyz/"
LAB_URL = "https://portwatch-vi.xyz/lab/"
STATE_FILE = "state.json"

USER_AGENT = "PortWatchDiscordNotifier/3.0 (+https://portwatch-vi.xyz/)"

# Set to True if you also want unverified automated README "claim" alerts (hidden on the website)
INCLUDE_UNVERIFIED_CLAIMS = False

# Minimum community score change (%) in PortWatch Lab required to trigger a Discord alert
LAB_MIN_SCORE_DELTA = 0.5

STAGE_LABELS = [
    ("playable", "Playable"),
    ("world", "In the world"),
    ("menu", "Main menu"),
    ("boots", "First frame"),
    ("loads", "Exe runs"),
]

CATEGORY_COLORS = {
    "Port": 0x7A5CFF,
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


def compute_score(effort: dict) -> float:
    gta = effort.get("gta") or {}
    ladder = 0.0
    for key in ("loads", "boots", "menu", "world", "playable"):
        val = to_float(gta.get(key), 0.0)
        ladder += 10.0 * val
        if val < 1.0:
            break

    if ladder == 0.0:
        gw = effort.get("groundwork") or {}
        vals = [
            to_float(gw.get("loader"), 0.0),
            to_float(gw.get("shaders"), 0.0),
            to_float(gw.get("graphics"), 0.0),
            to_float(gw.get("proven"), 0.0),
        ]
        return round((sum(vals) / 4.0) * 100.0 / 10.0, 1)

    if to_float(gta.get("playable"), 0.0) >= 1.0:
        story = to_float(gta.get("story"), 0.0)
        render = to_float(gta.get("render"), 0.0)
        fps = min(to_float(gta.get("fps"), 0.0) / 30.0, 1.0)
        stab_raw = gta.get("stability")
        stability = float(stab_raw) if isinstance(stab_raw, (int, float)) else 0.0
        bonus = 0.5 * (35.0 * story + 25.0 * render + 20.0 * fps + 20.0 * stability)
        return round(50.0 + bonus, 1)

    return round(ladder, 1)


def get_stage_name(effort: dict) -> str:
    gta = effort.get("gta") or {}
    for key, label in STAGE_LABELS:
        val = to_float(gta.get(key), 0.0)
        if val >= 1.0:
            return label
        if val > 0:
            return f"{label} (partial)"
    return "Groundwork"


def make_bar(pct: float, width: int = 12) -> str:
    filled = max(0, min(width, round((pct / 100.0) * width)))
    return "█" * filled + "░" * (width - filled)


def effort_url(effort: dict) -> str:
    repo = effort.get("repo")
    if repo:
        return f"https://github.com/{repo}"
    proof = effort.get("proof") or {}
    if isinstance(proof, dict) and proof.get("url"):
        return proof["url"]
    link = effort.get("link")
    if link:
        return abs_url(link)
    return SITE_URL


def snapshot_effort(effort: dict) -> dict:
    nuked = effort.get("nuked")
    return {
        "name": effort.get("name") or effort.get("id"),
        "tier": effort.get("tier"),
        "repo": effort.get("repo"),
        "gpu": effort.get("gpu") or [],
        "verification": effort.get("verification"),
        "nuked": bool(nuked),
        "keep_score": bool(nuked.get("keepScore")) if isinstance(nuked, dict) else False,
        "nuked_note": (nuked.get("note", "") if isinstance(nuked, dict) else ""),
        "gta": effort.get("gta") or {},
        "groundwork": effort.get("groundwork") or {},
        "score": compute_score(effort),
        "stage": get_stage_name(effort),
        "summary": effort.get("summary") or "",
        "url": effort_url(effort),
    }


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
                "note": (p.get("note") or "").strip(),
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


def extract_mode_metrics(obj) -> dict:
    if not isinstance(obj, dict):
        return {}
    out = {}
    for k in ("score", "progress", "overall"):
        val = maybe_float(obj.get(k))
        if val is not None:
            out["score"] = val
            break
    for k in ("fps", "fpsAvg", "fps_avg", "avgFps"):
        val = maybe_float(obj.get(k))
        if val is not None:
            out["fps"] = val
            break
    for k in ("stage", "reached", "furthest", "milestone"):
        if obj.get(k):
            out["stage"] = str(obj[k]).strip()
            break
    return out


def snapshot_lab_builds(community) -> dict:
    if not isinstance(community, dict):
        return {}
    raw_builds = community.get("builds")
    items = []
    if isinstance(raw_builds, dict):
        items = [(bid, b) for bid, b in raw_builds.items() if isinstance(b, dict)]
    elif isinstance(raw_builds, list):
        items = [
            (b.get("id") or b.get("effortId") or b.get("repo") or b.get("name"), b)
            for b in raw_builds
            if isinstance(b, dict)
        ]

    result = {}
    for bid, b in items:
        if not bid:
            continue
        modes_dict = b.get("modes") if isinstance(b.get("modes"), dict) else {}
        rt_dict = b.get("rt") if isinstance(b.get("rt"), dict) else {}
        rt_on = extract_mode_metrics(
            b.get("rtOn") or b.get("rt_on") or modes_dict.get("on") or rt_dict.get("on")
        )
        rt_off = extract_mode_metrics(
            b.get("rtOff") or b.get("rt_off") or modes_dict.get("off") or rt_dict.get("off")
        )

        top_score = None
        for k in ("score", "bestScore", "communityScore", "labScore"):
            val = maybe_float(b.get(k))
            if val is not None:
                top_score = val
                break

        mode_scores = [m["score"] for m in (rt_on, rt_off) if "score" in m]
        if top_score is None and mode_scores:
            top_score = max(mode_scores)

        best_mode = b.get("bestMode") or b.get("bestRt") or b.get("mode") or ""
        if not best_mode and ("score" in rt_on or "score" in rt_off):
            if "score" in rt_on and "score" in rt_off:
                best_mode = "RT on" if rt_on["score"] >= rt_off["score"] else "RT off"
            elif "score" in rt_on:
                best_mode = "RT on"
            else:
                best_mode = "RT off"

        top_fps = None
        for k in ("fps", "fpsAvg", "fps_avg", "avgFps"):
            val = maybe_float(b.get(k))
            if val is not None:
                top_fps = val
                break

        top_stage = ""
        for k in ("stage", "reached", "furthest", "milestone"):
            if b.get(k):
                top_stage = str(b[k]).strip()
                break

        repo = (b.get("repo") or "").strip()
        result[str(bid)] = {
            "name": (b.get("name") or str(bid)).strip(),
            "repo": repo,
            "status": (b.get("status") or "").strip(),
            "score": top_score,
            "best_mode": str(best_mode).strip(),
            "fps": top_fps,
            "stage": top_stage,
            "rt_on": rt_on,
            "rt_off": rt_off,
            "testers": int(to_float(b.get("testers"), 0)),
            "reports": int(to_float(b.get("reports"), 0)),
            "url": f"https://github.com/{repo}" if repo else LAB_URL,
        }
    return result


def get_lab_leader(lab_builds: dict[str, dict]) -> tuple[str, float] | None:
    scored = [
        (bid, b["score"])
        for bid, b in lab_builds.items()
        if isinstance(b.get("score"), (int, float))
    ]
    return max(scored, key=lambda kv: kv[1], default=None)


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


def get_leaders(efforts_map: dict[str, dict]) -> tuple[tuple[str, float] | None, tuple[str, float] | None]:
    overall_eligible = [
        (eid, e) for eid, e in efforts_map.items()
        if e.get("tier") == "tracked" and (not e.get("nuked") or e.get("keep_score"))
    ]
    overall = max(overall_eligible, key=lambda kv: kv[1]["score"], default=None)

    public_eligible = [
        (eid, e) for eid, e in efforts_map.items()
        if e.get("tier") == "tracked" and not e.get("nuked") and e.get("repo")
    ]
    public_leader = max(public_eligible, key=lambda kv: kv[1]["score"], default=None)

    return (
        (overall[0], overall[1]["score"]) if overall else None,
        (public_leader[0], public_leader[1]["score"]) if public_leader else None,
    )


def build_state(tracker: dict, community, pinned) -> dict:
    efforts = {
        e["id"]: snapshot_effort(e)
        for e in (tracker.get("efforts") or [])
        if isinstance(e, dict) and e.get("id")
    }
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
    editorial_hashes = [
        change_hash(c) for c in (tracker.get("changes") or [])
        if isinstance(c, dict) and is_editorial_change(c)
    ]
    return {
        "schema_version": 3,
        "updated": tracker.get("updated"),
        "community_updated": community.get("updated") if isinstance(community, dict) else None,
        "efforts": efforts,
        "team_bars": team_bars,
        "lab_builds": snapshot_lab_builds(community),
        "news_ids": news_ids,
        "dmca_paths": dmca_paths,
        "editorial_hashes": editorial_hashes,
        "pinned": snapshot_pinned(pinned),
    }


def load_old_state() -> dict | None:
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    if data.get("schema_version") not in (2, 3):
        old_tracker = data.get("tracker")
        if isinstance(old_tracker, dict):
            migrated = build_state(old_tracker, None, data.get("pinned"))
            migrated["lab_builds"] = None
            return migrated
        return None

    if "pinned" not in data:
        data["pinned"] = {
            "show": bool(data.get("pinned_text")),
            "text": data.get("pinned_text") or "",
            "gif": "",
            "updated": "",
            "name": "4lwayz",
            "avatar": "",
        }
    if "team_bars" not in data:
        data["team_bars"] = {}
    if "lab_builds" not in data:
        # Mark as unbaselined so upgrading to v3 silently snapshots current "testing" builds
        data["lab_builds"] = None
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


def format_gta_deltas(old_gta: dict, new_gta: dict) -> list[str]:
    lines = []
    if old_gta.get("fps") != new_gta.get("fps"):
        lines.append(f"• **FPS:** `{old_gta.get('fps', 0)}` → **`{new_gta.get('fps', 0)} fps`**")
    if old_gta.get("story") != new_gta.get("story"):
        o = int(round(to_float(old_gta.get("story"), 0.0) * 100))
        n = int(round(to_float(new_gta.get("story"), 0.0) * 100))
        lines.append(f"• **Story:** `{o}%` → **`{n}%`**")
    if old_gta.get("render") != new_gta.get("render"):
        lines.append(f"• **Rendering:** `{old_gta.get('render', 0)}` → **`{new_gta.get('render', 0)}`**")
    if old_gta.get("stability") != new_gta.get("stability"):
        lines.append(f"• **Stability:** `{old_gta.get('stability', 'unknown')}` → **`{new_gta.get('stability', 'unknown')}`**")
    return lines


def diff_mode(label: str, old_m: dict, new_m: dict) -> list[str]:
    lines = []
    os_ = old_m.get("score")
    ns_ = new_m.get("score")
    if ns_ is not None and (os_ is None or abs(ns_ - os_) >= LAB_MIN_SCORE_DELTA):
        if os_ is None:
            lines.append(f"• **{label}:** **`{ns_}%`**")
        else:
            delta = round(ns_ - os_, 1)
            sign = f"+{delta}%" if delta > 0 else f"{delta}%"
            lines.append(f"• **{label}:** `{os_}%` → **`{ns_}%`** (`{sign}`)")

    of_ = old_m.get("fps")
    nf_ = new_m.get("fps")
    if nf_ is not None and (of_ is None or abs(nf_ - of_) >= 1.0):
        if of_ is None:
            lines.append(f"• **{label} FPS:** **`{nf_} fps`**")
        else:
            lines.append(f"• **{label} FPS:** `{of_}` → **`{nf_} fps`**")

    if new_m.get("stage") and new_m.get("stage") != old_m.get("stage"):
        if old_m.get("stage"):
            lines.append(f"• **{label} Stage:** `{old_m['stage']}` → **`{new_m['stage']}`**")
        else:
            lines.append(f"• **{label} Stage:** **`{new_m['stage']}`**")
    return lines


def main() -> None:
    tracker = fetch_json(TRACKER_URL)
    if not isinstance(tracker, dict):
        print("[WARN] Could not fetch tracker.json; skipping run.", file=sys.stderr)
        sys.exit(0)

    community = fetch_json(COMMUNITY_URL)
    pinned = fetch_json(PINNED_URL)
    old_state = load_old_state()
    new_state = build_state(tracker, community, pinned)
    now_iso = datetime.now(timezone.utc).isoformat()

    overall_leader, public_leader = get_leaders(new_state["efforts"])
    lab_leader = get_lab_leader(new_state["lab_builds"])

    overall_str = (
        f"{new_state['efforts'][overall_leader[0]]['name']} ({overall_leader[1]}%)"
        if overall_leader else "N/A"
    )
    public_str = (
        f"{new_state['efforts'][public_leader[0]]['name']} ({public_leader[1]}%)"
        if public_leader else "N/A"
    )
    lab_str = (
        f"{new_state['lab_builds'][lab_leader[0]]['name']} ({lab_leader[1]}%)"
        if lab_leader else f"Testing ({len(new_state['lab_builds'])} builds)"
    )

    if old_state is None:
        save_state(new_state)
        send_discord([{
            "title": "✅ PortWatch VI Tracker Connected",
            "url": SITE_URL,
            "description": (
                f"**PortWatch Lab #1:** {lab_str}\n"
                f"**Tracker Overall #1:** {overall_str}\n\n"
                "Watching PortWatch Lab (`community.json`), team bars, news, pinned messages, and takedowns."
            ),
            "color": 0x7A5CFF,
            "timestamp": now_iso,
        }])
        return

    embeds = []

    # 1. Pinned announcement (supports text, GIF, or both)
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

    # 2. PortWatch Lab (community.json) — main progress bar & community-tested race
    old_lab = old_state.get("lab_builds")
    new_lab = new_state["lab_builds"]
    needs_lab_baseline = old_lab is None

    if isinstance(old_lab, dict) and community is not None:
        for bid, cur in new_lab.items():
            footer_text = f"PortWatch Lab • {cur['testers']} tester(s), {cur['reports']} report(s)"
            if bid not in old_lab:
                score_line = (
                    f"`{make_bar(cur['score'])}` **{cur['score']}%**"
                    + (f" ({cur['best_mode']})" if cur["best_mode"] else "")
                    if cur["score"] is not None
                    else f"Status: **{cur['status'] or 'testing'}** (awaiting community reports)"
                )
                repo_line = f"\nRepo: [`{cur['repo']}`](https://github.com/{cur['repo']})" if cur["repo"] else ""
                embeds.append({
                    "title": f"🧪 New Build Added to PortWatch Lab: {cur['name']}",
                    "url": cur["url"],
                    "description": f"{score_line}{repo_line}",
                    "color": 0x1ABC9C,
                    "footer": {"text": footer_text},
                    "timestamp": now_iso,
                })
                continue

            prev = old_lab[bid]
            notes = []

            if cur["status"] != prev.get("status") and cur["status"]:
                notes.append(f"• **Status:** `{prev.get('status') or 'unknown'}` → **`{cur['status']}`**")

            old_score = prev.get("score")
            new_score = cur["score"]
            score_triggered = new_score is not None and (
                old_score is None or abs(new_score - old_score) >= LAB_MIN_SCORE_DELTA
            )

            if cur["stage"] and cur["stage"] != prev.get("stage"):
                if prev.get("stage"):
                    notes.append(f"• **Stage:** `{prev['stage']}` → **`{cur['stage']}`**")
                else:
                    notes.append(f"• **Stage:** **`{cur['stage']}`**")

            if cur["fps"] is not None and (
                prev.get("fps") is None or abs(cur["fps"] - prev["fps"]) >= 1.0
            ):
                if prev.get("fps") is None:
                    notes.append(f"• **Average FPS:** **`{cur['fps']} fps`**")
                else:
                    notes.append(f"• **Average FPS:** `{prev['fps']}` → **`{cur['fps']} fps`**")

            notes.extend(diff_mode("RT on", prev.get("rt_on") or {}, cur.get("rt_on") or {}))
            notes.extend(diff_mode("RT off", prev.get("rt_off") or {}, cur.get("rt_off") or {}))

            if score_triggered or notes:
                if new_score is not None:
                    if old_score is None:
                        header = f"`{make_bar(new_score)}` **First Community Score: {new_score}%**"
                        color = 0x1ABC9C
                    elif score_triggered:
                        diff = round(new_score - old_score, 1)
                        arrow = f"+{diff}%" if diff > 0 else f"{diff}%"
                        header = f"`{make_bar(new_score)}` **{old_score}% → {new_score}%** (`{arrow}`)"
                        color = 0x2ECC71 if diff > 0 else 0xE67E22
                    else:
                        header = f"`{make_bar(new_score)}` **{new_score}%**"
                        color = 0x1ABC9C
                    if cur["best_mode"]:
                        header += f" · *{cur['best_mode']}*"
                else:
                    header = f"Status: **{cur['status'] or 'testing'}**"
                    color = 0x1ABC9C

                body = header + ("\n\n" + "\n".join(notes) if notes else "")
                embeds.append({
                    "title": f"🧪 PortWatch Lab Update: {cur['name']}",
                    "url": cur["url"],
                    "description": truncate(body, 1500),
                    "color": color,
                    "footer": {"text": footer_text},
                    "timestamp": now_iso,
                })

        # New #1 in PortWatch Lab
        old_lab_leader = get_lab_leader(old_lab)
        if lab_leader and (not old_lab_leader or lab_leader[0] != old_lab_leader[0]):
            embeds.insert(0, {
                "title": "🏆 New #1 in PortWatch Lab Race!",
                "url": f"{SITE_URL}#race",
                "description": f"🧪 **{lab_str}** now leads the community-tested progress bar!",
                "color": 0xF1C40F,
                "timestamp": now_iso,
            })

    # 3. News articles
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

    # 4. New DMCA notices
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

    # 5. Team bars (e.g., Whiplash)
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

    # 6. Effort updates (private builds, watchlist, takedowns, tracker.json updates)
    old_efforts = old_state.get("efforts") or {}
    new_efforts = new_state["efforts"]

    for eid, cur in new_efforts.items():
        gpu_tag = f" • {'/'.join(cur['gpu'])}" if cur["gpu"] else ""
        visibility = "Public" if cur["repo"] else "Private"

        if eid not in old_efforts:
            embeds.append({
                "title": f"🆕 New {visibility} Build Added: {cur['name']} ({cur['score']}%)",
                "url": cur["url"],
                "description": (
                    f"`{make_bar(cur['score'])}` **{cur['score']}%** — *{cur['stage']}*{gpu_tag}\n\n"
                    f"{truncate(cur['summary'], 400)}"
                ),
                "color": 0x2ECC71 if cur["tier"] == "tracked" else 0x3498DB,
                "footer": {"text": f"Tier: {cur['tier']} • {cur['repo'] or 'Private code'}"},
                "timestamp": now_iso,
            })
            continue

        prev = old_efforts[eid]
        notes = []

        if cur["nuked"] and not prev.get("nuked"):
            embeds.append({
                "title": f"💀 Project Nuked: {cur['name']}",
                "url": SITE_URL,
                "description": truncate(cur["nuked_note"] or "Marked as nuked on PortWatch VI.", 500),
                "color": 0xE74C3C,
                "timestamp": now_iso,
            })
            continue

        if prev.get("tier") != cur["tier"]:
            notes.append(f"• **Tier:** `{prev.get('tier')}` → **`{cur['tier']}`**")

        if bool(prev.get("repo")) != bool(cur["repo"]):
            if cur["repo"]:
                notes.append(f"• 🔓 **Code went PUBLIC:** [`{cur['repo']}`](https://github.com/{cur['repo']})")
            else:
                notes.append("• 🔒 **Code went PRIVATE / offline**")

        score_changed = abs(cur["score"] - to_float(prev.get("score"), 0.0)) >= 0.1
        stage_changed = cur["stage"] != prev.get("stage")
        gta_deltas = format_gta_deltas(prev.get("gta") or {}, cur.get("gta") or {})

        if stage_changed:
            notes.append(f"• **Milestone:** `{prev.get('stage')}` → **`{cur['stage']}`**")
        notes.extend(gta_deltas)

        if score_changed or notes:
            diff = round(cur["score"] - to_float(prev.get("score"), 0.0), 1)
            arrow = f"+{diff}%" if diff > 0 else f"{diff}%"
            score_line = (
                f"`{make_bar(cur['score'])}` **{prev.get('score')}% → {cur['score']}%** (`{arrow}`)"
                if score_changed
                else f"`{make_bar(cur['score'])}` **{cur['score']}%**"
            )
            color = 0x2ECC71 if diff > 0 else (0xE67E22 if diff < 0 else 0x7A5CFF)
            body = f"{score_line} — *{cur['stage']}*{gpu_tag}\n"
            if notes:
                body += "\n" + "\n".join(notes)
            embeds.append({
                "title": f"🚀 {cur['name']} Updated ({visibility})",
                "url": cur["url"],
                "description": truncate(body, 1500),
                "color": color,
                "footer": {"text": f"Tier: {cur['tier']} • {cur['repo'] or 'Private build'}"},
                "timestamp": now_iso,
            })

    # 7. Editorial changelog notes (non-scout entries)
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

    if embeds:
        send_discord(embeds)
        save_state(new_state)
    else:
        if needs_lab_baseline or old_state.get("schema_version") != 3:
            save_state(new_state)
        print(
            f"[OK] Checked PortWatch VI | Lab: {lab_str} | "
            f"Tracker #1: {overall_str} (Public: {public_str}) | No new updates."
        )


if __name__ == "__main__":
    main()
