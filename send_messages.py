
import os
import re
import json
import asyncio
import hashlib

from pathlib import Path

from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError


API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram_session.txt"
LOG_FILE = DATA_DIR / "delivery_log.json"

MESSAGE_FILE = Path(__file__).with_name("messages.txt")

DELAY_SECONDS = 300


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
        data = json.loads(LOG_FILE.read_text(encoding="utf-8"))

        if not isinstance(data, dict):
            raise ValueError("Invalid delivery log")

        return data

    except (json.JSONDecodeError, OSError, ValueError) as error:
        raise RuntimeError("Delivery log is unreadable.") from error


def save_log(log):
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temporary = LOG_FILE.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(log, indent=2),
        encoding="utf-8"
    )

    temporary.replace(LOG_FILE)


def message_key(group_id, message):
    digest = hashlib.sha256(
        message.encode("utf-8")
    ).hexdigest()

    return f"{group_id}:{digest}"


async def main():

    if not SESSION_FILE.exists():
        raise RuntimeError(
            "Telegram session not found. Authenticate first."
        )

    messages = load_messages()

    if not messages:
        raise RuntimeError(
            "No messages found in messages.txt."
        )

    session_string = SESSION_FILE.read_text(
        encoding="utf-8"
    ).strip()

    if not session_string:
        raise RuntimeError(
            "Telegram session file is empty."
        )

    log = load_log()

    client = TelegramClient(
        StringSession(session_string),
        API_ID,
        API_HASH
    )

    await client.connect()

    try:

        if not await client.is_user_authorized():
            raise RuntimeError(
                "Saved Telegram session is not authorised."
            )

        dialogs = await client.get_dialogs(limit=None)

        groups = [
            dialog.entity
            for dialog in dialogs
            if dialog.is_group
        ]

        if not groups:
            raise RuntimeError(
                "No joined groups were found."
            )

        print(f"Loaded {len(messages)} messages.")
        print(f"Found {len(groups)} joined groups.")

        for index, message in enumerate(messages, start=1):

            for group in groups:

                group_id = str(
                    utils.get_peer_id(group)
                )

                key = message_key(
                    group_id,
                    message
                )

                if key in log:
                    print(
                        f"Skipping message {index} "
                        f"for {group.title}: already delivered."
                    )
                    continue

                print(
                    f"Sending message {index} "
                    f"to {group.title}..."
                )

                try:

                    sent = await client.send_message(
                        group,
                        message
                    )

                    log[key] = {
                        "group_id": group_id,
                        "group_title": group.title,
                        "message_id": sent.id
                    }

                    save_log(log)

                    print(
                        f"Delivered message {index} "
                        f"to {group.title}."
                    )

                    # Delay only after a successful delivery.
                    await asyncio.sleep(DELAY_SECONDS)

                except FloodWaitError as error:

                    print(
                        f"Telegram requested a "
                        f"{error.seconds}-second wait. "
                        "Stopping safely."
                    )

                    return

                except Exception as error:

                    print(
                        f"Could not send message {index} "
                        f"to {group.title}: {error}"
                    )

                    print(
                        f"Skipping {group.title}. "
                        "Moving to the next group immediately."
                    )

                    continue

        print("Announcement sequence completed.")

    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
