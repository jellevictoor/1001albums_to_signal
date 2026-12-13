#!/usr/bin/env python3
import argparse
import base64
import sys
import time

import requests

import config
import journal
from database import Database, Vote
from signal_client import escape_styled, send_group_message, sent_timestamp


def open_database():
    """Composition root for persistence; migrates the pre-database JSON state on first use."""
    db = Database(config.DB_FILE)
    db.import_legacy_state(config.LEGACY_STATE_FILE)
    return db


def fetch_group_data():
    """Fetch full group data from 1001albumsgenerator API."""
    response = journal.request("GET", config.ALBUMS_API_URL, timeout=30)
    response.raise_for_status()
    return response.json()


API_DELAY = 21  # Seconds between history fetches (rate limit: 3 req/60s)


def fetch_history(member):
    """A member's albums so far, each with their vote; the current album is not in it yet."""
    response = journal.request("GET", f"{config.PROJECTS_API_URL}/{member}", timeout=60)
    response.raise_for_status()
    return response.json()["history"]


def import_history(db, member, history, source):
    """Album facts incl. the 1001albums rating, and the member's vote on each."""
    for entry in history:
        album = entry["album"]
        db.catalogue_album(album, generated_at=entry.get("generatedAt"), global_rating=entry.get("globalRating"))
        db.record_votes(album["uuid"], [Vote.from_api(member, entry.get("rating"), entry.get("review"))], source=source)


def refresh_histories(db, members):
    """Every member's votes as they stand now; returns the album that opened for rating this morning."""
    newest = None
    for member in members:
        time.sleep(API_DELAY)
        try:
            history = fetch_history(member)
        except requests.RequestException as e:
            print(f"Could not refresh the history of {member}: {e}")
            continue
        import_history(db, member, history, source="history")
        newest = max([newest, *history], key=lambda entry: (entry or {}).get("generatedAt") or "")
    return newest["album"]["uuid"] if newest else None


def download_image(url):
    """Download image and return as base64 string."""
    response = journal.request("GET", url, timeout=30)
    response.raise_for_status()
    return base64.b64encode(response.content).decode("utf-8")


# Style words that read as one word with their hyphen ("Lo-Fi", "Hip-Hop", "Post-Punk")
HYPHENATED_PREFIXES = {"lo", "hip", "trip", "post", "neo", "proto", "singer", "j", "k"}

ACRONYM_STYLES = {"idm", "edm", "ebm"}

STREAMING_LINKS = [
    ("🟢", "spotifyId", "https://open.spotify.com/album/{}"),
    ("🍎", "appleMusicId", "https://music.apple.com/album/{}"),
    ("🎵", "deezerId", "https://deezer.com/album/{}"),
    ("🔴", "youtubeMusicId", "https://music.youtube.com/playlist?list={}"),
]


def _style_name(slug):
    if slug in ACRONYM_STYLES:
        return slug.upper()
    words = slug.split("-")
    if len(words) == 2 and words[0] in HYPHENATED_PREFIXES:
        return "-".join(w.capitalize() for w in words)
    return " ".join(w.capitalize() for w in words)


def styles_label(album):
    """The album's finer styles, or its broad genres when it has none."""
    return ", ".join(_style_name(s) for s in album.get("styles") or album.get("genres") or [])


def format_message(album, album_number, total_albums, behind):
    """The album of the day post; `behind` names who still has open albums to rate."""
    year = (album.get("releaseDate") or "")[:4]
    title = escape_styled(f"{album.get('artist', 'Unknown Artist')} – {album.get('name', 'Unknown Album')}")
    lines = [
        f"**{title}** ({year})" if year else f"**{title}**",
        f"{escape_styled(styles_label(album))} · #{album_number}/{total_albums}",
        "",
    ]
    lines += [f"{icon} {url.format(album[key])}" for icon, key, url in STREAMING_LINKS if album.get(key)]
    if behind:
        ordered = sorted(behind, key=lambda o: (o.count, o.member))
        lines += ["", "Still to rate: " + " · ".join(f"{escape_styled(o.member)} ({o.count})" for o in ordered)]
    return "\n".join(lines)


