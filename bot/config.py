import os

ALBUMS_PROJECT_NAME = os.environ["ALBUMS_PROJECT_NAME"]
SIGNAL_PHONE_NUMBER = os.environ["SIGNAL_PHONE_NUMBER"]
SIGNAL_GROUP_ID = os.environ["SIGNAL_GROUP_ID"]
SIGNAL_API_URL = os.environ.get("SIGNAL_API_URL", "http://signal:8080")

ALBUMS_API_URL = f"https://1001albumsgenerator.com/api/v1/groups/{ALBUMS_PROJECT_NAME}"
PROJECTS_API_URL = "https://1001albumsgenerator.com/api/v1/projects"
SIGNAL_CLI_DATA_DIR = os.environ.get("SIGNAL_CLI_DATA_DIR", "/signal-cli/data")

DB_FILE = os.environ.get("DB_FILE", "/data/bot.db")
# Pre-database state, imported into DB_FILE once
LEGACY_STATE_FILE = os.environ.get("STATE_FILE", "/data/album_state.json")
# Where --dry-run rating checks save the card they would post
PREVIEW_DIR = os.environ.get("PREVIEW_DIR", "/data/previews")
