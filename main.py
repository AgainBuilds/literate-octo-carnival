
import os
import re
import asyncio
import hmac
from pathlib import Path

from aiohttp import web

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import (
    FloodWaitError,
    SessionPasswordNeededError
)
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.types import Channel


# ==========================================
# CONFIGURATION
# ==========================================

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SETUP_PASSWORD = os.environ["SETUP_PASSWORD"]

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram_session.txt"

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

pending = {}
job_started = False
job_finished = asyncio.Event()
runner = None


# ==========================================
# SECURITY
# ==========================================

def authorized(data):
    supplied = str(data.get("password", ""))

    return hmac.compare_digest(
        supplied,
        SETUP_PASSWORD
    )


# ==========================================
# LOGIN PAGE
# ==========================================

HTML = """
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Telegram Account Setup</title>
<style>
body {
    background: #101827;
    color: white;
    font-family: Arial, sans-serif;
    padding: 25px;
}
main {
    max-width: 420px;
    margin: 40px auto;
}
input, button {
    width: 100%;
    box-sizing: border-box;
    padding: 14px;
    margin: 8px 0;
    border-radius: 8px;
    border: none;
}
button {
    background: #229ED9;
    color: white;
    font-weight: bold;
}
#message {
    margin-top: 15px;
    overflow-wrap: anywhere;
}
</style>
</head>
<body>
<main>
<h2>Telegram Account Setup</h2>
<p>Authenticate your Telegram account to start joining course groups.</p>

<input id="password" type="password"
placeholder="Setup password">

<input id="phone" placeholder="Telegram phone number">

<button onclick="sendCode()">Send Telegram Code</button>

<hr>

<input id="code" placeholder="Telegram verification code">

<input id="twofa" type="password"
placeholder="Two-step verification password (if enabled)">

<button onclick="verify()">Verify and Start Joining</button>

<p id="message"></p>
</main>

<script>
async function request(path, payload) {
    const response = await fetch(path, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)
    });

    const result = await response.json();

    if (!response.ok) {
        throw new Error(result.message || "Request failed");
    }

    return result;
}

async function sendCode() {
    const message = document.getElementById("message");
    message.innerText = "Requesting Telegram code...";

    try {
        const result = await request("/send-code", {
            password: document.getElementById("password").value,
            phone: document.getElementById("phone").value
        });

        message.innerText = result.message;
    } catch (e) {
        message.innerText = e.message;
    }
}

async function verify() {
    const message = document.getElementById("message");
    message.innerText = "Verifying account...";

    try {
        const result = await request("/verify", {
            password: document.getElementById("password").value,
            phone: document.getElementById("phone").value,
            code: document.getElementById("code").value,
            twofa: document.getElementById("twofa").value
        });

        message.innerText = result.message;
    } catch (e) {
        message.innerText = e.message;
    }
}
</script>
</body>
</html>
"""


# ==========================================
# WEB ROUTES
# ==========================================

async def home(request):
    return web.Response(
        text=HTML,
        content_type="text/html"
    )


async def send_code(request):

    data = await request.json()

    if not authorized(data):
        return web.json_response(
            {"message": "Incorrect setup password"},
            status=401
        )

    phone = str(data.get("phone", "")).strip()

    if not phone:
        return web.json_response(
            {"message": "Enter your phone number"},
            status=400
        )

    if phone in pending:
        return web.json_response(
            {"message": "A code request is already pending"},
            status=409
        )

    client = TelegramClient(
        StringSession(),
        API_ID,
        API_HASH
    )

    try:
        await client.connect()

        sent = await client.send_code_request(phone)

        pending[phone] = {
            "client": client,
            "hash": sent.phone_code_hash
        }

        return web.json_response({
            "message": "Code requested. Check Telegram for your login code."
        })

    except Exception as error:

        await client.disconnect()

        return web.json_response(
            {"message": str(error)},
            status=400
        )


async def verify(request):

    global job_started

    data = await request.json()

    if not authorized(data):
        return web.json_response(
            {"message": "Incorrect setup password"},
            status=401
        )

    phone = str(data.get("phone", "")).strip()
    code = str(data.get("code", "")).strip()
    password = str(data.get("twofa", ""))

    if phone not in pending:
        return web.json_response(
            {"message": "Request a Telegram code first"},
            status=400
        )

    if not code:
        return web.json_response(
            {"message": "Enter the Telegram code"},
            status=400
        )

    entry = pending[phone]
    client = entry["client"]

    try:

        try:
            await client.sign_in(
                phone=phone,
                code=code,
                phone_code_hash=entry["hash"]
            )

        except SessionPasswordNeededError:

            if not password:
                return web.json_response(
                    {"message": "Enter your two-step verification password"},
                    status=400
                )

            await client.sign_in(password=password)

        # Save authenticated session
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        SESSION_FILE.write_text(
            client.session.save(),
            encoding="utf-8"
        )

        try:
            SESSION_FILE.chmod(0o600)
        except OSError:
            pass

        pending.pop(phone, None)

        if not job_started:
            job_started = True
            asyncio.create_task(run_job(client))

        return web.json_response({
            "message": "Telegram authenticated. Course group joining has started."
        })

    except Exception as error:

        return web.json_response(
            {"message": str(error)},
            status=400
        )


