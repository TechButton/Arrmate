"""Helpers for the senior-friendly TV & Movie request experience.

Handles:
- Live 3-step request progress ("Finding It" -> "Downloading" -> "Ready to Watch!")
- Instant auto-download to Sonarr/Radarr with request tracking
- Friendly genre/category browsing definitions
- "Help me remember a title" LLM description lookup
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from ...auth import user_db
from ...auth.notifications import notify_request_submitted
from ...clients.radarr import RadarrClient
from ...clients.sonarr import SonarrClient
from ...clients.tmdb import TMDBClient
from ...config.settings import settings
from ...core.redact import safe_error
from ...llm.factory import create_llm_provider

logger = logging.getLogger(__name__)

# Curated, plain-English browse shelves for the Home page
BROWSE_SHELVES: list[tuple[str, str, str]] = [
    ("holiday_movies", "🎄 Christmas & Holiday", "movie"),
    ("popular_movies", "🎬 Popular Movies", "movie"),
    ("popular_tv", "📺 Popular TV Shows", "tv"),
    ("now_playing", "🍿 New in Theaters", "movie"),
    ("top_rated_movies", "🏆 Classic Movies", "movie"),
    ("top_rated_tv", "⭐ Beloved TV Shows", "tv"),
    ("upcoming", "📅 Coming Soon", "movie"),
]

# Friendly mood/genre pills (id, label, movie_genre_id, tv_genre_id)
FRIENDLY_GENRES: list[tuple[str, str, int, int]] = [
    ("holiday", "🎄 Christmas & Holiday", 0, 0),
    ("comedy", "😄 Comedy", 35, 35),
    ("drama", "🎭 Drama", 18, 18),
    ("mystery", "🕵️ Mystery & Crime", 9648, 80),
    ("western", "🤠 Western", 37, 37),
    ("documentary", "🌍 Documentary", 99, 99),
    ("history", "🏛️ History & War", 36, 10768),
    ("romance", "❤️ Romance", 10749, 18),
    ("family", "👨‍👩‍👧‍👦 Family", 10751, 10751),
    ("action", "💥 Action & Adventure", 28, 10759),
]


def _norm_title(title: str | None) -> str:
    if not title:
        return ""
    return re.sub(r"\s+", " ", title.strip().lower())


def format_friendly_date(iso_str: str | None) -> str:
    """Turn an ISO timestamp into warm plain English ('Today', 'Yesterday', 'Nov 24')."""
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta_days = (now.date() - dt.date()).days
        if delta_days <= 0:
            return "Today"
        if delta_days == 1:
            return "Yesterday"
        if delta_days < 7:
            return f"{delta_days} days ago"
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return iso_str[:10]


async def get_library_lookup() -> dict[str, Any]:
    """Fetch Sonarr & Radarr library maps in parallel (best-effort, never raises)."""
    result: dict[str, Any] = {
        "tv_tmdb_ids": set(),
        "tv_titles": set(),
        "tv_ready_tmdb_ids": set(),
        "tv_ready_titles": set(),
        "tv_episodes": {},  # norm_title -> (file_count, total_count)
        "tv_episodes_by_tmdb": {},  # tmdb_id -> (file_count, total_count)
        "movie_tmdb_ids": set(),
        "movie_titles": set(),
        "movie_ready_tmdb_ids": set(),
        "movie_ready_titles": set(),
    }

    async def _fetch_tv() -> None:
        if not (settings.sonarr_url and settings.sonarr_api_key):
            return
        client = SonarrClient(settings.sonarr_url, settings.sonarr_api_key)
        try:
            series_list = await client.get_all_series()
            for s in series_list:
                tid = s.get("tmdbId")
                nt = _norm_title(s.get("title"))
                stats = s.get("statistics") or {}
                file_count = int(stats.get("episodeFileCount") or 0)
                total_count = int(stats.get("episodeCount") or stats.get("totalEpisodeCount") or 0)
                if tid:
                    result["tv_tmdb_ids"].add(tid)
                    result["tv_episodes_by_tmdb"][tid] = (file_count, total_count)
                    if file_count > 0:
                        result["tv_ready_tmdb_ids"].add(tid)
                if nt:
                    result["tv_titles"].add(nt)
                    result["tv_episodes"][nt] = (file_count, total_count)
                    if file_count > 0:
                        result["tv_ready_titles"].add(nt)
        except Exception as exc:
            logger.debug("Library lookup (Sonarr) skipped: %s", exc)
        finally:
            await client.close()

    async def _fetch_movies() -> None:
        if not (settings.radarr_url and settings.radarr_api_key):
            return
        client = RadarrClient(settings.radarr_url, settings.radarr_api_key)
        try:
            movies = await client.get_all_movies()
            for m in movies:
                tid = m.get("tmdbId")
                nt = _norm_title(m.get("title"))
                has_file = bool(m.get("hasFile"))
                if tid:
                    result["movie_tmdb_ids"].add(tid)
                    if has_file:
                        result["movie_ready_tmdb_ids"].add(tid)
                if nt:
                    result["movie_titles"].add(nt)
                    if has_file:
                        result["movie_ready_titles"].add(nt)
        except Exception as exc:
            logger.debug("Library lookup (Radarr) skipped: %s", exc)
        finally:
            await client.close()

    await asyncio.gather(_fetch_tv(), _fetch_movies())
    return result


async def get_active_queues() -> dict[str, dict[str, dict[str, Any]]]:
    """Fetch active Sonarr & Radarr download queues (best-effort, never raises)."""
    queues: dict[str, dict[str, dict[str, Any]]] = {"tv": {}, "movie": {}}

    async def _fetch_queue(kind: str) -> None:
        if kind == "tv":
            if not (settings.sonarr_url and settings.sonarr_api_key):
                return
            client = SonarrClient(settings.sonarr_url, settings.sonarr_api_key)
        else:
            if not (settings.radarr_url and settings.radarr_api_key):
                return
            client = RadarrClient(settings.radarr_url, settings.radarr_api_key)

        try:
            data = await client.get_queue(page_size=100)
            for rec in data.get("records", []):
                if kind == "tv":
                    title = (rec.get("series") or {}).get("title") or rec.get("title") or ""
                else:
                    title = (rec.get("movie") or {}).get("title") or rec.get("title") or ""
                nt = _norm_title(title)
                if not nt:
                    continue
                size = float(rec.get("size") or 0)
                sizeleft = float(rec.get("sizeleft") or 0)
                pct = int(round(((size - sizeleft) / size) * 100)) if size > 0 else 0
                pct = max(0, min(99, pct))
                existing = queues[kind].get(nt)
                if not existing or pct > existing["pct"]:
                    queues[kind][nt] = {
                        "pct": pct,
                        "timeleft": rec.get("timeleft") or "",
                        "status": rec.get("status") or "downloading",
                    }
        except Exception as exc:
            logger.debug("Queue lookup (%s) skipped: %s", kind, exc)
        finally:
            await client.close()

    await asyncio.gather(_fetch_queue("tv"), _fetch_queue("movie"))
    return queues


async def enrich_requests_with_live_status(requests_list: list[dict]) -> list[dict]:
    """Attach plain-English 3-step live progress to each request dict."""
    if not requests_list:
        return []

    has_media_requests = any(r.get("request_type") == "media" for r in requests_list)
    if has_media_requests:
        lib, queues = await asyncio.gather(get_library_lookup(), get_active_queues())
    else:
        lib, queues = {}, {"tv": {}, "movie": {}}

    enriched: list[dict] = []
    for raw in requests_list:
        req = dict(raw)
        req["friendly_date"] = format_friendly_date(req.get("created_at"))
        req["progress_pct"] = None
        req["episode_info"] = ""

        # Help / Problem Reports have their own calm status language
        if req.get("request_type") == "issue":
            status = req.get("status", "pending")
            if status == "completed":
                req["stage"] = 3
                req["stage_label"] = "Answered / Fixed"
                req["stage_hint"] = "Your family admin marked this as taken care of."
            elif status == "rejected":
                req["stage"] = 0
                req["stage_label"] = "Closed"
                req["stage_hint"] = req.get("resolver_notes") or "This report was closed."
            else:
                req["stage"] = 1
                req["stage_label"] = "Sent for Help"
                req["stage_hint"] = "Your family admin has been notified and will take a look."
            enriched.append(req)
            continue

        # Media requests (Movies & TV Shows)
        status = req.get("status", "pending")
        mtype = (req.get("media_type") or "").lower()
        nt = _norm_title(req.get("title"))
        tid = req.get("tmdb_id")

        if status == "rejected":
            req["stage"] = 0
            req["stage_label"] = "Unable to Get"
            req["stage_hint"] = (
                req.get("resolver_notes")
                or "We weren't able to get this one right now."
            )
            enriched.append(req)
            continue

        # Check live readiness in Sonarr/Radarr
        is_ready = status == "completed" or bool(req.get("notified_imported"))
        if not is_ready and lib:
            if mtype == "movie":
                is_ready = (tid in lib["movie_ready_tmdb_ids"] if tid else False) or (
                    nt in lib["movie_ready_titles"]
                )
            elif mtype == "tv":
                is_ready = (tid in lib["tv_ready_tmdb_ids"] if tid else False) or (
                    nt in lib["tv_ready_titles"]
                )
            else:
                is_ready = (
                    nt in lib["movie_ready_titles"] or nt in lib["tv_ready_titles"]
                )

            if is_ready and status == "pending":
                try:
                    user_db.mark_request_imported(req["id"])
                    req["status"] = "completed"
                except Exception:
                    pass

        # TV episode count info if available
        if mtype == "tv" and lib:
            ep_tuple = (
                lib["tv_episodes_by_tmdb"].get(tid) if tid else None
            ) or lib["tv_episodes"].get(nt)
            if ep_tuple and ep_tuple[0] > 0:
                if ep_tuple[1] > 0:
                    req["episode_info"] = f"{ep_tuple[0]} of {ep_tuple[1]} episodes ready"
                else:
                    req["episode_info"] = f"{ep_tuple[0]} episodes ready"

        # Check live download queue
        q_info = None
        if mtype == "movie":
            q_info = queues["movie"].get(nt)
        elif mtype == "tv":
            q_info = queues["tv"].get(nt)
        else:
            q_info = queues["movie"].get(nt) or queues["tv"].get(nt)

        if is_ready and not q_info:
            req["stage"] = 3
            req["stage_label"] = "Ready to Watch!"
            req["stage_hint"] = "Open Plex on your TV to start watching."
        elif q_info:
            req["stage"] = 2
            req["progress_pct"] = q_info["pct"]
            req["stage_label"] = (
                f"Downloading ({q_info['pct']}%)" if q_info["pct"] > 0 else "Downloading Now"
            )
            req["stage_hint"] = "We found it and it's downloading to your TV right now."
        elif is_ready:
            # TV show with some episodes ready and more downloading
            req["stage"] = 3
            req["stage_label"] = "Ready to Watch!"
            req["stage_hint"] = "Episodes are ready on your TV (more are still downloading)."
        elif req.get("notified_queued"):
            req["stage"] = 2
            req["stage_label"] = "Downloading Now"
            req["stage_hint"] = "Your download has started — it will be ready soon!"
        else:
            req["stage"] = 1
            req["stage_label"] = "Finding It For You"
            req["stage_hint"] = (
                "We're searching for a great copy right now. Usually takes 10–30 minutes."
            )

        enriched.append(req)

    return enriched


def get_user_requested_titles(user_id: str | None) -> set[str]:
    """Return normalized titles of a user's open (non-rejected) requests."""
    if not user_id:
        return set()
    try:
        reqs = user_db.list_requests(user_id=user_id)
        return {
            _norm_title(r["title"])
            for r in reqs
            if r.get("status") != "rejected" and r.get("request_type") == "media"
        }
    except Exception:
        return set()


