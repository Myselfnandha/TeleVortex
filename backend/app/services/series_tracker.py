"""
Upcoming Web Series & Episode Watcher with Smart Quality Selection & Auto-Upgrade.

Monitors Telegram channels and chats (via both live MTProto NewMessage events and
periodic background scans) for newly released episodes of tracked shows such as
"Heart Beat". Picks the highest-quality release (2160p/4K > 1440p > 1080p > 720p,
source/codec tier, size), supports delayed quality upgrades, and triggers
configured actions (UI watchlist + desktop notifications, auto-save to Saved
Messages, and FDM / download manager dispatch).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import aiosqlite
from telethon import events, errors, utils
from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo

from app.config import PROXY_HOST, PROXY_PORT
from app.services.manager_detector import auto_send
from app.services.sniffer_service import (
    SUITE_DB_PATH,
    auto_rename,
    send_desktop_notification,
)
from app.services.telegram_sync import VIDEO_EXTENSIONS, canonicalize_chat_id, resolve_telegram_entity

logger = logging.getLogger("series_tracker")

DEFAULT_SCAN_INTERVAL_SECS = int(os.getenv("SERIES_TRACKER_SCAN_INTERVAL", "300"))
MAX_SCAN_CHATS_PER_SWEEP = int(os.getenv("SERIES_TRACKER_MAX_CHATS", "35"))
MAX_SCAN_MSGS_PER_CHAT = int(os.getenv("SERIES_TRACKER_MSGS_PER_CHAT", "25"))

# Leading Telegram channel / uploader prefixes stripped before show comparison
_CHANNEL_PREFIX_RE = re.compile(
    r"^(?:"
    r"@[a-z0-9_]+"
    r"|(?:sk[\s._-]*linkz*(?:[\s._-]+(?:files?|office))?"
    r"|vip[\s._-]*linkz+z?|only[\s._-]*hd[\s._-]*4[\s._-]*u?|sony[\s._-]*tamizh"
    r"|gang[\s._-]*tamil(?:[\s._-]*hd)?|smile[\s._-]*upload|friday[\s._-]*universe"
    r"|tamil[\s._-]*mob(?:[\s._-]*linkz+)?|pocket[\s._-]*tv|moviess?[\s._-]*bucket"
    r"|rg[\s._-]*movies(?:[\s._-]*links?)?|adl[\s._-]*drama|gd[\s._-]*cs?"
    r"|gmn(?:[\s._-]*links?)?|mc[\s._-]*series|(?:movie|film)[\s._-]*box(?:[\s._-]*studios?)?"
    r"|trendy[\s._-]*movies(?:[\s._-]*hub)?|trending[\s._-]*tamizhaa?s?"
    r"|movies?[\s._-]*tamizhaa?|(?:team[\s._-]+)?tamil[\s._-]*linkz+|team[\s._-]*hdt"
    r"|csz[\s._-]*movies|mspx[\s._-]*movies|aha[\s._-]*linkz?|linkz+z?"
    r"|flimshdofficial|cinemas[\s._-]*trend|prakytv|moviee?[\s._-]*man(?:[\s._-]*hd)?"
    r"|hotp(?:[\s._-]*files?)?|tamizhan|1?tamilmv|tamilblasters|tamilhq|secl4u)"
    r")[\s._:|/-]*",
    re.IGNORECASE,
)

# Multi-pattern season & episode extractor (ordered most-specific first)
_EPISODE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    # S02E77-80 / S02 EP 77 80 / S02 E05 / S02EP05
    (
        re.compile(
            r"^(.*?)\bS(\d{1,2})\s*(?:[\.\-_]*\s*(?:COMBINED|COMPLETE|PACK))?\s*[\.\-_\s]*"
            r"E(?:P|PISODE)?\s*(\d{1,4})(?:\s*(?:-|to|\s)\s*E?(?:P)?\s*(\d{1,4}))?\b(.*)$",
            re.IGNORECASE,
        ),
        "season_ep",
    ),
    # Season 2 Episode 77-80 / Season 02 Ep 05
    (
        re.compile(
            r"^(.*?)\bSeason\s*(\d{1,2})\s*[\.\-_\s]*(?:Episode|Ep)\s*(\d{1,4})"
            r"(?:\s*(?:-|to|\s)\s*(?:Ep)?\s*(\d{1,4}))?\b(.*)$",
            re.IGNORECASE,
        ),
        "season_ep",
    ),
    # 02x05 or 02x05-06
    (
        re.compile(
            r"^(.*?)\b(\d{1,2})x(\d{1,4})(?:\s*-\s*(\d{1,4}))?\b(.*)$",
            re.IGNORECASE,
        ),
        "season_ep",
    ),
    # Standalone EP 78 / Episode 78 / EP 77 80 (explicit Sxx omitted)
    (
        re.compile(
            r"^(.*?)\b(?:Episode|EP)\s*[-._]?\s*(\d{1,4})(?:\s*(?:-|to|\s)\s*(?:EP)?\s*(\d{1,4}))?\b(.*)$",
            re.IGNORECASE,
        ),
        "ep_only",
    ),
    # E05 standalone with delimiters (e.g. Heart Beat - E05 - 1080p)
    (
        re.compile(
            r"^(.*?)[\s\.\-_]+E(\d{2,4})(?:\s*-\s*E?(\d{2,4}))?\b(.*)$",
            re.IGNORECASE,
        ),
        "ep_only",
    ),
)

_TRAILING_SHOW_NOISE_RE = re.compile(
    r"\b(19\d\d|20\d\d|2160p|4320p|1440p|1080p|720p|480p|360p|240p|4k|8k|2k|uhd|fhd|hd|"
    r"s\d{1,2}\s*(?:e(?:p|pisode)?\s*\d+|combined|complete|pack)|s\d{1,2}$|season\s*\d+|(?:ep|episode)\s*\d+|\d{1,2}x\d+|"
    r"remux|bluray|blu-ray|bdrip|web-?dl|webrip|hdrip|hdtv|dvdrip|predvd|camrip|hdcam|"
    r"x264|x265|hevc|h\.?26[45]|av1|avc|10bit|8bit|hdr\d*|dv|"
    r"aac|ac3|eac3|ddp?\d*|dts|atmos|true|hq|combined|complete|pack|unrated|uncut|"
    r"multi|dual|audio|audios|tamil|telugu|hindi|malayalam|kannada|english|dubbed|esub|esubs|subs?)\b.*",
    re.IGNORECASE,
)


@dataclass
class ParsedRelease:
    raw_filename: str
    clean_filename: str
    show_title: str
    normalized_title: str
    title_tokens: List[str]
    season: int
    episode_start: int
    episode_end: int
    season_explicit: bool
    episode_label: str
    is_series: bool
    resolution: int
    quality_label: str
    quality_score: int
    file_size: int


def strip_channel_prefixes(text: str) -> str:
    """Repeatedly strip @handles, bracketed channel tags, and uploader prefixes."""
    out = re.sub(r"^\[[^\]]+\]\s*|^\{[^\}]+\}\s*", "", text.strip())
    prev = None
    while out != prev:
        prev = out
        out = _CHANNEL_PREFIX_RE.sub("", out).strip()
        out = re.sub(r"^(?:files?|org|official)\b[\s._:-]+", "", out, flags=re.IGNORECASE).strip()
        out = re.sub(r"^[\s._:|/\-]+", "", out)
    return out


def clean_show_title(raw_title: str) -> str:
    """Normalize a show title fragment by removing separators, release years, and noise."""
    working = re.sub(r"\.[a-zA-Z0-9]{2,5}(?:\.\d+)?$", "", raw_title or "")
    working = re.sub(r"[\[\(][^\]\)]*[\]\)]", " ", working)
    working = re.sub(r"[._\-]+", " ", working)
    working = strip_channel_prefixes(working)
    working = _TRAILING_SHOW_NOISE_RE.sub("", working)
    working = re.sub(r"\b(?:19|20)\d{2}\b", " ", working)
    working = re.sub(r"\s+", " ", working).strip(" -_:|")
    working = strip_channel_prefixes(working)
    return re.sub(r"\s+", " ", working).strip()


def normalize_show_tokens(title: str) -> List[str]:
    """Return lowercase alphanumeric content tokens for collision-safe matching."""
    cleaned = clean_show_title(title).lower().replace("&", " and ")
    return [tok for tok in re.findall(r"[a-z0-9]+", cleaned) if tok]


def normalize_show_key(title: str) -> str:
    """Collapse cleaned tokens into a compact key such as 'heartbeat'."""
    return "".join(normalize_show_tokens(title))


def compute_quality_rank(
    filename: str,
    file_size: int = 0,
    video_width: int = 0,
    video_height: int = 0,
) -> Tuple[int, str, int]:
    """
    Compute deterministic quality rank `(resolution, quality_label, composite_score)`.

    Composite score keeps resolution highest, followed by source tier
    (Remux > BluRay > WEB-DL > WEBRip > HDRip > DVD > CAM), codec tier
    (AV1 > HEVC/x265 > x264/AVC), and bounded file size in MB.
    """
    lower = (filename or "").lower()

    resolution = 0
    for res_val, pat in (
        (4320, r"\b(4320p|8k)\b"),
        (2160, r"\b(2160p|4k|uhd)\b"),
        (1440, r"\b(1440p|2k)\b"),
        (1080, r"\b(1080p|1080i|fhd)\b"),
        (720, r"\b(720p)\b"),
        (480, r"\b(480p)\b"),
        (360, r"\b(360p|240p)\b"),
    ):
        if re.search(pat, lower):
            resolution = res_val
            break

    # Fall back to Telegram video stream metadata dimensions when filename omits resolution
    if resolution == 0 and (video_height > 0 or video_width > 0):
        max_dim = max(video_width, video_height)
        if video_height >= 2160 or max_dim >= 3800:
            resolution = 2160
        elif video_height >= 1440 or max_dim >= 2500:
            resolution = 1440
        elif video_height >= 1000 or max_dim >= 1900:
            resolution = 1080
        elif video_height >= 700 or max_dim >= 1200:
            resolution = 720
        elif video_height >= 450:
            resolution = 480
        elif video_height > 0:
            resolution = 360

    source_tier = 20
    source_tag = ""
    for tier, tag, pat in (
        (80, "REMUX", r"\bremux\b"),
        (70, "BluRay", r"\b(bluray|blu-ray|bdrip|brrip)\b"),
        (60, "WEB-DL", r"\b(web-?dl)\b"),
        (50, "WEBRip", r"\b(webrip)\b"),
        (40, "HDRip", r"\b(hdrip|hdtv)\b"),
        (30, "DVDRip", r"\b(dvdrip)\b"),
        (0, "CAM", r"\b(predvd|hdcam|camrip|hdts|telesync)\b"),
    ):
        if re.search(pat, lower):
            source_tier = tier
            source_tag = tag
            break

    codec_tier = 1
    codec_tag = ""
    if re.search(r"\bav1\b", lower):
        codec_tier = 4
        codec_tag = "AV1"
    elif re.search(r"\b(hevc|x265|h\.?265|10bit)\b", lower):
        codec_tier = 3
        codec_tag = "HEVC"
    elif re.search(r"\b(x264|h\.?264|avc)\b", lower):
        codec_tier = 2
        codec_tag = "x264"

    size_mb = min(max(int(file_size // (1024 * 1024)), 0), 999_999)
    composite_score = (
        (resolution * 1_000_000_000)
        + (source_tier * 10_000_000)
        + (codec_tier * 1_000_000)
        + size_mb
    )

    parts: List[str] = []
    if resolution >= 4320:
        parts.append("8K")
    elif resolution >= 2160:
        parts.append("2160p 4K")
    elif resolution > 0:
        parts.append(f"{resolution}p")
    else:
        parts.append("SD")
    if source_tag:
        parts.append(source_tag)
    if codec_tag:
        parts.append(codec_tag)

    return resolution, " ".join(parts), composite_score


def parse_episode_release(
    filename: str,
    file_size: int = 0,
    video_width: int = 0,
    video_height: int = 0,
) -> ParsedRelease:
    """Parse show title, season/episode range, and quality rank from a Telegram video filename."""
    clean_fname = auto_rename(filename or "")
    stem = re.sub(r"\.[a-zA-Z0-9]{2,5}(?:\.\d+)?$", "", filename or "")
    # Separate glued forms like "2025S02" or "S02EP77"
    spaced = re.sub(r"(?i)\b(v\d{1,2})(s\d{1,2})\b", r"\1 \2", stem)
    spaced = re.sub(r"(?i)\b(s\d{1,2})(e(?:p)?\d{1,4})\b", r"\1 \2", spaced)
    spaced = re.sub(r"([a-zA-Z])((?:19|20)\d{2})\b", r"\1 \2", spaced)
    spaced = re.sub(r"((?:19|20)\d{2})([a-zA-Z]{2,})", r"\1 \2", spaced)

    season = 0
    ep_start = 0
    ep_end = 0
    season_explicit = False
    is_series = False
    raw_show = spaced

    for pat, kind in _EPISODE_PATTERNS:
        m = pat.match(spaced)
        if not m:
            continue
        is_series = True
        prefix = (m.group(1) or "").strip()
        if kind == "season_ep":
            season = int(m.group(2) or 1)
            ep_start = int(m.group(3) or 1)
            raw_end = m.group(4)
            trailing = (m.group(5) or "").strip()
            season_explicit = True
        else:
            season = 1
            ep_start = int(m.group(2) or 1)
            raw_end = m.group(3)
            trailing = (m.group(4) or "").strip()
            season_explicit = False

        # Reject years (2025) or file sizes ("700 MB") mistakenly captured as ep_end
        ep_end = ep_start
        if raw_end:
            cand_end = int(raw_end)
            trailing_head = trailing.lstrip().lower()
            is_unit = bool(re.match(r"^(?:mb|gb|kb|kbps|fps|hz|bit|x26[45])\b", trailing_head))
            is_year = 1900 <= cand_end <= 2099
            if not is_unit and not is_year and ep_start < cand_end <= ep_start + 30:
                ep_end = cand_end
        raw_show = prefix if clean_show_title(prefix) else trailing or prefix
        break

    show_title = clean_show_title(raw_show)
    tokens = normalize_show_tokens(raw_show)
    norm_key = "".join(tokens)

    if ep_end > ep_start:
        ep_label = f"S{season:02d}E{ep_start:02d}-{ep_end:02d}"
    elif is_series:
        ep_label = f"S{season:02d}E{ep_start:02d}"
    else:
        ep_label = ""

    resolution, q_label, q_score = compute_quality_rank(
        filename or clean_fname,
        file_size=file_size,
        video_width=video_width,
        video_height=video_height,
    )

    return ParsedRelease(
        raw_filename=filename or "",
        clean_filename=clean_fname,
        show_title=show_title,
        normalized_title=norm_key,
        title_tokens=tokens,
        season=season,
        episode_start=ep_start,
        episode_end=ep_end,
        season_explicit=season_explicit,
        episode_label=ep_label,
        is_series=is_series,
        resolution=resolution,
        quality_label=q_label,
        quality_score=q_score,
        file_size=int(file_size or 0),
    )


def _match_show_tokens(candidate: ParsedRelease, rule_title: str, aliases: List[str]) -> bool:
    """Collision-safe matcher supporting channel/studio prefixes on multi-word shows."""
    if not candidate.normalized_title or not candidate.title_tokens:
        return False

    targets = [rule_title, *(aliases or [])]
    for target in targets:
        target_tokens = normalize_show_tokens(target)
        if not target_tokens:
            continue
        target_key = "".join(target_tokens)

        if candidate.normalized_title == target_key:
            return True

        # For multi-word shows (e.g. "Heart Beat"), allow up to 2 leading channel tags
        # that weren't in the static spam list (e.g. "CustomTeam Heart Beat S03E01")
        if len(target_tokens) >= 2 and len(candidate.title_tokens) > len(target_tokens):
            extra_prefix = len(candidate.title_tokens) - len(target_tokens)
            if extra_prefix <= 2 and candidate.title_tokens[-len(target_tokens):] == target_tokens:
                return True

    return False


def _selection_sort_key(
    resolution: int,
    quality_score: int,
    preferred_quality: int,
) -> Tuple[int, int]:
    """Rank candidates respecting an optional resolution cap (preferred_quality > 0)."""
    if preferred_quality and preferred_quality > 0:
        if resolution <= 0:
            # Unknown resolution must rank strictly below known resolutions within cap
            return (0, quality_score)
        within_cap = 1 if resolution <= preferred_quality else 0
        exact_target = 1 if resolution == preferred_quality else 0
        return (within_cap, exact_target * 10**18 + quality_score)
    return (1, quality_score)


def _is_video_message(message: Any) -> Tuple[bool, str, int, int, int]:
    """Extract `(is_video, filename, file_size, width, height)` cleanly from a Telethon message."""
    if not message or not getattr(message, "media", None):
        return False, "", 0, 0, 0

    file_obj = getattr(message, "file", None)
    if not file_obj:
        return False, "", 0, 0, 0

    fname = getattr(file_obj, "name", None) or ""
    mime = (getattr(file_obj, "mime_type", None) or "").lower()
    size = int(getattr(file_obj, "size", None) or 0)
    width = 0
    height = 0

    doc = getattr(message, "document", None) or getattr(getattr(message, "media", None), "document", None)
    for attr in getattr(doc, "attributes", None) or []:
        if isinstance(attr, DocumentAttributeVideo):
            width = int(getattr(attr, "w", 0) or 0)
            height = int(getattr(attr, "h", 0) or 0)
        elif isinstance(attr, DocumentAttributeFilename) and not fname:
            fname = getattr(attr, "file_name", "") or ""

    if not fname:
        ext = ".mp4" if mime.startswith("video/") else ""
        fname = f"media_{getattr(message, 'id', 0)}{ext}"

    ext = os.path.splitext(fname.lower())[1]
    is_vid = ext in VIDEO_EXTENSIONS or mime.startswith("video/") or bool(height > 0 and ext in ("", ".bin"))
    return is_vid, fname, size, width, height


@dataclass
class PendingCandidate:
    rule_id: str
    user_id: str
    chat_id: Union[int, str]
    chat_title: str
    message_id: int
    parsed: ParsedRelease
    posted_at: float
    message: Any = None
    client: Any = None
    source_peer: Any = None


class SeriesTrackerService:
    """Tracks upcoming web series episodes across Telegram chats and picks top quality."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path: Path = Path(db_path) if db_path else SUITE_DB_PATH
        self._init_schema_sync()

        self._clients: Dict[str, Any] = {}
        self._handlers: Dict[str, Tuple[Any, Any]] = {}
        self._my_ids: Dict[str, Optional[int]] = {}
        self._our_forwarded_me_ids: Set[int] = set()
        self._our_forwarded_me_ids_by_user: Dict[str, Set[int]] = {}

        self._pending_groups: Dict[Tuple[str, str, int, int, int], List[PendingCandidate]] = {}
        self._pending_timers: Dict[Tuple[str, str, int, int, int], asyncio.TimerHandle] = {}
        self._scanner_task: Optional[asyncio.Task] = None
        self._scan_lock = asyncio.Lock()
        self.scan_interval_secs: int = max(60, DEFAULT_SCAN_INTERVAL_SECS)
        self.last_sweep_at: float = 0.0
        self.is_scanning: bool = False

    def _init_schema_sync(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.db_path), timeout=10.0) as conn:
            conn.execute("PRAGMA busy_timeout=10000;")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tracked_series (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'default',
                    title TEXT NOT NULL,
                    normalized_title TEXT NOT NULL,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    last_season INTEGER NOT NULL DEFAULT 0,
                    last_episode INTEGER NOT NULL DEFAULT 0,
                    min_quality INTEGER NOT NULL DEFAULT 0,
                    preferred_quality INTEGER NOT NULL DEFAULT 0,
                    quality_wait_secs INTEGER NOT NULL DEFAULT 25,
                    source_channels_json TEXT NOT NULL DEFAULT '[]',
                    auto_notify INTEGER NOT NULL DEFAULT 1,
                    auto_download INTEGER NOT NULL DEFAULT 0,
                    auto_save_me INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_scanned_at REAL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tracked_series_user ON tracked_series(user_id, enabled);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tracked_episode_releases (
                    id TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT 'default',
                    series_title TEXT NOT NULL,
                    season INTEGER NOT NULL,
                    episode_start INTEGER NOT NULL,
                    episode_end INTEGER NOT NULL,
                    episode_label TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    chat_title TEXT DEFAULT '',
                    message_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    clean_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    resolution INTEGER NOT NULL DEFAULT 0,
                    quality_label TEXT NOT NULL,
                    quality_score INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'detected',
                    upgrade_count INTEGER NOT NULL DEFAULT 0,
                    previous_quality_label TEXT DEFAULT NULL,
                    previous_filename TEXT DEFAULT NULL,
                    saved_to_me INTEGER NOT NULL DEFAULT 0,
                    saved_me_message_id INTEGER DEFAULT NULL,
                    auto_downloaded INTEGER NOT NULL DEFAULT 0,
                    manager_used TEXT DEFAULT NULL,
                    posted_at REAL NOT NULL DEFAULT 0,
                    detected_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(rule_id, season, episode_start, episode_end)
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tracked_releases_rule ON tracked_episode_releases(rule_id, updated_at DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tracked_releases_user ON tracked_episode_releases(user_id, updated_at DESC);"
            )
            conn.commit()

    def _row_to_rule(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "normalized_title": row["normalized_title"],
            "aliases": json.loads(row["aliases_json"] or "[]"),
            "last_season": int(row["last_season"] or 0),
            "last_episode": int(row["last_episode"] or 0),
            "min_quality": int(row["min_quality"] or 0),
            "preferred_quality": int(row["preferred_quality"] or 0),
            "quality_wait_secs": int(row["quality_wait_secs"] if row["quality_wait_secs"] is not None else 25),
            "source_channels": json.loads(row["source_channels_json"] or "[]"),
            "auto_notify": bool(row["auto_notify"]),
            "auto_download": bool(row["auto_download"]),
            "auto_save_me": bool(row["auto_save_me"]),
            "enabled": bool(row["enabled"]),
            "last_scanned_at": float(row["last_scanned_at"] or 0),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _row_to_detection(self, row: sqlite3.Row) -> Dict[str, Any]:
        cid = str(row["chat_id"])
        mid = int(row["message_id"])
        fname = row["filename"]
        tenant_id = row["user_id"] if row["user_id"] != "default" else None

        grant_token = ""
        try:
            from app.services.vlc_playback import playback_grants

            grant_token = playback_grants.issue(cid, mid, tenant_id=tenant_id)
        except Exception:
            grant_token = ""

        q_suffix = f"?grant={urllib.parse.quote(grant_token)}" if grant_token else ""
        enc_cid = urllib.parse.quote(cid, safe="")
        enc_fname = urllib.parse.quote(fname, safe="")
        return {
            "id": row["id"],
            "rule_id": row["rule_id"],
            "user_id": row["user_id"],
            "series_title": row["series_title"],
            "season": int(row["season"]),
            "episode_start": int(row["episode_start"]),
            "episode_end": int(row["episode_end"]),
            "episode_label": row["episode_label"],
            "chat_id": cid,
            "chat_title": row["chat_title"] or cid,
            "message_id": mid,
            "filename": fname,
            "clean_name": row["clean_name"],
            "file_size": int(row["file_size"] or 0),
            "resolution": int(row["resolution"] or 0),
            "quality_label": row["quality_label"],
            "quality_score": int(row["quality_score"] or 0),
            "status": row["status"],
            "upgrade_count": int(row["upgrade_count"] or 0),
            "previous_quality_label": row["previous_quality_label"],
            "previous_filename": row["previous_filename"],
            "saved_to_me": bool(row["saved_to_me"]),
            "saved_me_message_id": row["saved_me_message_id"],
            "auto_downloaded": bool(row["auto_downloaded"]),
            "manager_used": row["manager_used"],
            "posted_at": float(row["posted_at"] or 0),
            "detected_at": float(row["detected_at"]),
            "updated_at": float(row["updated_at"]),
            "stream_url": f"/stream/{enc_cid}/{mid}/{enc_fname}{q_suffix}",
            "download_url": f"/dl/{enc_cid}/{mid}/{enc_fname}{q_suffix}",
        }

    # ────────────────────────────────────────────────────────
    #  CRUD Operations
    # ────────────────────────────────────────────────────────

    async def list_rules(self, user_id: str = "default") -> List[Dict[str, Any]]:
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                "SELECT * FROM tracked_series WHERE user_id = ? ORDER BY updated_at DESC;",
                (user_id,),
            )
            rows = await cur.fetchall()
            return [self._row_to_rule(r) for r in rows]

    async def get_rule(self, rule_id: str, user_id: str = "default") -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                "SELECT * FROM tracked_series WHERE id = ? AND user_id = ? LIMIT 1;",
                (rule_id, user_id),
            )
            row = await cur.fetchone()
            return self._row_to_rule(row) if row else None

    async def list_detections(
        self,
        user_id: str = "default",
        rule_id: Optional[str] = None,
        limit: int = 80,
    ) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            if rule_id:
                cur = await db.execute(
                    """
                    SELECT * FROM tracked_episode_releases
                    WHERE user_id = ? AND rule_id = ?
                    ORDER BY updated_at DESC LIMIT ?;
                    """,
                    (user_id, rule_id, limit),
                )
            else:
                cur = await db.execute(
                    """
                    SELECT * FROM tracked_episode_releases
                    WHERE user_id = ?
                    ORDER BY updated_at DESC LIMIT ?;
                    """,
                    (user_id, limit),
                )
            rows = await cur.fetchall()
            return [self._row_to_detection(r) for r in rows]

    async def upsert_rule(
        self,
        title: str,
        user_id: str = "default",
        aliases: Optional[List[str]] = None,
        last_season: int = 0,
        last_episode: int = 0,
        min_quality: int = 0,
        preferred_quality: int = 0,
        quality_wait_secs: int = 25,
        source_channels: Optional[List[str]] = None,
        auto_notify: bool = True,
        auto_download: bool = False,
        auto_save_me: bool = True,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        cleaned_title = clean_show_title(title) or title.strip()
        norm_key = normalize_show_key(cleaned_title)
        if not norm_key:
            raise ValueError("Show title must contain alphanumeric characters.")

        now = time.time()
        clean_aliases = [a.strip() for a in (aliases or []) if a and a.strip()]
        clean_channels = [str(c).strip() for c in (source_channels or []) if str(c).strip()]

        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                "SELECT * FROM tracked_series WHERE user_id = ? AND normalized_title = ? LIMIT 1;",
                (user_id, norm_key),
            )
            existing = await cur.fetchone()
            if existing:
                rule_id = existing["id"]
                await db.execute(
                    """
                    UPDATE tracked_series
                    SET title = ?, aliases_json = ?, last_season = ?, last_episode = ?,
                        min_quality = ?, preferred_quality = ?, quality_wait_secs = ?,
                        source_channels_json = ?, auto_notify = ?, auto_download = ?,
                        auto_save_me = ?, enabled = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?;
                    """,
                    (
                        cleaned_title,
                        json.dumps(clean_aliases),
                        max(0, int(last_season)),
                        max(0, int(last_episode)),
                        max(0, int(min_quality)),
                        max(0, int(preferred_quality)),
                        max(0, min(300, int(quality_wait_secs))),
                        json.dumps(clean_channels),
                        int(bool(auto_notify)),
                        int(bool(auto_download)),
                        int(bool(auto_save_me)),
                        int(bool(enabled)),
                        now,
                        rule_id,
                        user_id,
                    ),
                )
            else:
                rule_id = f"ser_{uuid.uuid4().hex[:12]}"
                await db.execute(
                    """
                    INSERT INTO tracked_series (
                        id, user_id, title, normalized_title, aliases_json,
                        last_season, last_episode, min_quality, preferred_quality,
                        quality_wait_secs, source_channels_json, auto_notify,
                        auto_download, auto_save_me, enabled, last_scanned_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?);
                    """,
                    (
                        rule_id,
                        user_id,
                        cleaned_title,
                        norm_key,
                        json.dumps(clean_aliases),
                        max(0, int(last_season)),
                        max(0, int(last_episode)),
                        max(0, int(min_quality)),
                        max(0, int(preferred_quality)),
                        max(0, min(300, int(quality_wait_secs))),
                        json.dumps(clean_channels),
                        int(bool(auto_notify)),
                        int(bool(auto_download)),
                        int(bool(auto_save_me)),
                        int(bool(enabled)),
                        now,
                        now,
                    ),
                )
            await db.commit()
            cur = await db.execute("SELECT * FROM tracked_series WHERE id = ?;", (rule_id,))
            row = await cur.fetchone()
            rule = self._row_to_rule(row)

        await self._emit_state_update("series_tracker:rules_updated", {"rule": rule}, user_id)
        return rule

    async def update_rule(
        self,
        rule_id: str,
        user_id: str = "default",
        patch: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not patch:
            return await self.get_rule(rule_id, user_id)

        allowed_scalars = {
            "last_season": lambda v: max(0, int(v)),
            "last_episode": lambda v: max(0, int(v)),
            "min_quality": lambda v: max(0, int(v)),
            "preferred_quality": lambda v: max(0, int(v)),
            "quality_wait_secs": lambda v: max(0, min(300, int(v))),
            "auto_notify": lambda v: int(bool(v)),
            "auto_download": lambda v: int(bool(v)),
            "auto_save_me": lambda v: int(bool(v)),
            "enabled": lambda v: int(bool(v)),
        }

        sets: List[str] = ["updated_at = ?"]
        params: List[Any] = [time.time()]

        if "title" in patch and patch["title"]:
            c_title = clean_show_title(str(patch["title"])) or str(patch["title"]).strip()
            norm_k = normalize_show_key(c_title)
            if not norm_k:
                raise ValueError("Invalid show title.")
            sets.extend(["title = ?", "normalized_title = ?"])
            params.extend([c_title, norm_k])

        if "aliases" in patch and patch["aliases"] is not None:
            clean_aliases = [str(a).strip() for a in patch["aliases"] if str(a).strip()]
            sets.append("aliases_json = ?")
            params.append(json.dumps(clean_aliases))

        if "source_channels" in patch and patch["source_channels"] is not None:
            clean_chs = [str(c).strip() for c in patch["source_channels"] if str(c).strip()]
            sets.append("source_channels_json = ?")
            params.append(json.dumps(clean_chs))

        for col, coerce in allowed_scalars.items():
            if col in patch and patch[col] is not None:
                sets.append(f"{col} = ?")
                params.append(coerce(patch[col]))

        params.extend([rule_id, user_id])
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            await db.execute(
                f"UPDATE tracked_series SET {', '.join(sets)} WHERE id = ? AND user_id = ?;",
                tuple(params),
            )
            await db.commit()
            cur = await db.execute(
                "SELECT * FROM tracked_series WHERE id = ? AND user_id = ? LIMIT 1;",
                (rule_id, user_id),
            )
            row = await cur.fetchone()
            if not row:
                return None
            rule = self._row_to_rule(row)

        await self._emit_state_update("series_tracker:rules_updated", {"rule": rule}, user_id)
        return rule

    async def delete_rule(self, rule_id: str, user_id: str = "default") -> bool:
        for key in list(self._pending_groups.keys()):
            if key[0] == user_id and key[1] == rule_id:
                self._pending_groups.pop(key, None)
                timer = self._pending_timers.pop(key, None)
                if timer:
                    timer.cancel()

        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            cur = await db.execute(
                "DELETE FROM tracked_series WHERE id = ? AND user_id = ?;",
                (rule_id, user_id),
            )
            await db.execute(
                "DELETE FROM tracked_episode_releases WHERE rule_id = ? AND user_id = ?;",
                (rule_id, user_id),
            )
            await db.commit()
            deleted = cur.rowcount > 0

        if deleted:
            await self._emit_state_update(
                "series_tracker:rules_updated",
                {"deleted_rule_id": rule_id},
                user_id,
            )
        return deleted

    async def mark_detection_watched(
        self,
        detection_id: str,
        user_id: str = "default",
    ) -> Optional[Dict[str, Any]]:
        """Mark release watched and advance rule's baseline `(last_season, last_episode)`."""
        now = time.time()
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                "SELECT * FROM tracked_episode_releases WHERE id = ? AND user_id = ? LIMIT 1;",
                (detection_id, user_id),
            )
            det_row = await cur.fetchone()
            if not det_row:
                return None

            await db.execute(
                "UPDATE tracked_episode_releases SET status = 'watched', updated_at = ? WHERE id = ?;",
                (now, detection_id),
            )

            rule_cur = await db.execute(
                "SELECT last_season, last_episode FROM tracked_series WHERE id = ? AND user_id = ? LIMIT 1;",
                (det_row["rule_id"], user_id),
            )
            r_row = await rule_cur.fetchone()
            if r_row:
                curr_pos = (int(r_row["last_season"]), int(r_row["last_episode"]))
                new_pos = (int(det_row["season"]), int(det_row["episode_end"]))
                if new_pos > curr_pos:
                    await db.execute(
                        "UPDATE tracked_series SET last_season = ?, last_episode = ?, updated_at = ? WHERE id = ?;",
                        (new_pos[0], new_pos[1], now, det_row["rule_id"]),
                    )
            await db.commit()

            cur2 = await db.execute("SELECT * FROM tracked_episode_releases WHERE id = ?;", (detection_id,))
            updated = await cur2.fetchone()
            result = self._row_to_detection(updated)

        await self._emit_state_update("series_tracker:rules_updated", {"detection": result}, user_id)
        return result

    # ────────────────────────────────────────────────────────
    #  Telethon Attachment, Live Filtering & Quality Evaluation
    # ────────────────────────────────────────────────────────

    def attach_to_client(self, client: Any, user_id: Optional[str] = None) -> None:
        """Attach live Telegram NewMessage listener and start periodic watcher if runtime active."""
        add_fn = getattr(client, "add_event_handler", None)
        if not client or not callable(add_fn) or asyncio.iscoroutinefunction(add_fn):
            return
        uid = str(user_id or getattr(client, "_tenant_user_id", None) or "default")
        existing = self._handlers.get(uid)
        if existing:
            old_client, old_handler = existing
            if old_client is client:
                self.ensure_background_scanner()
                return
            try:
                old_client.remove_event_handler(old_handler)
            except Exception as e:
                logger.debug(f"Could not detach previous series tracker handler: {e}")

        self._clients[uid] = client

        async def _on_new_message(event):
            try:
                await self.process_incoming_event(event, client=client, user_id=uid)
            except Exception as exc:
                logger.debug(f"Series tracker event processing notice: {exc}")

        client.add_event_handler(_on_new_message, events.NewMessage())
        self._handlers[uid] = (client, _on_new_message)
        logger.info(f"SeriesTracker listener attached for user={uid}.")
        self.ensure_background_scanner()

    def ensure_background_scanner(self) -> None:
        """Start periodic sweep loop outside test mode."""
        if os.environ.get("TG_TEST_MODE") == "1":
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._scanner_task is None or self._scanner_task.done():
            from app.task_utils import spawn_background_task
            self._scanner_task = spawn_background_task(
                self._scanner_loop(),
                name="series_tracker_scanner",
                task_logger=logger,
            )

    async def stop(self) -> None:
        """Cancel periodic sweep, pending quality timers, and detach handlers cleanly."""
        if self._scanner_task and not self._scanner_task.done():
            self._scanner_task.cancel()
            await asyncio.gather(self._scanner_task, return_exceptions=True)
        self._scanner_task = None

        for timer in list(self._pending_timers.values()):
            try:
                timer.cancel()
            except Exception:
                pass
        self._pending_timers.clear()
        self._pending_groups.clear()

        for uid, (client, handler) in list(self._handlers.items()):
            try:
                client.remove_event_handler(handler)
            except Exception as e:
                logger.debug(f"SeriesTracker detach error ({uid}): {e}")
        self._handlers.clear()

    async def _get_my_id(self, client: Any, user_id: str) -> Optional[int]:
        if user_id in self._my_ids and self._my_ids[user_id]:
            return self._my_ids[user_id]
        try:
            me = await client.get_me()
            if me and getattr(me, "id", None):
                self._my_ids[user_id] = int(me.id)
                return self._my_ids[user_id]
        except Exception:
            pass
        return None

    def _rule_matches_chat(
        self,
        rule: Dict[str, Any],
        chat_id: Union[int, str],
        username: str = "",
        my_id: Optional[int] = None,
    ) -> bool:
        """Check whether a chat belongs to the rule's watched channel list (empty = all)."""
        channels = rule.get("source_channels") or []
        canon, aliases = canonicalize_chat_id(chat_id, my_id=my_id)

        # Avoid re-processing messages forwarded by us into Saved Messages unless Saved is tracked
        is_saved = canon == "me" or (my_id is not None and str(chat_id) == str(my_id))
        if not channels:
            return not is_saved

        alias_set = {a.lower() for a in aliases}
        clean_un = (username or "").lower().lstrip("@")
        alias_digits = {a.replace("-100", "").lstrip("-") for a in alias_set if a.lstrip("-").isdigit()}

        for raw in channels:
            rc = str(raw).strip().lower()
            if not rc:
                continue
            r_clean = rc.lstrip("@")
            if rc in alias_set or r_clean in alias_set:
                return True
            if clean_un and r_clean == clean_un:
                return True
            r_digits = rc.replace("-100", "").lstrip("-")
            if r_digits and r_digits in alias_digits:
                return True
        return False

    def _evaluate_candidate_against_rule(
        self,
        rule: Dict[str, Any],
        parsed: ParsedRelease,
    ) -> Optional[Tuple[int, int, int, int, str]]:
        """
        Validate episode progression & quality constraints for a rule.

        Returns `(effective_season, ep_start, ep_end, is_valid_marker, ep_label)`
        or `None` if the candidate does not belong or is too old / below min_quality.
        """
        if not parsed.is_series:
            return None

        if not _match_show_tokens(parsed, rule["title"], rule.get("aliases") or []):
            return None

        min_q = int(rule.get("min_quality") or 0)
        if min_q > 0 and parsed.resolution < min_q:
            return None

        last_season = int(rule.get("last_season") or 0)
        last_ep = int(rule.get("last_episode") or 0)

        # Handle releases missing an explicit Sxx tag (e.g. "Heart Beat EP81 1080p")
        eff_season = parsed.season
        if not parsed.season_explicit and last_season > 1 and parsed.episode_end > last_ep:
            eff_season = last_season

        if (eff_season, parsed.episode_end) <= (last_season, last_ep):
            return None

        ep_label = (
            f"S{eff_season:02d}E{parsed.episode_start:02d}-{parsed.episode_end:02d}"
            if parsed.episode_end > parsed.episode_start
            else f"S{eff_season:02d}E{parsed.episode_start:02d}"
        )
        return eff_season, parsed.episode_start, parsed.episode_end, 1, ep_label

    async def process_incoming_event(
        self,
        event: Any,
        client: Any = None,
        user_id: str = "default",
    ) -> int:
        """Process a live Telethon NewMessage event against all enabled series rules."""
        message = getattr(event, "message", None)
        msg_id = getattr(message, "id", None) if message else None
        forwarded_set = (
            self._our_forwarded_me_ids
            if user_id == "default"
            else self._our_forwarded_me_ids_by_user.get(user_id, set())
        )
        if not message or msg_id in forwarded_set:
            return 0

        is_vid, fname, size, w, h = _is_video_message(message)
        if not is_vid:
            return 0

        chat_id = getattr(event, "chat_id", None) or getattr(message, "chat_id", None) or 0
        chat = getattr(event, "chat", None)
        if chat is None and hasattr(event, "get_chat"):
            try:
                chat = await event.get_chat()
            except Exception:
                chat = None

        chat_title = (
            getattr(chat, "title", None)
            or f"{getattr(chat, 'first_name', '') or ''} {getattr(chat, 'last_name', '') or ''}".strip()
            or getattr(chat, "username", None)
            or str(chat_id)
        )
        chat_username = getattr(chat, "username", "") or ""
        my_id = await self._get_my_id(client, user_id) if client else None

        rules = [r for r in await self.list_rules(user_id) if r["enabled"]]
        if not rules:
            return 0

        parsed = parse_episode_release(fname, file_size=size, video_width=w, video_height=h)
        if not parsed.is_series:
            return 0

        posted_at = (
            message.date.timestamp()
            if getattr(message, "date", None) and hasattr(message.date, "timestamp")
            else time.time()
        )

        matched_count = 0
        for rule in rules:
            if not self._rule_matches_chat(rule, chat_id, chat_username, my_id=my_id):
                continue
            eval_res = self._evaluate_candidate_against_rule(rule, parsed)
            if not eval_res:
                continue

            eff_season, ep_start, ep_end, _, ep_label = eval_res
            adj_parsed = ParsedRelease(
                **{
                    **parsed.__dict__,
                    "season": eff_season,
                    "episode_label": ep_label,
                }
            )
            cand = PendingCandidate(
                rule_id=rule["id"],
                user_id=user_id,
                chat_id=chat_id,
                chat_title=chat_title,
                message_id=int(message.id),
                parsed=adj_parsed,
                posted_at=posted_at,
                message=message,
                client=client,
                source_peer=chat if chat is not None else chat_id,
            )

            group_key = (user_id, rule["id"], eff_season, ep_start, ep_end)
            await self._enqueue_candidate(group_key, cand, wait_secs=int(rule.get("quality_wait_secs") or 0))
            matched_count += 1

        return matched_count

    async def _enqueue_candidate(
        self,
        group_key: Tuple[str, str, int, int, int],
        cand: PendingCandidate,
        wait_secs: int,
    ) -> None:
        bucket = self._pending_groups.setdefault(group_key, [])
        if any(
            str(existing.chat_id) == str(cand.chat_id) and existing.message_id == cand.message_id
            for existing in bucket
        ):
            return
        bucket.append(cand)

        if wait_secs <= 0:
            await self._flush_episode_group(group_key)
            return

        prev_timer = self._pending_timers.get(group_key)
        if prev_timer:
            prev_timer.cancel()

        loop = asyncio.get_running_loop()

        def _trigger_flush(gk=group_key):
            from app.task_utils import spawn_background_task
            spawn_background_task(self._flush_episode_group(gk), name="series_flush_episode", task_logger=logger)

        self._pending_timers[group_key] = loop.call_later(wait_secs, _trigger_flush)

    async def _flush_episode_group(
        self,
        group_key: Tuple[str, str, int, int, int],
    ) -> Optional[Dict[str, Any]]:
        """Pick highest-quality candidate for an episode group, insert or upgrade DB, and dispatch actions."""
        candidates = self._pending_groups.pop(group_key, [])
        timer = self._pending_timers.pop(group_key, None)
        if timer:
            timer.cancel()
        if not candidates:
            return None

        user_id, rule_id, season, ep_start, ep_end = group_key
        rule = await self.get_rule(rule_id, user_id)
        if not rule or not rule["enabled"]:
            return None

        preferred_q = int(rule.get("preferred_quality") or 0)
        best = max(
            candidates,
            key=lambda c: _selection_sort_key(c.parsed.resolution, c.parsed.quality_score, preferred_q),
        )

        # Ensure baseline cutoff still holds before writing
        if (season, ep_end) <= (int(rule["last_season"]), int(rule["last_episode"])):
            return None

        now = time.time()
        detection_row: Optional[Dict[str, Any]] = None
        is_upgrade = False

        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                """
                SELECT * FROM tracked_episode_releases
                WHERE rule_id = ? AND season = ? AND episode_start = ? AND episode_end = ?
                LIMIT 1;
                """,
                (rule_id, season, ep_start, ep_end),
            )
            existing = await cur.fetchone()

            if existing is None:
                det_id = f"rel_{uuid.uuid4().hex[:12]}"
                await db.execute(
                    """
                    INSERT INTO tracked_episode_releases (
                        id, rule_id, user_id, series_title, season, episode_start, episode_end,
                        episode_label, chat_id, chat_title, message_id, filename, clean_name,
                        file_size, resolution, quality_label, quality_score, status, upgrade_count,
                        previous_quality_label, previous_filename, saved_to_me, auto_downloaded,
                        posted_at, detected_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'detected', 0, NULL, NULL, 0, 0, ?, ?, ?);
                    """,
                    (
                        det_id,
                        rule_id,
                        user_id,
                        rule["title"],
                        season,
                        ep_start,
                        ep_end,
                        best.parsed.episode_label,
                        str(best.chat_id),
                        best.chat_title,
                        best.message_id,
                        best.parsed.raw_filename,
                        best.parsed.clean_filename,
                        best.parsed.file_size,
                        best.parsed.resolution,
                        best.parsed.quality_label,
                        best.parsed.quality_score,
                        best.posted_at,
                        now,
                        now,
                    ),
                )
                await db.commit()
                cur2 = await db.execute("SELECT * FROM tracked_episode_releases WHERE id = ?;", (det_id,))
                detection_row = self._row_to_detection(await cur2.fetchone())
            else:
                if existing["status"] == "watched":
                    return None
                existing_key = _selection_sort_key(
                    int(existing["resolution"] or 0),
                    int(existing["quality_score"] or 0),
                    preferred_q,
                )
                best_key = _selection_sort_key(
                    best.parsed.resolution,
                    best.parsed.quality_score,
                    preferred_q,
                )
                if best_key <= existing_key:
                    return None

                is_upgrade = True
                det_id = existing["id"]
                await db.execute(
                    """
                    UPDATE tracked_episode_releases
                    SET chat_id = ?, chat_title = ?, message_id = ?, filename = ?, clean_name = ?,
                        file_size = ?, resolution = ?, quality_label = ?, quality_score = ?,
                        status = 'upgraded', upgrade_count = upgrade_count + 1,
                        previous_quality_label = ?, previous_filename = ?,
                        saved_to_me = 0, auto_downloaded = 0, posted_at = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (
                        str(best.chat_id),
                        best.chat_title,
                        best.message_id,
                        best.parsed.raw_filename,
                        best.parsed.clean_filename,
                        best.parsed.file_size,
                        best.parsed.resolution,
                        best.parsed.quality_label,
                        best.parsed.quality_score,
                        existing["quality_label"],
                        existing["filename"],
                        best.posted_at,
                        now,
                        det_id,
                    ),
                )
                await db.commit()
                cur2 = await db.execute("SELECT * FROM tracked_episode_releases WHERE id = ?;", (det_id,))
                detection_row = self._row_to_detection(await cur2.fetchone())

        if not detection_row:
            return None

        return await self._dispatch_actions(
            rule=rule,
            detection=detection_row,
            client=best.client or self._clients.get(user_id),
            source_peer=best.source_peer,
            is_upgrade=is_upgrade,
        )

    async def _dispatch_actions(
        self,
        rule: Dict[str, Any],
        detection: Dict[str, Any],
        client: Any = None,
        source_peer: Any = None,
        is_upgrade: bool = False,
    ) -> Dict[str, Any]:
        """Run enabled automation actions (notify, save to Saved Messages, download manager)."""
        user_id = rule["user_id"]
        updates: Dict[str, Any] = {}

        if rule.get("auto_save_me") and client is not None and not detection.get("saved_to_me"):
            saved_msg_id = await self._save_detection_to_me(client, user_id, detection, source_peer)
            if saved_msg_id is not None:
                updates["saved_to_me"] = 1
                updates["saved_me_message_id"] = saved_msg_id

        if rule.get("auto_download") and not detection.get("auto_downloaded"):
            dl_path = detection.get("download_url") or ""
            full_dl_url = f"http://{PROXY_HOST}:{PROXY_PORT}{dl_path}"
            try:
                mgr, ok = await auto_send(full_dl_url)
                if ok:
                    updates["auto_downloaded"] = 1
                    updates["manager_used"] = mgr
            except Exception as e:
                logger.warning(f"SeriesTracker auto_download error for {detection['id']}: {e}")

        if updates:
            updates["updated_at"] = time.time()
            cols = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [detection["id"]]
            async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
                db.row_factory = sqlite3.Row
                await db.execute(f"UPDATE tracked_episode_releases SET {cols} WHERE id = ?;", tuple(vals))
                await db.commit()
                cur = await db.execute("SELECT * FROM tracked_episode_releases WHERE id = ?;", (detection["id"],))
                detection = self._row_to_detection(await cur.fetchone())

        if rule.get("auto_notify"):
            prefix = "Quality Upgrade" if is_upgrade else "New Episode"
            prev_q = detection.get("previous_quality_label")
            q_desc = f"{prev_q} -> {detection['quality_label']}" if (is_upgrade and prev_q) else detection["quality_label"]
            notif_title = f"{prefix}: {rule['title']} {detection['episode_label']}"
            notif_body = f"{q_desc} | {detection['clean_name']}"
            send_desktop_notification(
                notif_title,
                notif_body,
                category="download",
                dedup_key=f"series_{detection['id']}_{detection['quality_score']}",
            )
            await self._emit_state_update(
                "series_tracker:episode_upgraded" if is_upgrade else "series_tracker:episode_detected",
                {
                    "detection": detection,
                    "rule": rule,
                    "is_upgrade": is_upgrade,
                    "title": notif_title,
                    "message": notif_body,
                },
                user_id,
            )

        return detection

    async def _save_detection_to_me(
        self,
        client: Any,
        user_id: str,
        detection: Dict[str, Any],
        source_peer: Any = None,
    ) -> Optional[int]:
        """Forward a matched episode release message cleanly to Saved Messages ('me')."""
        my_id = await self._get_my_id(client, user_id)
        cid_str = str(detection["chat_id"])
        canon, _ = canonicalize_chat_id(cid_str, my_id=my_id)
        if canon == "me" or (my_id is not None and cid_str == str(my_id)):
            return None

        try:
            peer = source_peer or await resolve_telegram_entity(client, cid_str)
            res = await client.forward_messages("me", int(detection["message_id"]), peer)
            fwd_msg = res[0] if isinstance(res, list) and res else res
            fwd_id = int(getattr(fwd_msg, "id", 0) or 0)
            if fwd_id:
                user_fwd = self._our_forwarded_me_ids_by_user.setdefault(user_id, set())
                user_fwd.add(fwd_id)
                if len(user_fwd) > 1000:
                    user_fwd.clear()
                if user_id == "default":
                    self._our_forwarded_me_ids.add(fwd_id)
                    if len(self._our_forwarded_me_ids) > 1000:
                        self._our_forwarded_me_ids.clear()
                return fwd_id
        except Exception as e:
            logger.warning(f"Failed saving episode {detection['episode_label']} to Saved Messages: {e}")
        return None

    async def trigger_detection_action(
        self,
        detection_id: str,
        action: str,
        user_id: str = "default",
        client: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Execute a manual action ('save_me', 'download', 'watched') on an existing detection."""
        async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
            db.row_factory = sqlite3.Row
            cur = await db.execute(
                "SELECT * FROM tracked_episode_releases WHERE id = ? AND user_id = ? LIMIT 1;",
                (detection_id, user_id),
            )
            row = await cur.fetchone()
            if not row:
                return None
            det = self._row_to_detection(row)

        if action == "watched":
            return await self.mark_detection_watched(detection_id, user_id=user_id)

        active_client = client or self._clients.get(user_id)
        now = time.time()
        updates: Dict[str, Any] = {}

        if action == "save_me":
            if not active_client:
                raise RuntimeError("Telegram client is not connected.")
            saved_id = await self._save_detection_to_me(active_client, user_id, det)
            updates["saved_to_me"] = 1
            if saved_id:
                updates["saved_me_message_id"] = saved_id
        elif action == "download":
            full_dl_url = f"http://{PROXY_HOST}:{PROXY_PORT}{det['download_url']}"
            mgr, ok = await auto_send(full_dl_url)
            if not ok:
                raise RuntimeError("No local download manager detected or launch failed.")
            updates["auto_downloaded"] = 1
            updates["manager_used"] = mgr
        else:
            raise ValueError(f"Unsupported action: {action}")

        if updates:
            updates["updated_at"] = now
            cols = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [detection_id]
            async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
                db.row_factory = sqlite3.Row
                await db.execute(f"UPDATE tracked_episode_releases SET {cols} WHERE id = ?;", tuple(vals))
                await db.commit()
                cur = await db.execute("SELECT * FROM tracked_episode_releases WHERE id = ?;", (detection_id,))
                det = self._row_to_detection(await cur.fetchone())

        await self._emit_state_update("series_tracker:rules_updated", {"detection": det}, user_id)
        return det

    # ────────────────────────────────────────────────────────
    #  Periodic & Manual Telegram Channel/Chat Scanning
    # ────────────────────────────────────────────────────────

    async def _scanner_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.scan_interval_secs)
                for uid, client in list(self._clients.items()):
                    if not client:
                        continue
                    try:
                        if await client.is_user_authorized():
                            await self.scan_now(user_id=uid, client=client)
                    except Exception as exc:
                        logger.debug(f"Periodic series scan skipped for user={uid}: {exc}")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"SeriesTracker periodic loop error: {exc}")

    @staticmethod
    def _extract_peer_id(entity: Any, fallback: Any = None) -> int:
        if entity == "me":
            return int(fallback) if isinstance(fallback, int) else 0
        try:
            return int(utils.get_peer_id(entity))
        except Exception:
            raw_id = getattr(entity, "id", fallback)
            if isinstance(raw_id, int):
                return raw_id
            if isinstance(raw_id, str) and raw_id.lstrip("-").isdigit():
                return int(raw_id)
            return 0

    async def _gather_scan_entities(
        self,
        client: Any,
        rules: List[Dict[str, Any]],
        user_id: str,
    ) -> List[Tuple[Any, int, str, str]]:
        """Collect `(entity, chat_id, title, username)` targets needed by active rules."""
        explicit_targets: List[str] = []
        needs_all_chats = False
        for r in rules:
            chs = r.get("source_channels") or []
            if not chs:
                needs_all_chats = True
            else:
                explicit_targets.extend(chs)

        seen_keys: Set[str] = set()
        results: List[Tuple[Any, int, str, str]] = []
        my_id = await self._get_my_id(client, user_id)

        dialogs = []
        try:
            dialogs = await client.get_dialogs(limit=MAX_SCAN_CHATS_PER_SWEEP) or []
        except Exception as e:
            logger.debug(f"Dialog enumeration error in series scan: {e}")

        # 1. Resolve explicit source channels via dialogs cache first, then Telethon entity RPC
        unresolved: List[str] = []
        for raw in explicit_targets:
            key = str(raw).strip()
            if not key or key.lower() in seen_keys:
                continue
            matched_dialog = None
            key_clean = key.lower().lstrip("@")
            key_digits = key_clean.replace("-100", "").lstrip("-")
            for d in dialogs:
                ent = getattr(d, "entity", None)
                if not ent:
                    continue
                uname = (getattr(ent, "username", "") or "").lower().lstrip("@")
                dcid = self._extract_peer_id(ent, getattr(d, "id", 0))
                dcid_digits = str(dcid).replace("-100", "").lstrip("-")
                if (uname and uname == key_clean) or (key_digits and dcid_digits == key_digits):
                    matched_dialog = (ent, dcid, getattr(d, "name", None) or key, getattr(ent, "username", "") or "")
                    break

            if matched_dialog:
                seen_keys.add(key.lower())
                if matched_dialog[1]:
                    seen_keys.add(str(matched_dialog[1]))
                results.append(matched_dialog)
            else:
                unresolved.append(key)

        for key in unresolved:
            seen_keys.add(key.lower())
            try:
                ent = await resolve_telegram_entity(client, key)
                cid = my_id if ent == "me" and my_id else self._extract_peer_id(ent, key)
                if cid and str(cid) in seen_keys:
                    continue
                if cid:
                    seen_keys.add(str(cid))
                title = "Saved Messages" if ent == "me" else (getattr(ent, "title", None) or getattr(ent, "first_name", None) or key)
                uname = getattr(ent, "username", "") or ""
                results.append((ent, cid or 0, title, uname))
            except Exception as e:
                logger.debug(f"Could not resolve watched source channel {key}: {e}")

        # 2. For broad rules (source_channels=[]), scan remaining recent dialogs
        if needs_all_chats:
            for d in dialogs:
                ent = getattr(d, "entity", None)
                if not ent:
                    continue
                cid = self._extract_peer_id(ent, getattr(d, "id", 0))
                if not cid or (my_id and cid == my_id):
                    continue
                if str(cid) in seen_keys:
                    continue
                seen_keys.add(str(cid))
                title = getattr(d, "name", None) or getattr(ent, "title", None) or str(cid)
                uname = getattr(ent, "username", "") or ""
                results.append((ent, cid, title, uname))

        return results

    async def scan_now(
        self,
        user_id: str = "default",
        rule_id: Optional[str] = None,
        client: Any = None,
        limit_per_chat: int = MAX_SCAN_MSGS_PER_CHAT,
    ) -> Dict[str, Any]:
        """Scan Telegram chats immediately for new/higher-quality episodes."""
        active_client = client or self._clients.get(user_id)
        if not active_client:
            return {"scanned_chats": 0, "matched": 0, "detections": [], "reason": "no_client"}

        rules = [r for r in await self.list_rules(user_id) if r["enabled"]]
        if rule_id:
            rules = [r for r in rules if r["id"] == rule_id]
        if not rules:
            return {"scanned_chats": 0, "matched": 0, "detections": [], "reason": "no_enabled_rules"}

        async with self._scan_lock:
            self.is_scanning = True
            matched_detections: List[Dict[str, Any]] = []
            scanned_chats = 0
            try:
                my_id = await self._get_my_id(active_client, user_id)
                targets = await self._gather_scan_entities(active_client, rules, user_id)
                batch_groups: Dict[Tuple[str, str, int, int, int], List[PendingCandidate]] = {}

                for entity, cid, chat_title, username in targets:
                    relevant_rules = [
                        r for r in rules if self._rule_matches_chat(r, cid, username, my_id=my_id)
                    ]
                    if not relevant_rules:
                        continue
                    scanned_chats += 1
                    try:
                        messages = await active_client.get_messages(entity, limit=limit_per_chat)
                    except errors.FloodWaitError as fw:
                        logger.warning(f"SeriesTracker FloodWait ({fw.seconds}s) during scan.")
                        break
                    except Exception as e:
                        logger.debug(f"SeriesTracker get_messages failed for {chat_title}: {e}")
                        continue

                    user_fwd = (
                        self._our_forwarded_me_ids
                        if user_id == "default"
                        else self._our_forwarded_me_ids_by_user.get(user_id, set())
                    )
                    for msg in messages or []:
                        if getattr(msg, "id", None) in user_fwd:
                            continue
                        is_vid, fname, size, w, h = _is_video_message(msg)
                        if not is_vid:
                            continue
                        parsed = parse_episode_release(fname, file_size=size, video_width=w, video_height=h)
                        if not parsed.is_series:
                            continue
                        posted_at = (
                            msg.date.timestamp()
                            if getattr(msg, "date", None) and hasattr(msg.date, "timestamp")
                            else time.time()
                        )

                        for rule in relevant_rules:
                            eval_res = self._evaluate_candidate_against_rule(rule, parsed)
                            if not eval_res:
                                continue
                            eff_season, ep_start, ep_end, _, ep_label = eval_res
                            adj_parsed = ParsedRelease(
                                **{
                                    **parsed.__dict__,
                                    "season": eff_season,
                                    "episode_label": ep_label,
                                }
                            )
                            gk = (user_id, rule["id"], eff_season, ep_start, ep_end)
                            batch_groups.setdefault(gk, []).append(
                                PendingCandidate(
                                    rule_id=rule["id"],
                                    user_id=user_id,
                                    chat_id=cid,
                                    chat_title=chat_title,
                                    message_id=int(msg.id),
                                    parsed=adj_parsed,
                                    posted_at=posted_at,
                                    message=msg,
                                    client=active_client,
                                    source_peer=entity,
                                )
                            )

                    await asyncio.sleep(0.02)

                # Flush each episode batch immediately so top quality across the entire scan wins once
                for gk, cands in batch_groups.items():
                    self._pending_groups.setdefault(gk, []).extend(cands)
                    timer = self._pending_timers.pop(gk, None)
                    if timer:
                        timer.cancel()
                    det = await self._flush_episode_group(gk)
                    if det:
                        matched_detections.append(det)

                now = time.time()
                self.last_sweep_at = now
                async with aiosqlite.connect(str(self.db_path), timeout=10.0) as db:
                    for r in rules:
                        await db.execute(
                            "UPDATE tracked_series SET last_scanned_at = ? WHERE id = ?;",
                            (now, r["id"]),
                        )
                    await db.commit()
            finally:
                self.is_scanning = False

        await self._emit_state_update(
            "series_tracker:scan_complete",
            {
                "scanned_chats": scanned_chats,
                "matched": len(matched_detections),
                "last_sweep_at": self.last_sweep_at,
            },
            user_id,
        )
        return {
            "scanned_chats": scanned_chats,
            "matched": len(matched_detections),
            "detections": matched_detections,
            "last_sweep_at": self.last_sweep_at,
        }

    async def _emit_state_update(self, event: str, payload: Dict[str, Any], user_id: str) -> None:
        try:
            from app.socket_handlers import emit_scoped_event

            scoped_uid = None if user_id == "default" else user_id
            await emit_scoped_event(event, payload, user_id=scoped_uid)
        except Exception as exc:
            logger.debug(f"Socket emit skipped ({event}): {exc}")

    def get_status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._handlers) or (self._scanner_task is not None and not self._scanner_task.done()),
            "attached_clients": len(self._handlers),
            "scan_interval_secs": self.scan_interval_secs,
            "is_scanning": self.is_scanning,
            "last_sweep_at": self.last_sweep_at,
            "pending_quality_groups": len(self._pending_groups),
        }


series_tracker = SeriesTrackerService()
