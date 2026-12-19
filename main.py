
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


def authorized(data):
    supplied = str(data.get("password", ""))
    return hmac.compare_digest(supplied, SETUP_PASSWORD)


def validate_messages():
    if not MESSAGE_FILE.exists():
        raise RuntimeError("messages.txt was not found.")

    content = MESSAGE_FILE.read_text(encoding="utf-8").lower()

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

    found = [term for term in blocked_terms if term in content]

    if found:
        raise RuntimeError(
            "messages.txt contains claims about removing disciplinary "
            "records/hearings or payment for those outcomes. Remove those "
            "messages and keep announcements limited to legitimate "
            "academic support before starting."
        )

    if not content.strip():
        raise RuntimeError("messages.txt is empty.")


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
    opacity: .55;
}
hr {
    border: 0;
    border-top: 1px solid #344054;
    margin: 22px 0;
}
#message, #sendStatus {
    margin-top: 14px;
    overflow-wrap: anywhere;
    line-height: 1.5;
}
.warning {
    color: #ffcc80;
    font-size: 13px;
}
</style>
</head>
<body>
<main>
<h2>Telegram Account Setup</h2>
<p>Authenticate your Telegram account. Your session will be saved securely.</p>

<input id="password" type="password" placeholder="Setup password">
<input id="phone" placeholder="Telegram phone number">
<button onclick="sendCode()">Send Telegram Code</button>

<hr>

<input id="code" placeholder="Telegram verification code">
<input id="twofa" type="password"
placeholder="Two-step verification password (if enabled)">
<button onclick="verify()">Verify and Save Session</button>

<hr>

<h3>Announcement Sender</h3>
<p class="warning">
Sending is manual. It will not start automatically after a deployment or restart.
</p>
<button id="startButton" onclick="startSending()">Start Sending</button>
<p id="sendStatus">Checking sender status...</p>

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

function passwordPayload() {
    return {
        password: document.getElementById("password").value
    };
}

async function sendCode() {
    const message = document.getElementById("message");
    message.innerText = "Requesting Telegram code...";

    try {
        const result = await request("/send-code", {
            ...passwordPayload(),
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
            ...passwordPayload(),
            phone: document.getElementById("phone").value,
            code: document.getElementById("code").value,
            twofa: document.getElementById("twofa").value
        });
        message.innerText = result.message;
        refreshStatus();
    } catch (e) {
        message.innerText = e.message;
    }
}

async function startSending() {
    const button = document.getElementById("startButton");
    const status = document.getElementById("sendStatus");

    button.disabled = true;
    status.innerText = "Starting sender...";

    try {
        const result = await request(
            "/start-sending",
            passwordPayload()
        );
        status.innerText = result.message;
        refreshStatus();
    } catch (e) {
        status.innerText = e.message;
    } finally {
        button.disabled = false;
    }
}

async function refreshStatus() {
    try {
        const response = await fetch("/sender-status");
        const result = await response.json();

        document.getElementById("sendStatus").innerText =
            result.message;
    } catch (_) {
        document.getElementById("sendStatus").innerText =
            "Could not read sender status.";
    }
}

refreshStatus();
setInterval(refreshStatus, 10000);
</script>
</body>
</html>
"""


async def home(request):
    return web.Response(text=HTML, content_type="text/html")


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
            raise RuntimeError("Telegram authentication failed.")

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
        await client.disconnect()

        return web.json_response({
            "message":
            "Telegram authenticated. Session saved successfully. "
            "No groups were joined."
        })

    except Exception as error:
        return web.json_response(
            {"message": str(error)},
            status=400
        )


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
            "Sender is running. See Railway deployment logs "
            "for delivery progress."
        })

    return web.json_response({
        "running": False,
        "message":
        f"Last sender process exited with code {code}. "
        "Check Railway logs."
    })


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
            return web.json_response({
                "message": "The sender is already running."
            }, status=409)

        if not SESSION_FILE.exists():
            return web.json_response({
                "message":
                "No saved Telegram session. Authenticate first."
            }, status=400)

        if not SENDER_FILE.exists():
            return web.json_response({
                "message":
                "send_messages.py was not found in the repository root."
            }, status=500)

        try:
            validate_messages()

            sender_process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(SENDER_FILE),
                cwd=str(BASE_DIR)
            )

        except Exception as error:
            return web.json_response(
                {"message": str(error)},
                status=400
            )

        print(
            "Manual announcement sender started from the web control.",
            flush=True
        )

        return web.json_response({
            "message":
            "Sender started. Follow delivery progress in Railway logs."
        })


async def cleanup(app):
    for entry in pending.values():
        try:
            await entry["client"].disconnect()
        except Exception:
            pass

    pending.clear()


async def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    app = web.Application(client_max_size=1024 * 1024)

    app.router.add_get("/", home)
    app.router.add_post("/send-code", send_code)
    app.router.add_post("/verify", verify)
    app.router.add_post("/start-sending", start_sending)
    app.router.add_get("/sender-status", sender_status)

    app.on_cleanup.append(cleanup)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)

    await site.start()

    print(
        f"Telegram authentication and sender control service "
        f"running on {port}",
        flush=True
    )

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