async def auto_request_media(
    *,
    title: str,
    media_type: str,
    user: dict | None,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    poster_url: str = "",
    year: str = "",
) -> dict[str, Any]:
    """Immediately add a movie or TV show to Radarr/Sonarr and record the request.

    No admin approval wait — older users get instant, warm feedback.
    """
    mtype = "tv" if media_type in ("tv", "series", "show") else "movie"
    clean_title = title.strip()
    if not clean_title:
        return {
            "ok": False,
            "already_in_library": False,
            "title": clean_title,
            "message": "Please choose a movie or TV show first.",
        }

    added_title = clean_title
    already_in_library = False
    service_error: str | None = None

    try:
        if mtype == "movie":
            if not (settings.radarr_url and settings.radarr_api_key):
                service_error = "Movie downloads aren't connected yet."
            else:
                radarr = RadarrClient(settings.radarr_url, settings.radarr_api_key)
                try:
                    profiles = await radarr.get_quality_profiles()
                    root_folders = await radarr.get_root_folders()
                    if not profiles or not root_folders:
                        service_error = "Movie storage isn't set up yet."
                    else:
                        resolved_tmdb = tmdb_id
                        if not resolved_tmdb:
                            found = await radarr.search(clean_title)
                            if found:
                                resolved_tmdb = found[0].get("tmdbId")
                                added_title = found[0].get("title") or clean_title
                                if not year and found[0].get("year"):
                                    year = str(found[0]["year"])
                        if not resolved_tmdb:
                            service_error = (
                                f"We couldn't find '{clean_title}' in the movie catalog."
                            )
                        else:
                            added = await radarr.add_movie(
                                tmdb_id=int(resolved_tmdb),
                                title=added_title,
                                quality_profile_id=profiles[0]["id"],
                                root_folder_path=root_folders[0]["path"],
                            )
                            added_title = added.get("title") or added_title
                            tmdb_id = int(resolved_tmdb)
                finally:
                    await radarr.close()
        else:
            if not (settings.sonarr_url and settings.sonarr_api_key):
                service_error = "TV show downloads aren't connected yet."
            else:
                sonarr = SonarrClient(settings.sonarr_url, settings.sonarr_api_key)
                try:
                    profiles = await sonarr.get_quality_profiles()
                    root_folders = await sonarr.get_root_folders()
                    if not profiles or not root_folders:
                        service_error = "TV show storage isn't set up yet."
                    else:
                        resolved_tvdb = tvdb_id
                        if not resolved_tvdb and tmdb_id and settings.tmdb_api_key:
                            tmdb = TMDBClient(settings.tmdb_api_key)
                            try:
                                ext = await tmdb.get_external_ids(int(tmdb_id), "tv")
                                resolved_tvdb = ext.get("tvdb_id")
                            except Exception:
                                resolved_tvdb = None
                            finally:
                                await tmdb.close()

                        lookup_item = None
                        if resolved_tvdb:
                            lookup = await sonarr.search(f"tvdb:{resolved_tvdb}")
                            if lookup:
                                lookup_item = lookup[0]
                        if not lookup_item:
                            lookup = await sonarr.search(clean_title)
                            if lookup:
                                first = lookup[0]
                                if first.get("tvdbId"):
                                    full = await sonarr.search(f"tvdb:{first['tvdbId']}")
                                    lookup_item = full[0] if full else first
                                else:
                                    lookup_item = first

                        if not lookup_item:
                            service_error = (
                                f"We couldn't find '{clean_title}' in the TV show catalog."
                            )
                        else:
                            added = await sonarr.add_series_from_lookup(
                                lookup_result=lookup_item,
                                quality_profile_id=profiles[0]["id"],
                                root_folder_path=root_folders[0]["path"],
                            )
                            added_title = (
                                added.get("title")
                                or lookup_item.get("title")
                                or added_title
                            )
                            if not year and lookup_item.get("year"):
                                year = str(lookup_item["year"])
                finally:
                    await sonarr.close()

    except Exception as exc:
        detail = safe_error(exc)
        if hasattr(exc, "response"):
            try:
                body = exc.response.json()
                if isinstance(body, list) and body:
                    detail = body[0].get("errorMessage") or body[0].get("message") or detail
                elif isinstance(body, dict):
                    detail = body.get("message") or body.get("errorMessage") or detail
            except Exception:
                pass

        if "already" in detail.lower() or "exists" in detail.lower():
            already_in_library = True
        else:
            logger.warning("Auto-request failed for '%s' (%s): %s", clean_title, mtype, detail)
            service_error = (
                "We couldn't start the download right now. Please try again in a minute."
            )

    if service_error and not already_in_library:
        return {
            "ok": False,
            "already_in_library": False,
            "title": added_title,
            "message": service_error,
        }

    # Record in media_requests so the user can track live progress on "My Requests"
    if user and user.get("user_id") and not already_in_library:
        try:
            existing = user_db.find_active_request(user["user_id"], added_title, mtype)
            if not existing:
                req = user_db.create_request(
                    request_type="media",
                    user_id=user["user_id"],
                    title=added_title,
                    details="",
                    media_type=mtype,
                    poster_url=poster_url,
                    year=str(year or ""),
                    tmdb_id=tmdb_id,
                )
                try:
                    notify_request_submitted(req, settings)
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("Failed to log request record for '%s': %s", added_title, exc)

    if already_in_library:
        return {
            "ok": True,
            "already_in_library": True,
            "title": added_title,
            "message": f"Good news! '{added_title}' is already on your TV or being downloaded.",
        }

    return {
        "ok": True,
        "already_in_library": False,
        "title": added_title,
        "message": f"Got it! We're getting '{added_title}' for you right now.",
    }


