#!/usr/bin/env python3
"""Check tracked albums and post their ratings summary once every member voted, or voting closed."""
import argparse
import base64
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import requests

import config
import journal
from database import Database, Vote
from main import fetch_group_data, open_database, styles_label
from ratings_card import MemberRating, RatingsCard, render, theme_for
from signal_client import Quote, escape_styled, send_group_message

# Members who stop voting must not hold a summary back forever
VOTING_WINDOW = timedelta(days=30)
# The API allows 3 requests per 60s: one group fetch plus this many album fetches fits without waiting.
ALBUMS_PER_RUN = 2


def fetch_album_reviews(album_uuid):
    """Fetch individual reviews for a specific album."""
    url = f"{config.ALBUMS_API_URL}/albums/{album_uuid}"
    response = journal.request("GET", url, timeout=30)
    response.raise_for_status()
    return response.json()


def has_rated(review):
    """Check if a member has given a numeric rating (did-not-listen doesn't count)."""
    return isinstance(review.get("rating"), (int, float))


def voting_closed(album, now):
    return now - datetime.fromisoformat(album.since) >= VOTING_WINDOW


def download_cover(album):
    """The largest cover image, or None: a card without cover beats no summary."""
    images = album.get("images") or []
    if not images:
        return None
    url = max(images, key=lambda i: i.get("width", 0))["url"]
    try:
        response = journal.request("GET", url, timeout=30)
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"  Cover download failed: {e}")
        return None
    return response.content


def member_ratings(reviews, member_names):
    """Current members' numeric ratings, highest first."""
    rated = [r for r in reviews if has_rated(r) and r.get("projectName") in member_names]
    ratings = [MemberRating(r["projectName"], int(r["rating"]), (r.get("review") or "").strip() or None) for r in rated]
    return sorted(ratings, key=lambda r: -r.rating)


def ratings_card(album, facts, ratings, non_voters, group_data):
    return RatingsCard(
        album=album.name,
        artist=album.artist,
        year=(facts.data.get("releaseDate") or "")[:4],
        styles=styles_label(facts.data),
        cover=download_cover(facts.data),
        group=group_data.get("name", "group"),
        member_count=len(ratings) + len(non_voters),
        ratings=ratings,
        non_voters=non_voters,
        platform_rating=facts.platform_rating,
        voting_closed=bool(non_voters),
    )


def today():
    return date.today()


def save_preview(uuid, png):
    path = Path(config.PREVIEW_DIR) / f"{uuid}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


def check_pending(db: Database, dry_run):
    pending = db.pending_albums()
    if not pending:
        print("No albums pending rating checks.")
        return

    # Least recently checked first, so every pending album gets its turn across runs
    batch = pending[:ALBUMS_PER_RUN]
    print(f"{len(pending)} album(s) pending, checking {len(batch)} this run...")

    # Fetch group data to get member count
    try:
        group_data = fetch_group_data()
    except requests.RequestException as e:
        print(f"Failed to fetch group data: {e}")
        sys.exit(1)

    members = group_data.get("members", [])
    member_count = len(members)
    if member_count == 0:
        print("No members found in group")
        sys.exit(1)

    print(f"Group has {member_count} members; posting when all voted or after {VOTING_WINDOW.days} days")

    for album in batch:
        uuid = album.uuid
        print(f"Checking: {album.artist} - {album.name} ({uuid})")
        if not dry_run:
            db.mark_checked(uuid)

        try:
            reviews_data = fetch_album_reviews(uuid)
        except requests.RequestException as e:
            print(f"  Failed to fetch reviews: {e}")
            continue

        reviews = reviews_data.get("reviews", [])
        db.record_votes(
            uuid,
            [Vote.from_api(r.get("projectName", "?"), r.get("rating"), r.get("review")) for r in reviews],
            source="rating-check",
        )
        member_names = [m["name"] for m in members]
        ratings = member_ratings(reviews, member_names)
        voters = {r.member for r in ratings}
        non_voters = [name for name in member_names if name not in voters]
        print(f"  {len(ratings)}/{member_count} members voted")

        if non_voters and not voting_closed(album, datetime.now(UTC)):
            print("  Waiting for the remaining votes")
            continue

        if not ratings:
            print("  Voting closed without a single rating; nothing to post")
            if not dry_run:
                db.mark_posted(uuid)
            continue

        card = ratings_card(album, db.album_facts(uuid), ratings, non_voters, group_data)
        png = render(card, theme_for(today(), card.cover))
        caption = f"**{card.group_average:.1f}** · {escape_styled(f'{album.artist} – {album.name}')}"
        post = db.album_post(uuid)
        reply_to = Quote(post.timestamp, post.message) if post else None
        print(f"  Posting summary{' as a reply to the album post' if reply_to else ''}.")

        if dry_run:
            print(f"  DRY RUN: {caption}, card saved to {save_preview(uuid, png)}")
            continue

        try:
            send_group_message(
                caption, base64.b64encode(png).decode(), image_type="image/png", styled=True, reply_to=reply_to
            )
            print("  Ratings posted!")
        except requests.RequestException as e:
            print(f"  Failed to send: {e}")
            continue

        db.mark_posted(uuid)


def main(db):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Print messages instead of sending")
    args = parser.parse_args()
    check_pending(db, args.dry_run)


if __name__ == "__main__":
    database = open_database()
    with journal.recorded_run(database, "rating-check", sys.argv[1:]):
        main(database)
