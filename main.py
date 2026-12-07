
import os
import re
import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.types import Channel

# ==========================================
# CONFIGURATION
# ==========================================

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH
)

# ==========================================
# COURSE CODES
# ==========================================

COURSES = """
FAC1501 FAC1502 FAC1503 FAC1601 FAC1602
FAC2601 FAC2602 FAC3761 TAX1501 TAX2601
IOP1501 AUE1501 AUE1601 DSC1630 ENN1504
BNU1501 CAS1501 CBC1501 ECS1500 ECS1501
ECS2601 ECS2602 MAC1501 MAC1502 MAC1601
MAC1602 MAC2601 MAC2602 ECS3701 ECS3704
ECS3707 AIN2601 AIN2602 INS2601 TAX3701
TAX3703 TAX3704 TAX3705 TAX3761 MAC3701
MAC3702 MAC3703 AUE2601 AUE2602 AUI2601
AUI3701 AUI3702 AUI3703 AUI3704 BSM1601
BSM2601 ENG1502 ETP2601 ETP2602 ETP3701
ETP3702 CAS3701 AIN3701 AUE3761 FAC3764
HMEMS80 HRMAC83 MAC4863 MAC4866 AUE4861
AUE4862 CAS4801 FAC4866 MAC4862 TAX4862
RSK4801 MAC4865 MAC4866 MAC4867 ALF4861
APL4802 AUE4864 AUE4866 MNG4801 FAC4861
FAC4862 MAC4861 TAX4861 TAX4863
"""

COURSES = list(dict.fromkeys(COURSES.split()))

# ==========================================
# MATCHING
# ==========================================

def exact_match(title, code):
    pattern = (
        r"(?<![A-Z0-9])"
        + re.escape(code)
        + r"(?![A-Z0-9])"
    )
    return bool(re.search(pattern, title.upper()))


# ==========================================
# SEARCH TELEGRAM
# ==========================================

async def search_groups(code):

    print(f"\nSearching for {code}...")

    result = await client(
        SearchRequest(
            q=code,
            limit=100
        )
    )

    matches = []

    for chat in result.chats:

        if not isinstance(chat, Channel):
            continue

        # Only public Telegram supergroups
        if not chat.megagroup:
            continue

        # Public username required
        if not chat.username:
            continue

        if exact_match(chat.title or "", code):
            matches.append(chat)

    return matches


# ==========================================
# JOIN GROUP
# ==========================================

async def join_group(group):

    try:

        await client(
            JoinChannelRequest(group)
        )

        print(f"JOINED: {group.title}")

        return True

    except FloodWaitError as error:

        print(
            f"Telegram requested a wait of "
            f"{error.seconds} seconds."
        )

        await asyncio.sleep(error.seconds + 5)

        try:

            await client(
                JoinChannelRequest(group)
            )

            print(f"JOINED: {group.title}")

            return True

        except Exception as retry_error:

            print(
                f"FAILED: {group.title} - "
                f"{retry_error}"
            )

            return False

    except Exception as error:

        print(
            f"FAILED: {group.title} - {error}"
        )

        return False


# ==========================================
# MAIN PROGRAM
# ==========================================

async def main():

    await client.connect()

    if not await client.is_user_authorized():
        raise RuntimeError(
            "Telegram session is invalid or expired."
        )

    me = await client.get_me()

    print("\n================================")
    print("TELEGRAM COURSE AUTO JOINER")
    print("================================")

    print(f"Account: {me.first_name}")
    print(f"Total unique courses: {len(COURSES)}")

    # Get existing memberships
    dialogs = await client.get_dialogs(limit=None)

    joined_ids = {
        dialog.entity.id
        for dialog in dialogs
        if isinstance(dialog.entity, Channel)
    }

    total_joined = 0
    total_existing = 0
    total_not_found = 0
    total_failed = 0

    for index, code in enumerate(COURSES, start=1):

        print(
            f"\n[{index}/{len(COURSES)}] "
            f"COURSE: {code}"
        )

        try:

            groups = await search_groups(code)

            if not groups:

                print("NO MATCHING PUBLIC GROUP FOUND")

                total_not_found += 1

                await asyncio.sleep(3)
                continue

            # Join every matching group
            for group in groups:

                if group.id in joined_ids:

                    print(
                        f"ALREADY JOINED: {group.title}"
                    )

                    total_existing += 1

                    continue

                success = await join_group(group)

                if success:

                    joined_ids.add(group.id)
                    total_joined += 1

                else:

                    total_failed += 1

                # Respect Telegram request limits
                await asyncio.sleep(5)

            await asyncio.sleep(3)

        except FloodWaitError as error:

            print(
                f"Telegram rate limit: "
                f"waiting {error.seconds} seconds."
            )

            await asyncio.sleep(error.seconds + 5)

        except Exception as error:

            print(
                f"ERROR PROCESSING {code}: {error}"
            )

            total_failed += 1

            await asyncio.sleep(5)

    # ======================================
    # FINAL REPORT
    # ======================================

    print("\n================================")
    print("JOINING PROCESS COMPLETED")
    print("================================")

    print(f"Courses processed: {len(COURSES)}")
    print(f"Groups joined: {total_joined}")
    print(f"Already joined: {total_existing}")
    print(f"Courses without matches: {total_not_found}")
    print(f"Failed attempts: {total_failed}")

    await client.disconnect()


# ==========================================
# EXECUTION
# ==========================================

if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        print("Program interrupted.")

    except Exception as error:
        print(f"PROGRAM ERROR: {error}")
        raise
