"""Tests for the reworked senior-friendly TV & movie requesting UI and flows."""

from unittest.mock import AsyncMock, MagicMock

from arrmate.auth import user_db
from arrmate.config.settings import settings
from arrmate.interfaces.web import request_helpers


def test_home_page_for_regular_user_hides_manage_menu_and_jargon(client, user_factory, login_as):
    user_factory("grandma", "warm-cookies-1", role="user")
    login_as("grandma", "warm-cookies-1")

    resp = client.get("/web/")
    assert resp.status_code == 200
    body = resp.text

    # Warm greeting, core navigation, comfort controls
    assert "Hi, grandma!" in body
    assert "Find Movies &amp; TV" in body
    assert "My Requests" in body
    assert "What's Ready" in body
    assert "A++" in body
    assert "Don't remember the exact name?" in body

    # Power-user Manage menu and Plex Now Playing strip are NOT shown to regular users
    assert "Power Tools" not in body
    assert 'id="plex-nowplaying"' not in body
    # Pinch-to-zoom is never disabled
    assert "user-scalable=no" not in body


def test_home_page_for_admin_shows_manage_menu(client, user_factory, login_as):
    user_factory("kyle_admin", "super-secret-admin", role="admin")
    login_as("kyle_admin", "super-secret-admin")

    resp = client.get("/web/")
    assert resp.status_code == 200
    body = resp.text

    assert "Manage" in body
    assert "/web/downloads" in body
    assert "/web/settings" in body
    assert "/web/command" in body


def test_login_page_has_show_password_and_text_size_controls(client, user_factory):
    user_factory("grandpa", "secret-pass-1", role="user")

    resp = client.get("/web/login")
    assert resp.status_code == 200
    body = resp.text

    assert "Show password" in body
    assert "A++" in body
    assert "user-scalable=no" not in body


def test_regular_user_can_instant_request_movie_to_radarr(
    client, user_factory, login_as, monkeypatch
):
    """Regular users can immediately request a movie without waiting for admin approval."""
    user = user_factory("mom", "family-movies-1", role="user")
    login_as("mom", "family-movies-1")

    monkeypatch.setattr(settings, "radarr_url", "http://radarr.local:7878")
    monkeypatch.setattr(settings, "radarr_api_key", "fake-radarr-key")

    mock_radarr = MagicMock()
    mock_radarr.get_quality_profiles = AsyncMock(return_value=[{"id": 1, "name": "HD-1080p"}])
    mock_radarr.get_root_folders = AsyncMock(return_value=[{"path": "/movies"}])
    mock_radarr.add_movie = AsyncMock(return_value={"id": 42, "title": "Casablanca"})
    mock_radarr.close = AsyncMock()

    monkeypatch.setattr(request_helpers, "RadarrClient", lambda *a, **kw: mock_radarr)

    resp = client.post(
        "/web/request-media",
        data={
            "title": "Casablanca",
            "media_type": "movie",
            "tmdb_id": "289",
            "year": "1942",
            "poster_url": "https://image.tmdb.org/t/p/w342/casablanca.jpg",
        },
    )
    assert resp.status_code == 200
    assert "Requested! Getting It Now" in resp.text
    assert "Casablanca" in resp.text
    mock_radarr.add_movie.assert_awaited_once()

    # Verify the request was recorded with poster/year/tmdb_id so My Requests tracks it
    reqs = user_db.list_requests(user_id=user["id"])
    assert len(reqs) == 1
    assert reqs[0]["title"] == "Casablanca"
    assert reqs[0]["media_type"] == "movie"
    assert reqs[0]["year"] == "1942"
    assert reqs[0]["tmdb_id"] == 289
    assert reqs[0]["poster_url"] == "https://image.tmdb.org/t/p/w342/casablanca.jpg"


def test_my_requests_shows_live_3_step_progress_stages(
    client, user_factory, login_as, monkeypatch
):
    """My Requests displays Finding It -> Downloading (%) -> Ready to Watch!"""
    user = user_factory("dad", "western-fan-1", role="user")
    login_as("dad", "western-fan-1")

    user_db.create_request("media", user["id"], "Tombstone", media_type="movie", year="1993")
    user_db.create_request("media", user["id"], "Yellowstone", media_type="tv", year="2018")
    user_db.create_request("media", user["id"], "Lonesome Dove", media_type="tv", year="1989")

    async def _fake_library():
        return {
            "tv_tmdb_ids": set(),
            "tv_titles": {"yellowstone", "lonesome dove"},
            "tv_ready_tmdb_ids": set(),
            "tv_ready_titles": {"lonesome dove"},
            "tv_episodes": {"lonesome dove": (4, 4)},
            "tv_episodes_by_tmdb": {},
            "movie_tmdb_ids": set(),
            "movie_titles": set(),
            "movie_ready_tmdb_ids": set(),
            "movie_ready_titles": set(),
        }

    async def _fake_queues():
        return {
            "tv": {"yellowstone": {"pct": 62, "timeleft": "00:05:00", "status": "downloading"}},
            "movie": {},
        }

    monkeypatch.setattr(request_helpers, "get_library_lookup", _fake_library)
    monkeypatch.setattr(request_helpers, "get_active_queues", _fake_queues)

    resp = client.get("/web/requests")
    assert resp.status_code == 200
    body = resp.text

    assert "Tombstone" in body
    assert "Finding It For You" in body
    assert "Yellowstone" in body
    assert "Downloading (62%)" in body
    assert "Lonesome Dove" in body
    assert "Ready to Watch!" in body
    assert "4 of 4 episodes ready" in body


