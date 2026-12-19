
import os
import re
import json
import asyncio
from pathlib import Path
from datetime import datetime, timezone

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError, UserAlreadyParticipantError
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.types import Channel

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram_session.txt"
QUEUE_FILE = DATA_DIR / "group_review_queue.json"
JOINED_FILE = DATA_DIR / "joined_groups.json"

SEARCH_LIMIT = 100
MAX_JOINS_PER_RUN = 10
SEARCH_DELAY = 2
JOIN_DELAY = 15

COURSE_CODES = tuple(dict.fromkeys("""
FAC1501 FAC1502 FAC1503 FAC1601 FAC1602 FAC2601 FAC2602 FAC3761
TAX1501 TAX2601 IOP1501 AUE1501 AUE1601 DSC1630 ENN1504 BNU1501
CAS1501 CBC1501 ECS1500 ECS1501 ECS2601 ECS2602 MAC1501 MAC1502
MAC1601 MAC1602 MAC2601 MAC2602 ECS3701 ECS3704 ECS3707 AIN2601
AIN2602 INS2601 TAX3701 TAX3703 TAX3704 TAX3705 TAX3761 MAC3701
MAC3702 MAC3703 AUE2601 AUE2602 AUI2601 AUI3701 AUI3702 AUI3703
AUI3704 BSM1601 BSM2601 ENG1502 ETP2601 ETP2602 ETP3701 ETP3702
CAS3701 AIN3701 AUE3761 FAC3764 HMEMS80 HRMAC83 MAC4863 MAC4866
AUE4861 AUE4862 CAS4801 FAC4866 MAC4862 TAX4862 RSK4801 MAC4865
MAC4867 ALF4861 APL4802 AUE4864 AUE4866 MNG4801 FAC4861 FAC4862
MAC4861 TAX4861 TAX4863
""".split()))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, data):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(path)


def matching_codes(title, username):
    text = f"{title or ''} {username or ''}".upper()

    return [
        code for code in COURSE_CODES
        if re.search(
            rf"(?<![A-Z0-9]){re.escape(code)}(?![A-Z0-9])",
            text
        )
    ]


async def run_course_groups(status_callback=None):

    def report(message, **details):
        print(f"COURSE GROUPS: {message}", flush=True)

        if status_callback:
            status_callback({
                "message": message,
                **details
            })

    if not SESSION_FILE.exists():
        raise RuntimeError("TG CON session file is missing.")

    session = SESSION_FILE.read_text(
        encoding="utf-8"
    ).strip()

    if not session:
        raise RuntimeError("TG CON session is empty.")

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    queue = read_json(
        QUEUE_FILE,
        {"groups": []}
    )

    joined_data = read_json(
        JOINED_FILE,
        {"updated_at": None, "groups": []}
    )

    joined_ids = {
        str(item["id"])
        for item in joined_data["groups"]
        if item.get("id") is not None
    }

    client = TelegramClient(
        StringSession(session),
        API_ID,
        API_HASH
    )

    await client.connect()

    try:

        if not await client.is_user_authorized():
            raise RuntimeError(
                "Saved Telegram session is not authorised."
            )

        await client.get_me()

        report("Beginning course-group discovery.")

        discovered = {}

        for number, code in enumerate(
            COURSE_CODES,
            start=1
        ):

            report(
                f"Searching {code} "
                f"({number}/{len(COURSE_CODES)})."
            )

            try:

                result = await client(
                    SearchRequest(
                        q=code,
                        limit=SEARCH_LIMIT
                    )
                )

                for entity in result.chats:

                    if not isinstance(entity, Channel):
                        continue

                    if not getattr(entity, "megagroup", False):
                        continue

                    username = getattr(
                        entity,
                        "username",
                        None
                    )

                    if not username:
                        continue

                    codes = matching_codes(
                        entity.title,
                        username
                    )

                    if not codes:
                        continue

                    key = str(entity.id)

                    item = discovered.setdefault(
                        key,
                        {
                            "id": key,
                            "title": entity.title or "",
                            "username": username,
                            "link": f"https://t.me/{username}",
                            "matched_codes": [],
                            "status": "pending"
                        }
                    )

                    for matched in codes:
                        if matched not in item["matched_codes"]:
                            item["matched_codes"].append(matched)

            except FloodWaitError as error:

                report(
                    f"Search cooldown required: "
                    f"{error.seconds} seconds."
                )

                break

            except Exception as error:

                report(
                    f"Search failed for {code}: {error}"
                )

            await asyncio.sleep(SEARCH_DELAY)

        existing = {
            str(item["id"]): item
            for item in queue.get("groups", [])
            if item.get("id") is not None
        }

        for key, item in discovered.items():

            if key not in existing:
                existing[key] = item

            else:
                codes = set(
                    existing[key].get("matched_codes", [])
                )

                codes.update(item["matched_codes"])

                existing[key]["matched_codes"] = sorted(codes)

        queue = {
            "updated_at": timestamp(),
            "course_codes": list(COURSE_CODES),
            "total_unique_matches": len(existing),
            "groups": list(existing.values())
        }

        save_json(QUEUE_FILE, queue)

        report(
            f"Discovery finished: {len(discovered)} matches."
        )

        candidates = [
            item for item in queue["groups"]
            if item.get("status") == "pending"
            and str(item.get("id")) not in joined_ids
            and item.get("username")
            and item.get("matched_codes")
        ]

        attempted = 0
        successful = 0

        for item in candidates:

            if attempted >= MAX_JOINS_PER_RUN:

                report(
                    "Per-run join limit reached. "
                    "Remaining groups stay queued."
                )

                break

            attempted += 1

            title = (
                item.get("title")
                or item["username"]
            )

            try:

                entity = await client.get_entity(
                    item["username"]
                )

                if (
                    not isinstance(entity, Channel)
                    or not getattr(entity, "megagroup", False)
                ):

                    item["status"] = "skipped_not_group"
                    continue

                try:

                    await client(
                        JoinChannelRequest(entity)
                    )

                except UserAlreadyParticipantError:
                    pass

                dialogs = await client.get_dialogs(
                    limit=None
                )

                confirmed = any(
                    isinstance(dialog.entity, Channel)
                    and dialog.entity.id == entity.id
                    for dialog in dialogs
                )

                if not confirmed:

                    item["status"] = "not_confirmed"

                    save_json(QUEUE_FILE, queue)

                    continue

                record = {
                    **item,
                    "status": "joined",
                    "joined_at": timestamp()
                }

                joined_data["groups"].append(record)

                joined_data["updated_at"] = timestamp()

                joined_ids.add(str(item["id"]))

                item["status"] = "joined"

                save_json(JOINED_FILE, joined_data)
                save_json(QUEUE_FILE, queue)

                successful += 1

                report(
                    f"Membership confirmed: {title}"
                )

                await asyncio.sleep(JOIN_DELAY)

            except FloodWaitError as error:

                report(
                    f"Telegram join cooldown: "
                    f"{error.seconds} seconds. "
                    "Stopping safely."
                )

                break

            except Exception as error:

                item["status"] = "join_failed"

                item["last_error"] = str(error)[:300]

                save_json(QUEUE_FILE, queue)

                report(
                    f"Could not join {title}: {error}"
                )

                continue

        save_json(QUEUE_FILE, queue)

        summary = {
            "discovered": len(discovered),
            "attempted": attempted,
            "joined": successful,
            "join_limit": MAX_JOINS_PER_RUN
        }

        report(
            f"Finished. Discovered {len(discovered)}, "
            f"attempted {attempted}, joined {successful}."
        )

        return summary

    finally:
        await client.disconnect()
