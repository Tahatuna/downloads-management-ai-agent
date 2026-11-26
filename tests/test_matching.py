import pytest

from musicdl import matching


def test_parse_list_strips_bullets_comments_and_repeats():
    text = """
    # my list
    1. Barış Manço - Gülpembe
    - Sezen Aksu – Firuze
    * baris manco gulpembe
    https://soundcloud.com/a/b

    """
    queries, rejected = matching.parse_list(text)
    assert queries == ["Barış Manço - Gülpembe", "Sezen Aksu – Firuze", "https://soundcloud.com/a/b"]
    assert rejected == 0


def test_parse_list_rejects_overlong_and_punctuation_only_lines():
    queries, rejected = matching.parse_list("x" * 400 + "\n!!!\nok song")
    assert queries == ["ok song"] and rejected == 2


def test_query_key_ignores_case_accents_and_turkish_dotless_i():
    assert matching.query_key("BARIŞ MANÇO – Gülpembe!") == matching.query_key("baris manco gulpembe")


def test_pick_prefers_studio_version_over_live_cover_and_long_mix():
    entries = [
        {"title": "Song X (Live at Wembley)", "duration": 250, "channel": "Fan"},
        {"title": "Song X - 1 hour loop", "duration": 3600, "channel": "Loops"},
        {"title": "Song X cover", "duration": 200, "channel": "Someone"},
        {"title": "Song X", "duration": 210, "channel": "Artist A - Topic"},
    ]
    assert matching.pick(entries, "Artist A - Song X")["channel"] == "Artist A - Topic"


def test_pick_keeps_live_when_the_user_asked_for_it():
    entries = [{"title": "Song X", "duration": 200}, {"title": "Song X live", "duration": 260}]
    assert matching.pick(entries, "Song X live")["title"] == "Song X live"


def test_pick_returns_none_when_nothing_fits():
    assert matching.pick([{"title": "mix", "duration": 5000}], "mix") is None


def test_display_name_uses_users_line_or_metadata():
    assert matching.display_name("Tarkan - Şımarık", {"title": "x"}) == "Tarkan - Şımarık"
    assert matching.display_name("simarik", {"channel": "Tarkan - Topic", "track": "Şımarık"}) == "Tarkan - Şımarık"
    assert matching.display_name("https://x.y/z", {"title": "Tarkan - Şımarık (Official)", "uploader": "Tarkan"}) \
        == "Tarkan - Şımarık (Official)"


@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd", "etc passwd"),
    ('a:b*c?"d<e>f|g', "a b c d e f g"),
    ("  Song.mp3  ", "Song"),
    ("..hidden..", "hidden"),
])
def test_safe_filename_removes_path_and_forbidden_chars(raw, expected):
    assert matching.safe_filename(raw) == expected


def test_safe_filename_rejects_empty():
    with pytest.raises(ValueError):
        matching.safe_filename(" / . ")


def test_video_prefers_the_music_video_over_topic_audio():
    entries = [
        {"title": "Song X", "duration": 210, "channel": "Artist A - Topic"},
        {"title": "Artist A - Song X (Official Music Video)", "duration": 230, "channel": "Artist A"},
    ]
    assert matching.pick(entries, "Artist A - Song X", "audio")["channel"] == "Artist A - Topic"
    assert matching.pick(entries, "Artist A - Song X", "video")["channel"] == "Artist A"


def test_video_format_prefers_h264_so_quicktime_can_play_it(tmp_path):
    from musicdl import downloader
    fmt = downloader._kind_opts("video", tmp_path)["format"]
    assert fmt.split("/")[0].startswith("bv*[height<=1080][vcodec^=avc1]")
