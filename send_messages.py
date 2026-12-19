
import os
import re
import json
import asyncio
import hashlib

from pathlib import Path

from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.tl.types import Channel
from telethon.errors import FloodWaitError


API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram_session.txt"
LOG_FILE = DATA_DIR / "delivery_log.json"

MESSAGE_FILE = Path(__file__).with_name("messages.txt")

DELAY_SECONDS = 300


def load_group_ids():
    raw = os.environ.get("ANNOUNCEMENT_GROUP_IDS", "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def load_messages():
    if not MESSAGE_FILE.exists():
        raise FileNotFoundError("messages.txt was not found")

    content = MESSAGE_FILE.read_text(encoding="utf-8")

    messages = []
    current = []

    for line in content.splitlines():
        match = re.match(r"^\s*\d+[.)]\s*(.*)", line)

        if match:
            if current:
                messages.append("\n".join(current).strip())
            current = [match.group(1).strip()]

        elif line.strip():
            current.append(line.strip())

    if current:
        messages.append("\n".join(current).strip())

    return [message for message in messages if message]


def load_log():
    if not LOG_FILE.exists():
        return {}

    try:
        return json.loads(LOG_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as error:
        raise RuntimeError("Delivery log is unreadable.") from error


def save_log(log):
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temporary = LOG_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(log, indent=2), encoding="utf-8")
    temporary.replace(LOG_FILE)


def message_key(group_id, message):
    digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
    return f"{group_id}:{digest}"


async def main():
    if not SESSION_FILE.exists():
        raise RuntimeError("Telegram session not found. Authenticate first.")

    group_ids = load_group_ids()
    messages = load_messages()

    if not group_ids:
        raise RuntimeError("ANNOUNCEMENT_GROUP_IDS is not configured.")

    if not messages:
        raise RuntimeError("No messages found in messages.txt.")

    session_string = SESSION_FILE.read_text(encoding="utf-8").strip()

    if not session_string:
        raise RuntimeError("Telegram session file is empty.")

    log = load_log()

    client = TelegramClient(
        StringSession(session_string),
        API_ID,
        API_HASH
    )

    await client.connect()

    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Saved Telegram session is not authorised.")

        dialogs = await client.get_dialogs(limit=None)
        approved_groups = {}

        for dialog in dialogs:
            entity = dialog.entity

            if not isinstance(entity, Channel):
                continue

            if not entity.megagroup:
                continue

            marked_id = str(utils.get_peer_id(entity))

            if marked_id in group_ids:
                approved_groups[marked_id] = entity

        missing = group_ids - set(approved_groups)

        for group_id in sorted(missing):
            print(f"Skipping group {group_id}: not currently joined.")

        if not approved_groups:
            raise RuntimeError("No configured joined groups were found.")

        print(f"Loaded {len(messages)} messages.")
        print(f"Found {len(approved_groups)} approved joined groups.")

        # Message-first ordering: message 1 to each approved group,
        # then message 2, and so on.
        for index, message in enumerate(messages, start=1):
            for group_id, group in approved_groups.items():
                key = message_key(group_id, message)

                if key in log:
                    print(f"Skipping already-delivered message {index} for {group.title}.")
                    continue

                print(f"Sending message {index} to {group.title}...")

                try:
                    sent = await client.send_message(group, message)

                except FloodWaitError as error:
                    print(
                        f"Telegram requested a wait of {error.seconds} seconds. "
                        "Stopping safely."
                    )
                    return

                log[key] = {
                    "group_id": group_id,
                    "group_title": group.title,
                    "message_id": sent.id
                }

                save_log(log)
                print("Delivered and logged.")

                await asyncio.sleep(DELAY_SECONDS)

        print("Announcement sequence completed.")

    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
