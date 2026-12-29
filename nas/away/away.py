"""Lets your iPhone reach this NAS when you are away from home, if you chose "Connect right away" on the setup page.

The NAS and the iPhone both call the relay, so nothing on the NAS is open to the internet. What they say to each
other is sealed with a key that only your pairing code holds; the relay passes it on without being able to read it.
Only what the app needs is let through to the three tools. Until you choose it, this program does nothing.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import random
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import parse_qsl, urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

STATE = os.environ.get("STATE", "/state")
PIECE = 256 * 1024  # longer messages are sent in pieces of this size
MOST = 4 * 1024 * 1024  # the longest request the app may make
PHONES = 8
HELLO, SEALED = b"\x01", b"\x02"

TOOLS = {
    "radarr": (os.environ.get("RADARR_URL", "http://radarr:7878") + "/api/v3/", os.environ.get("RADARR_KEY", "")),
    "sonarr": (os.environ.get("SONARR_URL", "http://sonarr:8989") + "/api/v3/", os.environ.get("SONARR_KEY", "")),
    "sabnzbd": (os.environ.get("SABNZBD_URL", "http://sabnzbd:8080") + "/api", os.environ.get("SABNZBD_KEY", "")),
}
# Everything the app does, and nothing else: no settings, no passwords, no other programs.
ALLOWED = {
    "radarr": {
        "GET": r"movie|movie/lookup/tmdb|qualityprofile|rootfolder|queue", "POST": r"movie|command",
        "PUT": r"movie/editor", "DELETE": r"movie/\d+|queue/bulk",
    },
    "sonarr": {
        "GET": r"series|series/\d+|series/lookup|episode|episodefile|qualityprofile|rootfolder|queue", "POST": r"series|command",
        "PUT": r"series/\d+|episode/monitor", "DELETE": r"series/\d+|queue/bulk|episodefile/bulk",
    },
}
COMMANDS = {"RefreshMonitoredDownloads", "MoviesSearch", "SeasonSearch", "MissingEpisodeSearch"}
SAB = {("queue", None), ("queue", "pause"), ("queue", "resume"), ("queue", "delete"), ("history", None), ("pause", None), ("resume", None)}


class Closed(Exception):
    """The relay hung up or said no. `wait` is how long to leave it alone, in seconds."""
    def __init__(self, why, wait=0):
        super().__init__(why)
        self.wait = wait


# ---------------------------------------------------------------- sealing

def derive(key, salt, purpose):
    """HKDF with SHA-256, for the 32 bytes needed here."""
    return hmac.digest(hmac.digest(salt or bytes(32), key, "sha256"), b"mediagrab " + purpose + b"\x01", "sha256")


def unpack(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def room(key):
    """Opens the room at the relay. The key itself can't be worked out from it."""
    return base64.urlsafe_b64encode(derive(key, b"", b"room")).decode().rstrip("=")


class Seal:
    """One direction of one conversation. Both sides count the messages, so none can be repeated, swapped or left out."""
    def __init__(self, key):
        self.cipher, self.count = ChaCha20Poly1305(key), 0

    def nonce(self):
        self.count += 1
        return self.count.to_bytes(12, "big")

    def close(self, data):
        return self.cipher.encrypt(self.nonce(), data, None)

    def open(self, data):
        return self.cipher.decrypt(self.nonce(), data, None)


class Conversation:
    """Starts with a random number from each side, so an old conversation played back means nothing."""
    def __init__(self, key, phone_random, nas_random, is_phone=False):
        salt = phone_random + nas_random
        seals = Seal(derive(key, salt, b"phone to nas")), Seal(derive(key, salt, b"nas to phone"))
        self.outgoing, self.incoming = seals if is_phone else seals[::-1]
        self.pieces = []

    def pack(self, head, body):
        """A line of JSON, then the body as it is; squeezed, cut into pieces and sealed."""
        squeeze = zlib.compressobj(6, zlib.DEFLATED, -15)
        whole = squeeze.compress(json.dumps(head).encode() + b"\n" + body) + squeeze.flush()
        cuts = range(0, len(whole), PIECE)
        return [SEALED + self.outgoing.close((b"\x01" if at + PIECE < len(whole) else b"\x00") + whole[at:at + PIECE]) for at in cuts]

    def unpack(self, message, most=MOST):
        """Returns the head and the body once the last piece is here, None before that."""
        piece = self.incoming.open(message)
        self.pieces.append(piece[1:])
        if sum(map(len, self.pieces)) > most:
            raise ValueError("too long")
        if piece[:1] == b"\x01":
            return None
        whole, self.pieces = b"".join(self.pieces), []
        stretch = zlib.decompressobj(-15)
        text = stretch.decompress(whole, most)
        if stretch.unconsumed_tail:
            raise ValueError("too long")
        head, _, body = text.partition(b"\n")
        return json.loads(head), body