def test_find_search_returns_large_cards_and_annotations(
    client, user_factory, login_as, monkeypatch
):
    user_factory("nana", "mystery-shows-1", role="user")
    login_as("nana", "mystery-shows-1")

    monkeypatch.setattr(settings, "radarr_url", "http://radarr.local:7878")
    monkeypatch.setattr(settings, "radarr_api_key", "fake-key")

    mock_client = MagicMock()
    mock_client.search = AsyncMock(
        return_value=[
            {
                "title": "Knives Out",
                "year": 2019,
                "tmdbId": 546554,
                "overview": "A sharp whodunit mystery with Benoit Blanc.",
                "images": [{"coverType": "poster", "remoteUrl": "https://img/knives.jpg"}],
                "ratings": {"value": 7.9},
            }
        ]
    )
    mock_client.close = AsyncMock()

    from arrmate.interfaces.web import routes

    monkeypatch.setattr(routes, "get_client_for_media_type", lambda kind: mock_client)
    monkeypatch.setattr(
        routes,
        "get_library_lookup",
        AsyncMock(
            return_value={
                "tv_tmdb_ids": set(),
                "tv_titles": set(),
                "tv_ready_tmdb_ids": set(),
                "tv_ready_titles": set(),
                "tv_episodes": {},
                "tv_episodes_by_tmdb": {},
                "movie_tmdb_ids": set(),
                "movie_titles": set(),
                "movie_ready_tmdb_ids": set(),
                "movie_ready_titles": set(),
            }
        ),
    )

    resp = client.get("/web/find/search", params={"query": "Knives Out", "media_type": "movie"})
    assert resp.status_code == 200
    assert "Knives Out" in resp.text
    assert "Request This Movie" in resp.text
    assert "More Info" in resp.text


def test_describe_helper_parses_llm_suggestions(client, user_factory, login_as, monkeypatch):
    user_factory("papa", "classic-films-1", role="user")
    login_as("papa", "classic-films-1")

    fake_provider = MagicMock()
    fake_provider.generate_response = AsyncMock(
        return_value=(
            '[{"title": "Cast Away", "year": "2000", "media_type": "movie", '
            '"reason": "Tom Hanks survives on a desert island with a volleyball named Wilson."}]'
        )
    )
    fake_provider.close = AsyncMock()

    monkeypatch.setattr(request_helpers, "create_llm_provider", lambda: fake_provider)

    resp = client.post(
        "/web/find/describe",
        data={"description": "movie where Tom Hanks is on an island with a volleyball"},
    )
    assert resp.status_code == 200
    assert "Cast Away" in resp.text
    assert "Wilson" in resp.text


def test_help_and_library_pages_render_plain_english(client, user_factory, login_as):
    user_factory("auntie", "easy-reading-1", role="user")
    login_as("auntie", "easy-reading-1")

    help_resp = client.get("/web/help")
    assert help_resp.status_code == 200
    assert "3 easy steps" in help_resp.text
    # Admin reference hidden from regular users
    assert "Admin &amp; Technical Reference" not in help_resp.text

    lib_resp = client.get("/web/library?media_type=movie")
    assert lib_resp.status_code == 200
    assert "What's Ready to Watch" in lib_resp.text


def test_holiday_category_shelf_and_genre_browse(client, user_factory, login_as, monkeypatch):
    user_factory("gramps", "jingle-bells-1", role="user")
    login_as("gramps", "jingle-bells-1")

    monkeypatch.setattr(settings, "tmdb_api_key", "fake-tmdb-key")
    monkeypatch.setattr(settings, "radarr_url", "http://radarr.local:7878")
    monkeypatch.setattr(settings, "radarr_api_key", "fake-key")

    mock_tmdb = MagicMock()
    mock_tmdb.get_holiday_movies = AsyncMock(
        return_value=[
            {
                "id": 771,
                "title": "Home Alone",
                "release_date": "1990-11-16",
                "overview": "Eight-year-old Kevin defends his home on Christmas.",
                "poster_path": "/homealone.jpg",
                "vote_average": 7.5,
            }
        ]
    )
    mock_tmdb.get_holiday_tv = AsyncMock(
        return_value=[
            {
                "id": 999,
                "name": "Holiday Baking Championship",
                "first_air_date": "2014-11-09",
                "overview": "Festive holiday bakers compete.",
                "poster_path": "/baking.jpg",
                "vote_average": 7.9,
            }
        ]
    )
    mock_tmdb.poster_url = lambda path, size="w342": f"https://img{path}" if path else None
    mock_tmdb.close = AsyncMock()

    from arrmate.interfaces.web import routes

    monkeypatch.setattr(routes, "_tmdb_client", lambda: mock_tmdb)
    monkeypatch.setattr(
        routes,
        "get_library_lookup",
        AsyncMock(
            return_value={
                "tv_tmdb_ids": set(),
                "tv_titles": set(),
                "tv_ready_tmdb_ids": set(),
                "tv_ready_titles": set(),
                "tv_episodes": {},
                "tv_episodes_by_tmdb": {},
                "movie_tmdb_ids": set(),
                "movie_titles": set(),
                "movie_ready_tmdb_ids": set(),
                "movie_ready_titles": set(),
            }
        ),
    )

    home = client.get("/web/")
    assert home.status_code == 200
    assert "Christmas &amp; Holiday" in home.text

    shelf = client.get("/web/find/browse", params={"category": "holiday_movies"})
    assert shelf.status_code == 200
    assert "Home Alone" in shelf.text
    assert "Christmas &amp; Holiday Movies" in shelf.text

    tv_holiday = client.get("/web/find/browse", params={"genre": "holiday", "media_type": "tv"})
    assert tv_holiday.status_code == 200
    assert "Holiday Baking Championship" in tv_holiday.text

