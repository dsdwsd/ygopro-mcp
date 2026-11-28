from __future__ import annotations

import gzip
import html as html_mod
import json
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Optional

from .replay import sanitize_filename

if TYPE_CHECKING:
    from .card_db import CardDatabase

TOP_ARCHETYPES_PAGE_URL = "https://ygoprodeck.com/tournaments/top-archetypes/"
TOP_ARCHETYPES_API_URL = "https://ygoprodeck.com/api/tournament/getTopArchetypes.php"
ARCHETYPE_DECKS_API_URL = "https://ygoprodeck.com/api/tournament/getDecks.php"
DECK_BASE_URL = "https://ygoprodeck.com/deck/"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_FORMAT_ALIASES: dict[str, str] = {
    "tcg": "TCG",
    "ocg": "OCG",
    "ocg-ae": "OCG-AE",
    "ocg_ae": "OCG-AE",
    "ocg-cn": "OCG-CN",
    "ocg_cn": "OCG-CN",
    "md": "Master Duel",
    "master duel": "Master Duel",
    "master_duel": "Master Duel",
    "masterduel": "Master Duel",
    "genesys": "Genesys",
    "genesys ocg": "Genesys OCG",
    "genesys_ocg": "Genesys OCG",
    "wcs": "World Championship",
    "world championship": "World Championship",
}

_PLACEMENT_ALIASES: dict[str, str] = {
    "all": "All",
    "top": "All",
    "winner": "Winner",
    "1st": "Winner",
    "runner-up": "Runner-Up",
    "runner_up": "Runner-Up",
    "2nd": "Runner-Up",
    "top 4": "Top 4",
    "top4": "Top 4",
    "top 8": "Top 8",
    "top8": "Top 8",
}

_TIMEFRAME_ALIASES: dict[str, str] = {
    "format": "Format",
    "current": "Format",
    "meta": "Format",
    "banlist": "Banlist",
    "1week": "1week",
    "1w": "1week",
    "2week": "2week",
    "2w": "2week",
    "1month": "1month",
    "1m": "1month",
    "2month": "2month",
    "2m": "2month",
    "3month": "3month",
    "3m": "3month",
    "6month": "6month",
    "6m": "6month",
    "12month": "12month",
    "1y": "12month",
    "all": "all",
}


def _clamp_timeout(timeout_sec: float) -> float:
    return max(2.0, min(float(timeout_sec), 60.0))


def _normalize_format(fmt: str) -> str:
    s = (fmt or "TCG").strip()
    return _FORMAT_ALIASES.get(s.lower(), s)


def _normalize_placement(placement: str) -> str:
    s = (placement or "All").strip()
    return _PLACEMENT_ALIASES.get(s.lower(), s)


def _normalize_timeframe(timeframe: str) -> str:
    s = (timeframe or "Format").strip()
    return _TIMEFRAME_ALIASES.get(s.lower(), s)


def _normalize_tier(tier: str, fmt: str) -> str:
    s = (tier or "auto").strip()
    low = s.lower()
    if low in ("auto", ""):
        return "1-3" if fmt in ("OCG", "OCG-AE", "OCG-CN", "Master Duel") else "NA"
    if low in ("na", "2-3", "competitive"):
        return "NA"
    if low in ("1-3", "casual", "all"):
        return "1-3"
    if low in ("3!", "tier3", "premier"):
        return "3!"
    if low in ("2!", "tier2"):
        return "2!"
    return s


def _http_request(
    url: str,
    post_form: Optional[dict[str, str]] = None,
    ajax: bool = False,
    timeout_sec: float = 15.0,
) -> bytes:
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept-Encoding": "gzip",
        "Referer": TOP_ARCHETYPES_PAGE_URL,
    }
    data: Optional[bytes] = None
    if post_form is not None:
        data = urllib.parse.urlencode(post_form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"

    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=_clamp_timeout(timeout_sec)) as resp:
        raw = resp.read()
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw


