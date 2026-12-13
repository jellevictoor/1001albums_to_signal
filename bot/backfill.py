"""One-off: load every member's full history into the database.

The API has no rating timestamps, so the votes are recorded as observed now,
with source 'backfill'. Rating checks record timestamped observations from then on.
"""
import sys
import time

import journal
from main import (
    API_DELAY,
    fetch_group_data,
    fetch_history,
    import_history,
    open_database,
)


def main(db):
    members = [m["name"] for m in fetch_group_data()["members"]]
    for member in members:
        time.sleep(API_DELAY)
        history = fetch_history(member)
        import_history(db, member, history, source="backfill")
        print(f"{member}: {len(history)} albums")


if __name__ == "__main__":
    database = open_database()
    with journal.recorded_run(database, "backfill", sys.argv[1:]):
        main(database)