# ---------------------------------------------------------------- the connection

class Socket:
    """Just enough of the WebSocket standard (RFC 6455) to call the relay."""
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def call(cls, address, secret):
        url = urlsplit(address)
        secure = url.scheme == "wss"
        if not secure and url.hostname != "127.0.0.1":
            raise Closed("The relay's address must start with wss://", 3600)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            url.hostname, url.port or (443 if secure else 80), ssl=ssl.create_default_context() if secure else None, limit=2 ** 20), 30)
        self = cls(reader, writer)
        try:
            check = base64.b64encode(os.urandom(16)).decode()
            writer.write((f"GET {url.path} HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                          f"Sec-WebSocket-Key: {check}\r\nAuthorization: Bearer {secret}\r\nUser-Agent: MediaGrab\r\n\r\n").encode())
            head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)).decode("latin-1")
            status = head.split(" ", 2)[1]
            if status != "101":
                raise Closed({"503": "The relay is switched off.", "429": "The relay is busy.", "404": "Nobody is there."}.get(status, f"The relay said no ({status})."),
                             {"503": 3600, "429": 300}.get(status, 0))
            proof = base64.b64encode(hashlib.sha1((check + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            if not re.search(r"(?im)^sec-websocket-accept:\s*" + re.escape(proof) + r"\s*$", head):
                raise Closed("That is not the relay.", 300)
        except BaseException:
            writer.close()
            raise
        return self

    def write(self, kind, data):
        size = len(data)
        head = bytes([0x80 | kind]) + (bytes([0x80 | size]) if size < 126 else b"\xfe" + size.to_bytes(2, "big") if size < 65536 else b"\xff" + size.to_bytes(8, "big"))
        mask = os.urandom(4)
        veil = (mask * (size // 4 + 1))[:size]
        self.writer.write(head + mask + (int.from_bytes(data, "big") ^ int.from_bytes(veil, "big")).to_bytes(size, "big"))

    async def send(self, data):
        self.write(2, data)
        await self.writer.drain()

    async def receive(self):
        """The next whole message. Answers the relay's own signals along the way."""
        whole = b""
        while True:
            first, second = await self.reader.readexactly(2)
            size = second & 127
            if size > 125:
                size = int.from_bytes(await self.reader.readexactly(2 if size == 126 else 8), "big")
            if size > 2 * 1024 * 1024 or len(whole) > MOST:
                raise Closed("The relay sent something too long.")
            data, kind = await self.reader.readexactly(size), first & 15
            if kind == 8:
                code = int.from_bytes(data[:2], "big")
                raise Closed({4503: "The relay is switched off.", 4409: "Another NAS took this place."}.get(code, f"The relay hung up ({code})."), {4503: 3600, 4409: 300}.get(code, 0))
            if kind == 9:
                self.write(10, data)
            elif kind == 10:
                return None
            else:
                whole += data
                if first & 128:
                    return whole

    def close(self):
        self.writer.close()


# ---------------------------------------------------------------- asking the tools

def allowed(tool, method, path, body):
    path = urlsplit(path)
    if path.scheme or path.netloc or tool not in TOOLS:
        return False
    if tool == "sabnzbd":
        fields = parse_qsl(body.decode(), keep_blank_values=True)
        ask = dict(fields)
        return method == "POST" and len(ask) == len(fields) and set(ask) <= {"mode", "name", "value", "limit", "del_files", "output"} and (ask.get("mode"), ask.get("name")) in SAB
    if not re.fullmatch(ALLOWED[tool].get(method, "(?!)"), path.path):
        return False
    return path.path != "command" or json.loads(body).get("name") in COMMANDS


def ask(tool, method, path, body):
    """Returns what the tool says, and how it went."""
    try:
        if not allowed(tool, method, path, body):
            return 403, b'{"message": "The app may not do this from away."}'
    except (ValueError, AttributeError):
        return 400, b'{"message": "Unexpected request."}'
    address, key = TOOLS[tool]
    if tool == "sabnzbd":
        request = urllib.request.Request(address, body + b"&output=json&apikey=" + key.encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    else:
        request = urllib.request.Request(address + path, body or None, {"X-Api-Key": key, "Content-Type": "application/json"}, method=method)
    try:
        with DIRECT.open(request, timeout=55) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except OSError:
        return 502, b'{"message": "It does not answer. It may still be starting."}'


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay)


class Phone:
    def __init__(self, key, first):
        mine = os.urandom(16)
        self.greeting, self.talk = HELLO + mine, Conversation(key, first, mine)


class Link:
    """The NAS's connection to the relay, shared by all your iPhones."""
    def __init__(self, socket, key):
        self.socket, self.key, self.phones, self.jobs, self.heard = socket, key, {}, set(), time.monotonic()

    async def listen(self):
        while True:
            message = await self.socket.receive()
            self.heard = time.monotonic()
            if message and len(message) >= 4:
                await self.take(message[:4], message[4:])

    async def take(self, number, message):
        kind, rest = message[:1], message[1:]
        if kind == HELLO and len(rest) == 16:
            if len(self.phones) >= PHONES:
                self.phones.pop(next(iter(self.phones)))
            phone = self.phones[number] = Phone(self.key, rest)
            await self.socket.send(number + phone.greeting)
        elif kind == SEALED and number in self.phones:
            phone = self.phones[number]
            try:
                request = phone.talk.unpack(rest)
                if request:
                    job = asyncio.create_task(self.answer(number, phone, *request))
                    self.jobs.add(job)
                    job.add_done_callback(self.jobs.discard)
            except (InvalidTag, ValueError, zlib.error):  # not sealed with our key, or tampered with
                del self.phones[number]
        else:
            self.phones.pop(number, None)

    async def answer(self, number, phone, head, body):
        try:
            tool, method, path = (str(head.get(name, "")) for name in ("tool", "method", "path"))
            status, reply = await asyncio.to_thread(ask, tool, method, path, body)
            if self.phones.get(number) is phone:
                for piece in phone.talk.pack({"id": head.get("id"), "status": status}, reply):  # nothing may come between the pieces
                    self.socket.write(2, number + piece)
                await self.socket.writer.drain()
        except (OSError, AttributeError):
            pass

    async def keep_alive(self, still_wanted):
        """Notices within seconds when the choice on the setup page changes, and within two minutes when the line is dead."""
        beat = 0
        while still_wanted():
            await asyncio.sleep(3)
            beat += 1
            if beat % 15 == 0:
                self.socket.write(9, b"")
            if time.monotonic() - self.heard > 120:
                raise Closed("The connection was lost.")

    async def run(self, still_wanted):
        listening, beating = asyncio.create_task(self.listen()), asyncio.create_task(self.keep_alive(still_wanted))
        try:
            done, _ = await asyncio.wait({listening, beating}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (listening, beating, *self.jobs):
                task.cancel()
            await asyncio.gather(listening, beating, return_exceptions=True)
            self.socket.close()


# ---------------------------------------------------------------- the choice made on the setup page

def choice():
    try:
        with open(os.path.join(STATE, "choice.json")) as file:
            made = json.load(file)
        key = unpack(made["key"])
        return (made["relay"], key) if len(key) == 32 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def tell(state, text=""):
    """The setup page shows this."""
    path = os.path.join(STATE, "status.json")
    try:
        with open(path + ".new", "w") as file:
            json.dump({"state": state, "text": text}, file)
        os.replace(path + ".new", path)
    except OSError as problem:
        print(problem, flush=True)
    print(state, text, flush=True)


async def main():
    tries, last, begun = 0, "nothing yet", None
    while True:
        chosen = choice()
        if chosen != last:
            tries, last = 0, chosen
            tell("off" if chosen is None else "connecting")
        if chosen is None:
            await asyncio.sleep(3)
            continue
        relay, key = chosen
        wait, begun = 0, None
        try:
            socket = await Socket.call(relay + "/v1/nas", room(key))
            begun = time.monotonic()
            tell("connected")
            await Link(socket, key).run(lambda: choice() == chosen)
        except (Closed, OSError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError) as problem:
            wait = getattr(problem, "wait", 0)
            tell("waiting", str(problem) if isinstance(problem, Closed) else "The relay can't be reached.")
        # Longer each time, and never all at once after the relay was away.
        tries = 1 if begun and time.monotonic() - begun > 60 else tries + 1
        pause = random.uniform(0.5, 1) * max(wait, min(300, 2 ** tries))
        while pause > 0 and choice() == chosen:
            await asyncio.sleep(min(3, pause))
            pause -= 3


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    asyncio.run(main())
