import sys

import pytest

import main
from database import AlbumPost, Database, OpenVotes
from main import format_message, styles_label

PAVEMENT = {
    "artist": "Pavement",
    "name": "Crooked Rain Crooked Rain",
    "releaseDate": "1994",
    "genres": ["rock"],
    "styles": ["alternative-rock", "indie-rock", "lo-fi"],
    "spotifyId": "SPOT",
    "appleMusicId": "APPLE",
    "deezerId": "DEEZ",
    "youtubeMusicId": "YT",
}


def test_album_post_leads_with_the_album_and_links_every_service():
    message = format_message(PAVEMENT, album_number=272, total_albums=1001, behind=[])

    assert message.splitlines() == [
        "**Pavement – Crooked Rain Crooked Rain** (1994)",
        "Alternative Rock, Indie Rock, Lo-Fi · #272/1001",
        "",
        "🟢 https://open.spotify.com/album/SPOT",
        "🍎 https://music.apple.com/album/APPLE",
        "🎵 https://deezer.com/album/DEEZ",
        "🔴 https://music.youtube.com/playlist?list=YT",
    ]


def test_members_behind_on_voting_are_named_least_behind_first():
    message = format_message(
        PAVEMENT, 272, 1001, behind=[OpenVotes("karellefere", 32), OpenVotes("balder", 2)]
    )

    assert message.splitlines()[-2:] == ["", "Still to rate: balder (2) · karellefere (32)"]


def test_services_without_an_id_are_left_out():
    message = format_message(dict(PAVEMENT, deezerId=None, youtubeMusicId=""), 272, 1001, behind=[])

    assert "deezer" not in message
    assert "youtube" not in message


def test_formatting_characters_in_names_are_escaped():
    message = format_message(dict(PAVEMENT, artist="*NSYNC"), 272, 1001, behind=[])

    assert message.startswith("**\\*NSYNC – ")


def test_styles_fall_back_to_genres():
    assert styles_label({"genres": ["rock", "pop"], "styles": []}) == "Rock, Pop"


def test_hyphenated_style_names_keep_their_hyphen():
    assert styles_label({"styles": ["hip-hop", "post-punk", "art-rock", "singer-songwriter"]}) == (
        "Hip-Hop, Post-Punk, Art Rock, Singer-Songwriter"
    )


@pytest.fixture
def posting(monkeypatch, tmp_path):
    """Runs main.main against fakes; records what was sent."""
    posting.db = Database(tmp_path / "bot.db")
    posting.sends = []
    group = {"currentAlbum": dict(PAVEMENT, uuid="pav", images=[]), "numberOfGeneratedAlbums": 271,
             "totalAlbums": 1001, "members": [{"name": "m1"}, {"name": "m2"}]}

    def send_group_message(message, image_base64=None, **options):
        posting.sends.append((message, options))
        return [{"timestamp": "1797016324192"}]

    monkeypatch.setattr(main, "fetch_group_data", lambda: group)
    posting.histories = {"m1": [], "m2": []}
    monkeypatch.setattr(main, "fetch_history", lambda member: posting.histories[member])
    monkeypatch.setattr(main, "API_DELAY", 0)
    monkeypatch.setattr(main, "send_group_message", send_group_message)
    monkeypatch.setattr(sys, "argv", ["main.py"])
    return posting


def test_album_post_is_sent_styled_and_remembered_for_the_ratings_reply(posting):
    main.main(posting.db)

    [(message, options)] = posting.sends
    assert options == {"styled": True}
    assert posting.db.album_post("pav") == AlbumPost(1797016324192, message)


def history_entry(uuid, rating, generated_at):
    return {"album": {"uuid": uuid, "artist": "A", "name": uuid}, "rating": rating, "generatedAt": generated_at}


def test_album_post_names_who_is_behind_over_their_whole_history(posting):
    posting.histories["m1"] = [history_entry("old", 3, "2026-01-01T04:15:00Z"),
                               history_entry("yesterday", None, "2026-12-12T04:15:00Z")]
    posting.histories["m2"] = [history_entry("old", None, "2026-01-01T04:15:00Z"),
                               history_entry("yesterday", None, "2026-12-12T04:15:00Z")]

    main.main(posting.db)

    assert posting.sends[0][0].endswith("Still to rate: m2 (1)")


def test_the_album_that_opened_for_rating_this_morning_is_not_yet_due(posting):
    posting.histories["m1"] = [history_entry("old", 3, "2026-12-11T04:15:00Z"),
                               history_entry("yesterday", None, "2026-12-12T04:15:00Z")]
    posting.histories["m2"] = [history_entry("old", 3, "2026-12-11T04:15:00Z"),
                               history_entry("yesterday", None, "2026-12-12T04:15:00Z")]

    main.main(posting.db)

    assert "Still to rate" not in posting.sends[0][0]


def test_acronym_styles_stay_upper_case():
    assert styles_label({"styles": ["idm", "art-rock"]}) == "IDM, Art Rock"
