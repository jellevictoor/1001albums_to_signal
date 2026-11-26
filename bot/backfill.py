"""One-off: load every member's full history into the database.

The API has no rating timestamps, so the votes are recorded as observed now,
with source 'backfill'. Rating checks record timestamped observations from then on.
"""
import sys
import time

import journal
from database import Vote
from main import fetch_group_data, open_database

PROJECTS_API_URL = "https://1001albumsgenerator.com/api/v1/projects"
API_DELAY = 21  # Seconds between requests (rate limit: 3 req/60s)


def import_member_history(db, member, project):
    for entry in project["history"]:
        album = entry["album"]
        db.catalogue_album(album, generated_at=entry.get("generatedAt"), global_rating=entry.get("globalRating"))
        db.record_votes(
            album["uuid"], [Vote.from_api(member, entry.get("rating"), entry.get("review"))], source="backfill"
        )


def main(db):
    members = [m["name"] for m in fetch_group_data()["members"]]
    for member in members:
        time.sleep(API_DELAY)
        response = journal.request("GET", f"{PROJECTS_API_URL}/{member}", timeout=60)
        response.raise_for_status()
        project = response.json()
        import_member_history(db, member, project)
        print(f"{member}: {len(project['history'])} albums")


if __name__ == "__main__":
    database = open_database()
    with journal.recorded_run(database, "backfill", sys.argv[1:]):
        main(database)