# ==========================================
# COURSE MATCHING
# ==========================================

def exact_match(title, code):

    pattern = (
        r"(?<![A-Z0-9])"
        + re.escape(code)
        + r"(?![A-Z0-9])"
    )

    return bool(
        re.search(pattern, title.upper())
    )


# ==========================================
# GROUP SEARCH
# ==========================================

async def search_groups(client, code):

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

        if not chat.megagroup:
            continue

        if not chat.username:
            continue

        if exact_match(chat.title or "", code):
            matches.append(chat)

    return matches


# ==========================================
# JOIN GROUP
# ==========================================

async def join_group(client, group):

    try:

        await client(
            JoinChannelRequest(group)
        )

        print(f"JOINED: {group.title}", flush=True)

        return True

    except FloodWaitError as error:

        print(
            f"Telegram rate limit: waiting {error.seconds} seconds",
            flush=True
        )

        await asyncio.sleep(error.seconds + 5)

        try:

            await client(
                JoinChannelRequest(group)
            )

            print(f"JOINED: {group.title}", flush=True)

            return True

        except Exception as retry_error:

            print(
                f"FAILED: {group.title}: {retry_error}",
                flush=True
            )

            return False

    except Exception as error:

        print(
            f"FAILED: {group.title}: {error}",
            flush=True
        )

        return False


# ==========================================
# JOINING ENGINE
# ==========================================

async def run_job(client):

    joined_count = 0
    existing_count = 0
    failed_count = 0
    not_found_count = 0

    try:

        print("================================")
        print("TELEGRAM COURSE AUTO JOINER")
        print("================================")

        dialogs = await client.get_dialogs(limit=None)

        joined_ids = {
            dialog.entity.id
            for dialog in dialogs
            if isinstance(dialog.entity, Channel)
        }

        for index, code in enumerate(COURSES, 1):

            print(
                f"\n[{index}/{len(COURSES)}] Searching {code}",
                flush=True
            )

            try:

                groups = await search_groups(client, code)

                if not groups:

                    print(
                        f"NO PUBLIC MATCH: {code}",
                        flush=True
                    )

                    not_found_count += 1
                    await asyncio.sleep(3)
                    continue

                for group in groups:

                    if group.id in joined_ids:

                        print(
                            f"ALREADY JOINED: {group.title}",
                            flush=True
                        )

                        existing_count += 1
                        continue

                    success = await join_group(client, group)

                    if success:
                        joined_ids.add(group.id)
                        joined_count += 1
                    else:
                        failed_count += 1

                    await asyncio.sleep(5)

                await asyncio.sleep(3)

            except FloodWaitError as error:

                print(
                    f"Waiting {error.seconds} seconds",
                    flush=True
                )

                await asyncio.sleep(error.seconds + 5)

            except Exception as error:

                print(
                    f"COURSE ERROR {code}: {error}",
                    flush=True
                )

                failed_count += 1
                await asyncio.sleep(5)

        print("\n================================")
        print("PROCESS COMPLETED")
        print("================================")
        print(f"Courses: {len(COURSES)}")
        print(f"Joined: {joined_count}")
        print(f"Already joined: {existing_count}")
        print(f"No matches: {not_found_count}")
        print(f"Failed: {failed_count}")

    finally:

        await client.disconnect()
        job_finished.set()


# ==========================================
# APPLICATION STARTUP
# ==========================================

async def main():

    global runner, job_started

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    app = web.Application(
        client_max_size=1024 * 1024
    )

    app.router.add_get("/", home)
    app.router.add_post("/send-code", send_code)
    app.router.add_post("/verify", verify)

    runner = web.AppRunner(app)

    await runner.setup()

    port = int(os.environ.get("PORT", 8080))

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        port
    )

    await site.start()

    print(
        f"Authentication page running on port {port}",
        flush=True
    )

    # Reuse saved session after deployment restart
    if SESSION_FILE.exists():

        session_string = SESSION_FILE.read_text(
            encoding="utf-8"
        ).strip()

        if session_string:

            client = TelegramClient(
                StringSession(session_string),
                API_ID,
                API_HASH
            )

            await client.connect()

            if await client.is_user_authorized():

                print("Saved Telegram session restored.", flush=True)

                job_started = True
                asyncio.create_task(run_job(client))

            else:

                print(
                    "Saved session is no longer authorized. "
                    "Authenticate again through the website.",
                    flush=True
                )

                await client.disconnect()

    # Keep the login page available until job completes
    await job_finished.wait()

    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