async def describe_to_suggestions(description: str) -> tuple[list[dict[str, str]], str | None]:
    """Use the configured LLM to suggest up to 5 real movies/TV shows from a vague description."""
    text = (description or "").strip()
    if not text:
        return [], "Please type or speak a short description first."

    prompt = (
        "You are helping an older adult who cannot remember the exact title "
        "of a movie or TV show.\n"
        f'They described it as: "{text}"\n\n'
        "Return ONLY a valid JSON array of up to 5 likely real movies or TV shows "
        "that match this description.\n"
        "Each item MUST have these exact string keys:\n"
        '  "title": exact official title,\n'
        '  "year": 4-digit release year (or "" if unsure),\n'
        '  "media_type": either "movie" or "tv",\n'
        '  "reason": one warm, plain-English sentence explaining why this matches.\n'
        "Do not include any text outside the JSON array."
    )

    provider = None
    try:
        provider = create_llm_provider()
        raw = await asyncio.wait_for(provider.generate_response(prompt), timeout=25)
    except Exception as exc:
        logger.warning("Describe helper unavailable: %s", safe_error(exc))
        return [], (
            "Our title-guessing helper isn't available right now. "
            "Try typing an actor's name or a couple words in the main search box above!"
        )
    finally:
        if provider:
            try:
                await provider.close()
            except Exception:
                pass

    # Extract JSON array cleanly even if the model wraps it in markdown fences
    cleaned = (raw or "").strip()
    match = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if not match:
        return [], (
            "We couldn't quite match that description. "
            "Try adding an actor's name or what happens in the story."
        )

    try:
        parsed = json.loads(match.group(0))
    except Exception:
        return [], (
            "We couldn't quite match that description. "
            "Try describing it in a slightly different way."
        )

    suggestions: list[dict[str, str]] = []
    seen: set[str] = set()
    if isinstance(parsed, list):
        for item in parsed[:5]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            key = title.lower()
            if key in seen:
                continue
            seen.add(key)
            mtype = str(item.get("media_type") or "movie").lower()
            if mtype not in ("movie", "tv"):
                mtype = "tv" if "tv" in mtype or "show" in mtype or "series" in mtype else "movie"
            suggestions.append(
                {
                    "title": title,
                    "year": str(item.get("year") or "").strip()[:4],
                    "media_type": mtype,
                    "reason": str(item.get("reason") or "").strip(),
                }
            )

    if not suggestions:
        return [], (
            "We couldn't find any matches for that description. "
            "Try adding an actor's name or decade!"
        )
    return suggestions, None
