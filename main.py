
import os
import sys
import hmac
import asyncio
from pathlib import Path

from aiohttp import web
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError


API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SETUP_PASSWORD = os.environ["SETUP_PASSWORD"]

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

SESSION_FILE = DATA_DIR / "telegram_session.txt"
SENDER_FILE = BASE_DIR / "send_messages.py"
MESSAGE_FILE = BASE_DIR / "messages.txt"

pending = {}
sender_process = None
sender_lock = asyncio.Lock()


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
        return False, "Saved session file is empty."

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
        await client.disconnect()


# --------------------------------------------------
# MESSAGE VALIDATION
# --------------------------------------------------

def validate_messages():

    if not MESSAGE_FILE.exists():
        raise RuntimeError("messages.txt was not found.")

    content = MESSAGE_FILE.read_text(
        encoding="utf-8"
    ).lower()

    blocked_terms = (
        "disciplinary pending",
        "disciplinary flag",
        "remove the flag",
        "flags removed",
        "removed immediately",
        "avoid attending hearing",
        "pay after",
        "graduation audition",
    )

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
Verifying directly with Telegram.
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


<hr>


<!-- OPTIONAL TELEGRAM SETUP -->

<details>

<summary>Telegram account setup (only if disconnected)</summary>

<p class="muted">
Only use this section if your saved Telegram session is disconnected.
</p>

<input
    id="phone"
    placeholder="Telegram phone number"
>

<button onclick="sendCode()">
Send Telegram Code
</button>

<input
    id="code"
    placeholder="Telegram verification code"
>

<input
    id="twofa"
    type="password"
    placeholder="Two-step verification password"
>

<button onclick="verify()">
Verify and Save Session
</button>

<p id="authMessage" class="muted"></p>

</details>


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
// REQUEST TELEGRAM LOGIN CODE
// --------------------------------------------------

async function sendCode() {

    const box =
        document.getElementById("authMessage");

    box.innerText =
        "Requesting Telegram code...";

    try {

        const result = await post(
            "/send-code",
            {
                password: getSetupPassword(),

                phone:
                    document.getElementById("phone").value
            }
        );

        box.innerText = result.message;

    } catch (error) {

        box.innerText = error.message;
    }
}


// --------------------------------------------------
// VERIFY TELEGRAM LOGIN
// --------------------------------------------------

async function verify() {

    const box =
        document.getElementById("authMessage");

    box.innerText = "Verifying account...";

    try {

        const result = await post(
            "/verify",
            {
                password: getSetupPassword(),

                phone:
                    document.getElementById("phone").value,

                code:
                    document.getElementById("code").value,

                twofa:
                    document.getElementById("twofa").value
            }
        );

        box.innerText = result.message;

        await checkConnection();

    } catch (error) {

        box.innerText = error.message;
    }
}


// --------------------------------------------------
// INITIAL PAGE LOAD
// --------------------------------------------------

checkConnection();

refreshStatus();

setInterval(refreshStatus, 10000);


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

    return web.json_response({
        "connected": connected,
        "message": message
    })


# --------------------------------------------------
# TELEGRAM CODE REQUEST
# --------------------------------------------------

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
            "message": "Code requested. Check Telegram."
        })

    except Exception as error:

        await client.disconnect()

        return web.json_response(
            {"message": str(error)},
            status=400
        )


# --------------------------------------------------
# VERIFY TELEGRAM CODE AND SAVE SESSION
# --------------------------------------------------

async def verify(request):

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
                    {
                        "message":
                        "Enter your two-step verification password"
                    },
                    status=400
                )

            await client.sign_in(password=password)

        if not await client.is_user_authorized():
            raise RuntimeError(
                "Telegram authentication failed."
            )

        DATA_DIR.mkdir(
            parents=True,
            exist_ok=True
        )

        SESSION_FILE.write_text(
            client.session.save(),
            encoding="utf-8"
        )

        try:
            SESSION_FILE.chmod(0o600)
        except OSError:
            pass

        pending.pop(phone, None)

        await client.disconnect()

        return web.json_response({
            "message":
            "Telegram authenticated and session saved."
        })

    except Exception as error:

        return web.json_response(
            {"message": str(error)},
            status=400
        )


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

    app.router.add_post(
        "/send-code",
        send_code
    )

    app.router.add_post(
        "/verify",
        verify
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

    try:

        await asyncio.Event().wait()

    finally:

        await runner.cleanup()


if __name__ == "__main__":

    asyncio.run(main())
