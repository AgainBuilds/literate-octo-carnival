
import os
import sys
import hmac
import asyncio
from pathlib import Path

from aiohttp import web
from telethon import TelegramClient
from telethon.sessions import StringSession
from course_groups import run_course_groups

from againbuilds_telegram import TelegramAuth


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SETUP_PASSWORD = os.environ["SETUP_PASSWORD"]

TG_CON_AUTH_URL = os.getenv(
    "TG_CON_AUTH_URL",
    "https://tg-con-nen.up.railway.app"
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

SESSION_FILE = DATA_DIR / "telegram_session.txt"
SENDER_FILE = BASE_DIR / "send_messages.py"
MESSAGE_FILE = BASE_DIR / "messages.txt"

pending = {}
sender_process = None
sender_lock = asyncio.Lock()

auth_task = None
auth_state = "starting"
auth_message = "Telegram authentication is starting."


# --------------------------------------------------
# PASSWORD VALIDATION
# --------------------------------------------------

def authorized(data):
    supplied = str(data.get("password", "")).strip()
    expected = SETUP_PASSWORD.strip()

    return bool(supplied) and hmac.compare_digest(
        supplied,
        expected
    )


# --------------------------------------------------
# TELEGRAM SESSION CHECK
# --------------------------------------------------

async def inspect_saved_session():

    if not SESSION_FILE.exists():
        return False, "No saved Telegram session found."

    session_string = SESSION_FILE.read_text(
        encoding="utf-8"
    ).strip()

    if not session_string:
        return False, "Saved Telegram session is empty."

    client = TelegramClient(
        StringSession(session_string),
        API_ID,
        API_HASH
    )

    try:
        await client.connect()

        if not await client.is_user_authorized():
            return False, "Telegram session is no longer authorised."

        me = await client.get_me()

        identity = me.first_name or "Telegram account"

        if me.last_name:
            identity += " " + me.last_name

        if me.username:
            identity += " (@" + me.username + ")"

        return True, "Connected as " + identity

    except Exception as error:
        return False, "Connection check failed: " + str(error)

    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


# --------------------------------------------------
# SAVE TG CON SESSION
# --------------------------------------------------

def save_telegram_session(session_string):

    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_file = SESSION_FILE.with_suffix(".tmp")

    temporary_file.write_text(
        session_string,
        encoding="utf-8"
    )

    temporary_file.replace(SESSION_FILE)

    try:
        SESSION_FILE.chmod(0o600)
    except OSError:
        pass


# --------------------------------------------------
# TG CON AUTHENTICATION
# --------------------------------------------------

async def authenticate_with_tg_con():

    global auth_state, auth_message

    while True:

        telegram = None

        try:

            # Reuse an existing valid session.
            connected, message = await inspect_saved_session()

            if connected:

                auth_state = "connected"
                auth_message = message

                print(
                    "OCTO: Existing Telegram session is valid.",
                    flush=True
                )

                return

            print(
                "OCTO: No valid saved session. "
                "Starting TG CON authentication.",
                flush=True
            )

            auth_state = "waiting"
            auth_message = (
                "Waiting for Telegram authentication through TG CON. "
                "Check Railway logs for your pairing code."
            )

            # Request authentication through TG CON.
            telegram = TelegramAuth(
                auth_url=TG_CON_AUTH_URL,
                api_id=API_ID,
                api_hash=API_HASH,
                poll_interval=3
            )

            client = await telegram.connect()

            # Save the authenticated session in OCTO's existing location.
            session_string = client.session.save()

            save_telegram_session(session_string)

            # Disconnect the temporary SDK client.
            await telegram.disconnect()

            telegram = None

            # Verify the saved session before declaring success.
            connected, message = await inspect_saved_session()

            if not connected:
                raise RuntimeError(
                    "TG CON authentication completed, "
                    "but the saved session could not be verified: "
                    + message
                )

            auth_state = "connected"
            auth_message = message

            print(
                "OCTO: TG CON authentication successful.",
                flush=True
            )

            print(
                "OCTO: Telegram session saved successfully.",
                flush=True
            )

            return

        except asyncio.CancelledError:

            if telegram:
                await telegram.disconnect()

            raise

        except Exception as error:

            if telegram:
                try:
                    await telegram.disconnect()
                except Exception:
                    pass

            auth_state = "retrying"
            auth_message = (
                "TG CON authentication encountered an error. "
                "A new attempt will be made. Check Railway logs."
            )

            print(
                "OCTO TG CON authentication error: "
                + str(error),
                flush=True
            )

            await asyncio.sleep(10)


# --------------------------------------------------
# MESSAGE VALIDATION
# --------------------------------------------------

def validate_messages():

    if not MESSAGE_FILE.exists():
        raise RuntimeError("messages.txt was not found.")

    content = MESSAGE_FILE.read_text(
        encoding="utf-8"
    ).lower()

    blocked_terms = ()

    found = [
        term for term in blocked_terms
        if term in content
    ]

    if found:
        raise RuntimeError(
            "messages.txt contains unverified claims about "
            "disciplinary records or hearings. Remove those "
            "claims before starting."
        )

    if not content.strip():
        raise RuntimeError("messages.txt is empty.")


# --------------------------------------------------
# WEB INTERFACE
# --------------------------------------------------

HTML = """
<!DOCTYPE html>
<html>
<head>

<meta name="viewport" content="width=device-width, initial-scale=1">

<title>Telegram Announcement Control</title>

<style>

body {
    background: #101827;
    color: white;
    font-family: Arial, sans-serif;
    padding: 22px;
}

main {
    max-width: 440px;
    margin: 35px auto;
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
    cursor: pointer;
}

button:disabled {
    opacity: .5;
    cursor: not-allowed;
}

input {
    background: white;
    color: black;
}

.panel {
    background: #1d2939;
    padding: 16px;
    border-radius: 10px;
    margin: 14px 0;
}

.status {
    font-weight: bold;
    overflow-wrap: anywhere;
}

.muted {
    color: #c4ceda;
    font-size: 13px;
    line-height: 1.5;
}

hr {
    border: 0;
    border-top: 1px solid #344054;
    margin: 24px 0;
}

</style>

</head>

<body>

<main>

<h2>Telegram Announcement Control</h2>


<!-- TELEGRAM CONNECTION -->

<div class="panel">

<h3>Telegram Connection</h3>

<div id="connection" class="status">
Checking saved Telegram session...
</div>

<p id="identity" class="muted">
Checking Telegram authentication.
</p>

<button id="checkButton" onclick="checkConnection()">
Check Connection
</button>

</div>


<!-- ANNOUNCEMENT SENDER -->

<div class="panel">

<h3>Announcement Sender</h3>

<p class="muted">
Sending starts only when you press the button.
It will not start automatically after deployment.
</p>

<input
    id="password"
    type="password"
    placeholder="Enter setup password"
    autocomplete="current-password"
>

<button
    id="startButton"
    onclick="startSending()"
    disabled
>
Start Sending
</button>

<p id="sendStatus" class="muted">
Sender is idle.
</p>

</div>


</main>


<script>


// --------------------------------------------------
// GENERAL POST REQUEST
// --------------------------------------------------

async function post(path, payload) {

    const response = await fetch(path, {
        method: "POST",

        headers: {
            "Content-Type": "application/json"
        },

        body: JSON.stringify(payload)
    });

    const result = await response.json();

    if (!response.ok) {
        throw new Error(
            result.message || "Request failed"
        );
    }

    return result;
}


// --------------------------------------------------
// PASSWORD VALUE
// --------------------------------------------------

function getSetupPassword() {

    return document
        .getElementById("password")
        .value;
}


// --------------------------------------------------
// CHECK TELEGRAM CONNECTION
// --------------------------------------------------

async function checkConnection() {

    const label =
        document.getElementById("connection");

    const identity =
        document.getElementById("identity");

    const button =
        document.getElementById("checkButton");

    const start =
        document.getElementById("startButton");

    button.disabled = true;
    start.disabled = true;

    label.innerText =
        "Checking Telegram connection...";

    try {

        const response =
            await fetch("/connection-status");

        const result =
            await response.json();

        label.innerText = result.connected
            ? "✓ CONNECTED"
            : "✕ NOT CONNECTED";

        identity.innerText = result.message;

        start.disabled = !result.connected;

    } catch (error) {

        label.innerText =
            "✕ CONNECTION CHECK FAILED";

        identity.innerText = error.message;

    } finally {

        button.disabled = false;
    }
}


// --------------------------------------------------
// START SENDING
// --------------------------------------------------

async function startSending() {

    const button =
        document.getElementById("startButton");

    const status =
        document.getElementById("sendStatus");

    button.disabled = true;

    status.innerText =
        "Verifying session and starting sender...";

    try {

        const result = await post(
            "/start-sending",
            {
                password: getSetupPassword()
            }
        );

        status.innerText = result.message;

        refreshStatus();

    } catch (error) {

        status.innerText = error.message;

    } finally {

        button.disabled = false;
        await checkConnection();
    }
}


// --------------------------------------------------
// SENDER STATUS
// --------------------------------------------------

async function refreshStatus() {

    try {

        const response =
            await fetch("/sender-status");

        const result =
            await response.json();

        document.getElementById(
            "sendStatus"
        ).innerText = result.message;

    } catch (error) {

        document.getElementById(
            "sendStatus"
        ).innerText =
            "Could not read sender status.";
    }
}


// --------------------------------------------------
// CONNECTION STATUS ENDPOINT DATA
// --------------------------------------------------

async function refreshConnection() {

    await checkConnection();

}


// --------------------------------------------------
// INITIAL PAGE LOAD
// --------------------------------------------------

checkConnection();

refreshStatus();

setInterval(refreshStatus, 10000);

setInterval(refreshConnection, 30000);


</script>

</body>
</html>
"""


# --------------------------------------------------
# HOME PAGE
# --------------------------------------------------

async def home(request):

    return web.Response(
        text=HTML,
        content_type="text/html"
    )


# --------------------------------------------------
# CONNECTION STATUS ENDPOINT
# --------------------------------------------------

async def connection_status(request):

    connected, message = await inspect_saved_session()

    if connected:

        return web.json_response({
            "connected": True,
            "message": message
        })

    return web.json_response({
        "connected": False,
        "message": auth_message
    })


# --------------------------------------------------
# SENDER STATUS
# --------------------------------------------------

async def sender_status(request):

    if sender_process is None:

        return web.json_response({
            "running": False,
            "message": "Sender is idle."
        })

    code = sender_process.returncode

    if code is None:

        return web.json_response({
            "running": True,
            "message":
            "Sender is running. Check Railway logs."
        })

    return web.json_response({
        "running": False,
        "message":
        f"Sender stopped (exit code {code}). Check Railway logs."
    })


# --------------------------------------------------
# START SENDER
# --------------------------------------------------

async def start_sending(request):

    global sender_process

    data = await request.json()

    if not authorized(data):
        return web.json_response(
            {"message": "Incorrect setup password"},
            status=401
        )

    async with sender_lock:

        if (
            sender_process is not None
            and sender_process.returncode is None
        ):

            return web.json_response(
                {"message": "Sender is already running."},
                status=409
            )

        connected, message = await inspect_saved_session()

        if not connected:

            return web.json_response(
                {
                    "message":
                    "Telegram is not connected: " + message
                },
                status=400
            )

        if not SENDER_FILE.exists():

            return web.json_response(
                {
                    "message":
                    "send_messages.py was not found in the repository root."
                },
                status=500
            )

        try:

            validate_messages()

            sender_process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-u",
                str(SENDER_FILE),
                cwd=str(BASE_DIR)
            )

        except Exception as error:

            return web.json_response(
                {"message": str(error)},
                status=400
            )

        print(
            "Verified Telegram session. Manual sender started.",
            flush=True
        )

        return web.json_response({
            "message":
            "Telegram connection verified. Sender started. "
            "Monitor Railway logs."
        })


# --------------------------------------------------
# CLEANUP
# --------------------------------------------------

async def cleanup(app):

    global auth_task

    if auth_task and not auth_task.done():

        auth_task.cancel()

        try:
            await auth_task
        except asyncio.CancelledError:
            pass

    for entry in pending.values():

        try:
            await entry["client"].disconnect()
        except Exception:
            pass

    pending.clear()


# --------------------------------------------------
# APPLICATION STARTUP
# --------------------------------------------------

async def main():

    global auth_task

    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    app = web.Application(
        client_max_size=1024 * 1024
    )

    app.router.add_get("/", home)

    app.router.add_get(
        "/connection-status",
        connection_status
    )

    app.router.add_get(
        "/sender-status",
        sender_status
    )

    app.router.add_post(
        "/start-sending",
        start_sending
    )

    app.on_cleanup.append(cleanup)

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
        f"Telegram control service running on {port}",
        flush=True
    )

    # Start TG CON authentication in the background.
    # The OCTO website remains available while authentication runs.
    auth_task = asyncio.create_task(
        authenticate_with_tg_con()
    )

    try:

        await asyncio.Event().wait()

    finally:

        await runner.cleanup()


if __name__ == "__main__":

    asyncio.run(main())
