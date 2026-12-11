#!/usr/bin/env python3
"""Check tracked albums and post their ratings summary once every member voted, or voting closed."""
import argparse
import sys
from datetime import UTC, datetime, timedelta

import requests

import config
import journal
from database import Database, Vote
from main import fetch_group_data, open_database
from signal_client import send_group_message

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


def format_ratings_message(album, reviews_data, non_voters=()):
    """Format a ratings summary message; non_voters are listed once voting has closed without them."""
    artist = album.artist
    name = album.name
    reviews = reviews_data.get("reviews", [])

    rated = [r for r in reviews if has_rated(r)]
    avg = sum(r["rating"] for r in rated) / len(rated) if rated else 0

    lines = [
        f"\U0001f4ca Ratings: {artist} - {name}",
        f"Group Rating: {avg:.1f}/5 ({len(rated)} votes)",
        "",
    ]

    for r in reviews:
        if not has_rated(r):
            continue
        rating = r["rating"]
        comment = r.get("review")
        entry = f"  {r.get('projectName', '?')}: {'*' * rating} ({rating})"
        if comment:
            entry += f'\n    "{comment}"'
        lines.append(entry)
    lines.extend(f"  {member}: - not listened" for member in non_voters)

    return "\n".join(lines)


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
        voters = {r.get("projectName") for r in reviews if has_rated(r)}
        non_voters = [m["name"] for m in members if m["name"] not in voters]
        voted_count = member_count - len(non_voters)
        print(f"  {voted_count}/{member_count} members voted")

        if non_voters and not voting_closed(album, datetime.now(UTC)):
            print("  Waiting for the remaining votes")
            continue

        message = format_ratings_message(album, reviews_data, non_voters)
        if non_voters:
            message += f"\n\nVoting closed after {VOTING_WINDOW.days} days ({voted_count}/{member_count} voted)"
        print("  Posting summary.")

        if dry_run:
            print(f"\n--- DRY RUN ---\n{message}\n---\n")
            continue

        try:
            send_group_message(message)
            print(f"  Ratings posted!")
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
