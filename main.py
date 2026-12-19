
import os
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

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram_session.txt"

pending = {}


def authorized(data):
    supplied = str(data.get("password", ""))
    return hmac.compare_digest(supplied, SETUP_PASSWORD)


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
<p>Authenticate your Telegram account. Your session will be saved securely.</p>

<input id="password" type="password" placeholder="Setup password">
<input id="phone" placeholder="Telegram phone number">

<button onclick="sendCode()">Send Telegram Code</button>

<hr>

<input id="code" placeholder="Telegram verification code">
<input id="twofa" type="password"
placeholder="Two-step verification password (if enabled)">

<button onclick="verify()">Verify and Save Session</button>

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
                    {"message": "Enter your two-step verification password"},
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
            "message": "Telegram authenticated. Session saved successfully. No groups were joined."
        })

    except Exception as error:
        return web.json_response(
            {"message": str(error)},
            status=400
        )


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

    app.on_cleanup.append(cleanup)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)

    await site.start()

    print(f"Telegram authentication service running on {port}", flush=True)

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