class _YgoProDeckHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._zone: Optional[str] = None
        self._depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.zones: dict[str, list[int]] = {"main": [], "extra": [], "side": []}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        ad = {k: (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
            return
        div_id = ad.get("id", "")
        if tag == "div" and div_id in ("main_deck", "extra_deck", "side_deck"):
            self._zone = div_id.split("_")[0]
            self._depth = 1
            return
        if self._zone is not None:
            if tag == "div":
                self._depth += 1
            elif tag == "img":
                cid_str = ad.get("data-card", "").strip()
                if cid_str.isdigit():
                    cid = int(cid_str)
                    if cid > 0:
                        self.zones[self._zone].append(cid)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if self._zone is not None and tag == "div":
            self._depth -= 1
            if self._depth <= 0:
                self._zone = None
                self._depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)


def fetch_top_archetypes(
    format: str = "TCG",
    placement: str = "All",
    tier: str = "auto",
    timeframe: str = "Format",
    date_end: Optional[str] = None,
    limit: int = 30,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    fmt = _normalize_format(format)
    plc = _normalize_placement(placement)
    tr = _normalize_tier(tier, fmt)
    tf = _normalize_timeframe(timeframe)

    form: dict[str, str] = {
        "format": fmt,
        "placement": plc,
        "tier": tr,
        "dateStart": tf,
    }
    if date_end:
        form["dateEnd"] = str(date_end).strip()

    raw = _http_request(TOP_ARCHETYPES_API_URL, post_form=form, ajax=True, timeout_sec=timeout_sec)
    data = json.loads(raw.decode("utf-8", errors="replace"))

    # Auto-fallback to tier="1-3" if tier="auto" yielded 0 results on a quiet window
    if (tier or "auto").strip().lower() in ("auto", "") and not data.get("total") and tr != "1-3":
        form["tier"] = "1-3"
        tr = "1-3"
        raw = _http_request(TOP_ARCHETYPES_API_URL, post_form=form, ajax=True, timeout_sec=timeout_sec)
        data = json.loads(raw.decode("utf-8", errors="replace"))

    total = int(data.get("total") or 0)
    raw_archs = data.get("archetypes") or []
    archetypes: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_archs[: max(1, int(limit))], start=1):
        raw_name = str(item.get("arch_1") or "")
        qty = int(item.get("quantity") or 0)
        pct = round((qty / total) * 100.0, 2) if total > 0 else 0.0
        tier_page = str(item.get("archetypeTierPage") or "")
        archetypes.append({
            "rank": idx,
            "archetype": raw_name.strip(),
            "raw_archetype_key": raw_name,
            "deck_count": qty,
            "share_pct": pct,
            "cover_card_id": int(item["arch_1_img"]) if str(item.get("arch_1_img", "")).isdigit() else None,
            "tier_page_url": f"https://ygoprodeck.com{tier_page}" if tier_page.startswith("/") else tier_page,
        })

    return {
        "source_url": TOP_ARCHETYPES_PAGE_URL,
        "format": data.get("format") or fmt,
        "placement": plc,
        "tier": tr,
        "timeframe": tf,
        "date_cutoff_start": data.get("dateCutoffStart"),
        "date_cutoff_end": data.get("dateCutoffEnd"),
        "total_topping_decks": total,
        "archetype_count": len(raw_archs),
        "archetypes": archetypes,
    }


def fetch_archetype_decks(
    archetype: str,
    format: str = "TCG",
    placement: str = "All",
    tier: str = "auto",
    timeframe: str = "Format",
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    only_with_decklist: bool = True,
    limit: int = 20,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    if not archetype or not archetype.strip():
        raise ValueError("archetype must be a non-empty string.")

    fmt = _normalize_format(format)
    plc = _normalize_placement(placement)
    tr = _normalize_tier(tier, fmt)
    tf = _normalize_timeframe(timeframe)

    resolved_arch = archetype
    d_start = date_start
    d_end = date_end

    # Resolve date window and exact archetype key (some OCG entries on YGOPRODeck carry trailing spaces)
    if not d_start or not d_end or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(d_start)):
        meta = fetch_top_archetypes(
            format=fmt,
            placement=plc,
            tier=tr,
            timeframe=d_start or tf,
            date_end=d_end,
            limit=200,
            timeout_sec=timeout_sec,
        )
        tr = meta["tier"]
        d_start = meta.get("date_cutoff_start") or "1999-01-01"
        d_end = meta.get("date_cutoff_end") or "now"
        target_low = archetype.strip().lower()
        exact_match = next(
            (a["raw_archetype_key"] for a in meta["archetypes"] if a["archetype"].lower() == target_low),
            None,
        )
        if exact_match is not None:
            resolved_arch = exact_match
        else:
            sub_match = next(
                (a["raw_archetype_key"] for a in meta["archetypes"] if target_low in a["archetype"].lower()),
                None,
            )
            if sub_match is not None:
                resolved_arch = sub_match

    form = {
        "format": fmt,
        "archetype": resolved_arch,
        "placement": plc,
        "tier": tr,
        "dateStart": str(d_start),
        "dateEnd": str(d_end),
    }
    raw = _http_request(ARCHETYPE_DECKS_API_URL, post_form=form, ajax=True, timeout_sec=timeout_sec)
    txt = raw.decode("utf-8", errors="replace").strip()
    raw_list = json.loads(txt) if txt else []
    if not isinstance(raw_list, list):
        raw_list = []

    decks: list[dict[str, Any]] = []
    for item in raw_list:
        slug = item.get("pretty_url")
        if only_with_decklist and not slug:
            continue
        decks.append({
            "deck_name": item.get("deck_name") or f"{resolved_arch.strip()} ({item.get('tournamentPlacement', 'Top')})",
            "pretty_url": slug,
            "deck_url": f"{DECK_BASE_URL}{slug}" if slug else None,
            "tournament_name": item.get("tournamentName"),
            "placement": item.get("tournamentPlacement"),
            "player_name": item.get("tournamentPlayerName"),
            "player_count": item.get("tournamentPlayerCount"),
            "submit_date": item.get("submit_date"),
            "deck_price": item.get("deck_price"),
            "deck_views": item.get("deck_views"),
            "cover_card_id": int(item["cover_card"]) if str(item.get("cover_card", "")).isdigit() else None,
        })
        if len(decks) >= max(1, int(limit)):
            break

    return {
        "source_url": TOP_ARCHETYPES_PAGE_URL,
        "format": fmt,
        "archetype": resolved_arch.strip(),
        "placement": plc,
        "tier": tr,
        "date_cutoff_start": d_start,
        "date_cutoff_end": d_end,
        "total_reported_placements": len(raw_list),
        "returned_count": len(decks),
        "decks": decks,
    }


def _extract_deck_slug_or_url(deck_url_or_slug: str) -> str:
    s = deck_url_or_slug.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return s
    s = s.strip("/")
    if s.startswith("deck/"):
        s = s[5:]
    return f"{DECK_BASE_URL}{urllib.parse.quote(s, safe='-_~')}"


def fetch_deck_from_ygoprodeck(
    deck_url_or_slug: str,
    db: Optional["CardDatabase"] = None,
    save_deck_name: Optional[str] = None,
    save_to_local: bool = True,
    check_banlist: Optional[str] = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    url = _extract_deck_slug_or_url(deck_url_or_slug)
    slug = url.rstrip("/").split("/")[-1]
    raw_html = _http_request(url, post_form=None, ajax=False, timeout_sec=timeout_sec).decode("utf-8", errors="replace")

    parser = _YgoProDeckHtmlParser()
    parser.feed(raw_html)

    main_ids = parser.zones["main"]
    extra_ids = parser.zones["extra"]
    side_ids = parser.zones["side"]
    if not main_ids and not extra_ids:
        raise ValueError(f"No deck cards found on page '{url}'. Verify that the URL/slug is a valid YGOPRODeck deck.")

    raw_title = html_mod.unescape("".join(parser.title_parts)).strip()
    deck_title = re.sub(r"\s*-\s*YGOPRODeck.*$", "", raw_title, flags=re.I).strip() or slug

    def _summarize(ids: list[int]) -> list[dict[str, Any]]:
        counts: dict[int, int] = {}
        order: list[int] = []
        for cid in ids:
            if cid not in counts:
                counts[cid] = 0
                order.append(cid)
            counts[cid] += 1
        out = []
        for cid in order:
            if db is not None:
                info = db.get_card(cid).to_summary()
            else:
                info = {"id": cid, "name": f"Card#{cid}"}
            info["count"] = counts[cid]
            out.append(info)
        return out

    unknown_ids: list[int] = []
    if db is not None:
        db.load()
        for cid in dict.fromkeys(main_ids + extra_ids + side_ids):
            c = db.get_card(cid)
            if c.name.startswith("UnknownCard#"):
                unknown_ids.append(cid)

    saved_path: Optional[str] = None
    saved_name: Optional[str] = None
    if db is not None and (save_to_local or save_deck_name):
        target_name = save_deck_name or sanitize_filename(slug, fallback="online_deck")
        saved_path = db.save_deck(target_name, main_ids, extra_ids, side_ids, created_by=f"ygopro-mcp ({url})")
        saved_name = sanitize_filename(target_name[:-4] if target_name.lower().endswith(".ydk") else target_name)

    banlist_report: Optional[dict[str, Any]] = None
    if db is not None and check_banlist:
        banlist_report = db.check_deck(
            deck_dict={"main": main_ids, "extra": extra_ids, "side": side_ids},
            banlist=check_banlist,
        )

    result: dict[str, Any] = {
        "deck_title": deck_title,
        "slug": slug,
        "source_url": url,
        "main_count": len(main_ids),
        "extra_count": len(extra_ids),
        "side_count": len(side_ids),
        "deck_dict": {
            "main": main_ids,
            "extra": extra_ids,
            "side": side_ids,
        },
        "main": _summarize(main_ids),
        "extra": _summarize(extra_ids),
        "side": _summarize(side_ids),
        "unknown_card_ids": unknown_ids,
    }
    if saved_path:
        result["saved_ydk_path"] = saved_path
        result["saved_deck_name"] = saved_name
    if banlist_report is not None:
        result["banlist_check"] = banlist_report
    return result


def import_popular_tournament_deck(
    db: "CardDatabase",
    deck_url_or_slug: Optional[str] = None,
    archetype: Optional[str] = None,
    format: str = "TCG",
    placement: str = "All",
    tier: str = "auto",
    timeframe: str = "Format",
    deck_index: int = 0,
    save_deck_name: Optional[str] = None,
    save_to_local: bool = True,
    check_banlist: Optional[str] = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    tournament_meta: Optional[dict[str, Any]] = None
    target_slug_or_url = deck_url_or_slug

    if not target_slug_or_url:
        chosen_arch = archetype
        if not chosen_arch:
            top = fetch_top_archetypes(
                format=format,
                placement=placement,
                tier=tier,
                timeframe=timeframe,
                limit=10,
                timeout_sec=timeout_sec,
            )
            if not top["archetypes"]:
                raise ValueError(f"No top archetypes found for format='{format}' timeframe='{timeframe}'.")
            chosen_arch = top["archetypes"][0]["raw_archetype_key"]

        listing = fetch_archetype_decks(
            archetype=chosen_arch,
            format=format,
            placement=placement,
            tier=tier,
            timeframe=timeframe,
            only_with_decklist=True,
            limit=max(10, deck_index + 1),
            timeout_sec=timeout_sec,
        )
        if not listing["decks"]:
            raise ValueError(f"No downloadable decklists found for archetype='{chosen_arch.strip()}' ({format}).")
        idx = max(0, min(int(deck_index), len(listing["decks"]) - 1))
        picked = listing["decks"][idx]
        target_slug_or_url = picked["pretty_url"]
        tournament_meta = {
            "archetype": listing["archetype"],
            "format": listing["format"],
            "tournament_name": picked.get("tournament_name"),
            "placement": picked.get("placement"),
            "player_name": picked.get("player_name"),
            "submit_date": picked.get("submit_date"),
        }

    imported = fetch_deck_from_ygoprodeck(
        deck_url_or_slug=target_slug_or_url,
        db=db,
        save_deck_name=save_deck_name,
        save_to_local=save_to_local,
        check_banlist=check_banlist,
        timeout_sec=timeout_sec,
    )
    if tournament_meta:
        imported["tournament_info"] = tournament_meta
    return imported