def format_milestone_message(group_data):
    """Format a milestone summary message from group stats."""
    count = group_data.get("numberOfGeneratedAlbums", 0)
    avg_rating = group_data.get("averageRating")
    total_votes = group_data.get("totalVotes", 0)
    members = group_data.get("members", [])

    lines = [
        f"🏆 Milestone: {count} Albums!",
        "",
    ]

    if avg_rating is not None:
        lines.append(f"Average rating: {avg_rating:.1f}/5.0")
    lines.append(f"Total votes: {total_votes} by {len(members)} members")
    if count > 0:
        lines.append(f"Votes per album: {total_votes / count:.1f}")
    lines.append("")

    top = group_data.get("highestRatedAlbums", [])[:5]
    if top:
        lines.append("⬆️ Top rated:")
        for album in top:
            rating = album.get("averageRating", 0)
            lines.append(f"  {rating:.1f} - {album.get('artist', '?')} - {album.get('name', '?')}")
        lines.append("")

    bottom = group_data.get("lowestRatedAlbums", [])[:5]
    if bottom:
        lines.append("⬇️ Bottom rated:")
        for album in bottom:
            rating = album.get("averageRating", 0)
            lines.append(f"  {rating:.1f} - {album.get('artist', '?')} - {album.get('name', '?')}")
        lines.append("")

    fav_genres = group_data.get("favoriteGenres", [])
    worst_genres = group_data.get("worstGenres", [])
    if fav_genres or worst_genres:
        lines.append("🎶 Genres:")
        for g in fav_genres:
            lines.append(f"  ❤️ {g.get('genre', '?')} ({g.get('rating', 0):.1f}, {g.get('numberOfAlbums', 0)} albums)")
        for g in worst_genres:
            lines.append(f"  💔 {g.get('genre', '?')} ({g.get('rating', 0):.1f}, {g.get('numberOfAlbums', 0)} albums)")
        lines.append("")

    by_decade = group_data.get("ratingByDecade", [])
    if by_decade:
        by_decade_sorted = sorted(by_decade, key=lambda d: d.get("rating", 0), reverse=True)
        lines.append("📅 Decades:")
        for d in by_decade_sorted:
            lines.append(f"  {d.get('decade', '?')}s: {d.get('rating', 0):.1f} ({d.get('numberOfAlbums', 0)} albums)")

    return "\n".join(lines)


def main(db):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Print messages instead of sending to Signal")
    parser.add_argument("--force-milestone", action="store_true", help="Force milestone message regardless of album count")
    args = parser.parse_args()

    print("Fetching album from 1001albumsgenerator...")

    for attempt in range(3):
        try:
            group_data = fetch_group_data()
            break
        except requests.RequestException as e:
            print(f"Attempt {attempt + 1} failed: {e}")
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
            else:
                print("Failed to fetch album after 3 attempts")
                sys.exit(1)

    album = group_data.get("currentAlbum")
    if album is None:
        print("No current album (project may be paused or finished)")
        sys.exit(0)

    print(f"Album: {album.get('name')} by {album.get('artist')}")

    # Track this album so the ratings checker can pick it up later
    db.track_album(album)
    print(f"Tracking album for ratings: {album.get('artist')} - {album.get('name')}")

    members = [m["name"] for m in group_data.get("members", [])]
    # Members rate an album the day after it was posted, so the one that opened this morning is not due yet
    just_opened = refresh_histories(db, members)
    behind = db.open_votes(members, excluding=[just_opened] if just_opened else [])

    album_count = group_data.get("numberOfGeneratedAlbums", 0)
    total_albums = group_data.get("totalAlbums", 1001)
    message = format_message(album, album_count + 1, total_albums, behind=behind)

    # Try to download cover image
    image_base64 = None
    images = album.get("images", [])
    if images:
        # Get largest image
        image_url = max(images, key=lambda x: x.get("width", 0)).get("url")
        if image_url:
            try:
                print(f"Downloading cover image...")
                image_base64 = download_image(image_url)
            except requests.RequestException as e:
                print(f"Failed to download image: {e}, sending text-only")

    if args.dry_run:
        print("\n--- DRY RUN (not sending to Signal) ---")
        print(message)
        print(f"\n[Image: {'yes' if image_base64 else 'no'}]")
        print(f"Album count: {album_count}")
        if args.force_milestone or (album_count > 0 and album_count % 25 == 0):
            print("\n--- MILESTONE MESSAGE ---")
            print(format_milestone_message(group_data))
        return

    print("Sending to Signal...")
    try:
        result = send_group_message(message, image_base64, styled=True)
        print("Message sent successfully!")
    except requests.RequestException as e:
        print(f"Failed to send Signal message: {e}")
        if not image_base64:
            sys.exit(1)
        print("Retrying without image...")
        try:
            result = send_group_message(message, styled=True)
            print("Message sent successfully (without image)!")
        except requests.RequestException as e2:
            print(f"Failed to send Signal message without image: {e2}")
            sys.exit(1)
    db.record_album_post(album["uuid"], sent_timestamp(result), message)

    # Check for milestone
    print(f"Album count: {album_count}")
    if album_count > 0 and album_count % 25 == 0:
        print(f"Milestone reached: {album_count} albums! Sending summary...")
        milestone_msg = format_milestone_message(group_data)
        try:
            send_group_message(milestone_msg)
            print("Milestone message sent!")
        except requests.RequestException as e:
            print(f"Failed to send milestone message: {e}")


if __name__ == "__main__":
    database = open_database()
    with journal.recorded_run(database, "album-bot", sys.argv[1:]):
        main(database)
