"""The setup page: test the accounts, configure the tools, count the library, show the QR code."""
import hmac
import json
import os
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jellyfin
import tools
from library import Library
from qrcodegen import QrCode
from tools import ENV, Problem, RADARR, SONARR

CODE = ENV["SETUP_CODE"]
IDLE = 3 * 60 * 60  # switch off if forgotten
HERE = os.path.dirname(os.path.abspath(__file__))
NAMING = threading.Lock()
TV = {"on": jellyfin.ON, "url": ENV["JELLYFIN_URL"], "problem": ""}
with open(os.path.join(HERE, "links.json")) as file:  # each is shown once it is filled in
    LINKS = {name: link for name, link in json.load(file).items() if link.startswith("https://")}
FIELDS = ("provider", "host", "user", "password", "connections", "indexerUrl", "indexerKey", "tmdb", "subUser", "subPassword", "languages", "keepFree", "locale", "away")
LIBRARIES = {"movies": Library(RADARR), "shows": Library(SONARR)}


class Job:
    """One setup run. The page polls it."""
    def __init__(self):
        self.lock, self.steps, self.state, self.error = threading.Lock(), [], "idle", ""

    def step(self, text):
        self.steps.append({"text": text, "note": ""})

    def note(self, text):
        self.steps[-1]["note"] = text

    def start(self, work, *args):
        with self.lock:
            if self.state == "running":
                raise Problem("Setup is already running.")
            self.steps, self.state, self.error = [], "running", ""
        threading.Thread(target=self.run, args=(work, args), daemon=True).start()

    def run(self, work, args):
        try:
            work(*args)
            self.state = "done"
        except Problem as problem:
            self.error, self.state = str(problem), "failed"
        except Exception:
            traceback.print_exc()
            self.error, self.state = "Something unexpected went wrong. It is safe to press Set up again.", "failed"


JOB = Job()


def set_up(form):
    keep = tools.configured()
    JOB.step("Checking your accounts")
    port = url = None
    connections, free = number(form["connections"], 1, 500, "connections"), number(form["keepFree"], 1, 100_000, "GB to keep free")
    other = form["provider"] and "provider" in keep and (form["provider"] != keep["provider"] or form["host"] and tools.news_server(form["provider"], form["host"])[1] != keep["host"])
    if form["user"] or form["password"] or other or not keep["usenet"]:
        port = tools.test_usenet(form["provider"], form["host"], form["user"], form["password"])
    if form["indexerKey"] or not keep["indexer"]:
        url = tools.test_indexer(form["indexerUrl"], form["indexerKey"])
    if form["tmdb"] or not keep["tmdb"]:
        tools.test_tmdb(form["tmdb"])
        tools.save_tmdb(form["tmdb"])
    if jellyfin.ON and (form["subUser"] or form["subPassword"]):
        jellyfin.test_subtitles(form["subUser"], form["subPassword"], form["locale"])
        jellyfin.save_subtitles(form["subUser"], form["subPassword"], form["languages"])
    elif jellyfin.ON and jellyfin.languages():
        jellyfin.save_subtitles("", "", form["languages"])

    JOB.step("Setting up the downloader")
    tools.wait_sab()
    tools.configure_sab(free)
    if port:
        tools.configure_usenet(form["provider"], form["host"], form["user"], form["password"], port, connections)
    elif connections:
        tools.change_connections(connections)

    for arr, label in ((RADARR, "movies"), (SONARR, "TV shows")):
        JOB.step(f"Setting up {label}")
        arr.wait()
        tools.configure_arr(arr)
        if url:
            tools.configure_indexer(arr, "Indexer", url, form["indexerKey"])

    if jellyfin.ON:
        JOB.step("Setting up Jellyfin for your TV")
        try:
            jellyfin.set_up(form["locale"])
            TV["problem"] = ""
        except Exception as problem:  # downloads work without it, so carry on and say so at the end
            traceback.print_exc()
            TV["problem"] = str(problem) if isinstance(problem, Problem) else "Something unexpected went wrong."
            JOB.note("Not ready yet. " + TV["problem"])
    if form["away"] == "relay" and "relay" in LINKS:
        JOB.step("Connecting to the relay")
        tools.choose_relay(LINKS["relay"])
        wait_for_relay()
    elif form["away"] == "save":
        tools.forget_away()
    scan()


def wait_for_relay():
    for _ in range(40):
        now = tools.away()
        if now["state"] == "connected":
            return
        time.sleep(0.5)
    JOB.note(f"Not connected yet. {now['text']} Your NAS keeps trying by itself.".replace("  ", " "))


def scan():
    for key, label in (("movies", "movies"), ("shows", "shows")):
        JOB.step(f"Finding {label} you already own")
        LIBRARIES[key].scan(lambda at, total: JOB.note(f"{at} of {total}"))
    count()


def count():
    JOB.step("Counting files")
    parts = []
    for key in LIBRARIES:
        have, _ = LIBRARIES[key].count(lambda at, total: JOB.note(f"{key}: {at} of {total}"))
        parts.append(f"{have} {key if have != 1 else key[:-1]}")
    JOB.note(" and ".join(parts) + " marked as owned")
    name_titles()


def name_titles():
    """Runs on its own, also after the page is switched off, so nobody has to wait for it."""
    def work():
        with NAMING:
            try:
                jellyfin.name_titles()
            except Exception:
                traceback.print_exc()
    if jellyfin.ON and not TV["problem"]:
        threading.Thread(target=work).start()


def resolve(answers):
    JOB.step("Adding your choices")
    for key, library in LIBRARIES.items():
        library.resolve(answers.get(key, {}))
    count()


def qr_svg(text, label):
    code = QrCode.encode_text(text, QrCode.Ecc.LOW)
    size = code.get_size()
    path = "".join(f"M{x},{y}h1v1h-1z" for y in range(size) for x in range(size) if code.get_module(x, y))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 -4 {size + 8} {size + 8}" shape-rendering="crispEdges" '
            f'role="img" aria-label="{label}"><path fill="#fff" d="M-4-4h{size + 8}v{size + 8}h-{size + 8}z"/><path d="{path}"/></svg>')


def field(data, name, limit=500):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > limit:
        raise Problem("One of the fields is too long.")
    return value.strip()


def number(text, low, high, what):
    """An empty box means: keep it as it is."""
    if not text:
        return None
    if not text.isdecimal() or not low <= int(text) <= high:
        raise Problem(f"The number of {what} must be between {low} and {high}.")
    return int(text)


def test(data):
    kind = data.get("kind")
    if kind == "usenet":
        port = tools.test_usenet(field(data, "provider"), field(data, "host"), field(data, "user"), field(data, "password"))
        return f"Signed in, over a secure connection (port {port})."
    if kind == "indexer":
        tools.test_indexer(field(data, "indexerUrl"), field(data, "indexerKey"))
        return "The indexer accepted your key."
    if kind == "subtitles":
        return f"OpenSubtitles accepted your account. It allows {jellyfin.test_subtitles(field(data, 'subUser'), field(data, 'subPassword'), field(data, 'locale'))} downloads a day."
    tools.test_tmdb(field(data, "tmdb"))
    return "TMDB accepted your key."


class Page(BaseHTTPRequestHandler):
    server_version, sys_version = "MediaGrab", ""
    timeout = 60

    def route(self):
        """Every address starts with the one-time code, so others on the network cannot open it."""
        self.server.last_used = time.time()
        code, _, rest = self.path.split("?")[0].lstrip("/").partition("/")
        if not hmac.compare_digest(code.encode(), CODE.encode()):
            self.send(404, "Open this page with the link from Set Up NAS.", "text/plain")
            return None
        return rest

    def send(self, status, body, kind="application/json"):
        data = (json.dumps(body) if kind == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        rest = self.route()
        if rest is None:
            return
        if rest == "":
            with open(os.path.join(HERE, "page.html"), encoding="utf-8") as file:
                self.send(200, file.read(), "text/html")
        elif rest == "status":
            self.send(200, {
                "state": JOB.state, "steps": JOB.steps, "error": JOB.error, "nas": ENV["NAS_NAME"], "tv": TV, "plex": bool(ENV.get("WITH_PLEX")),
                "links": LINKS, "away": tools.away(), "folders": [ENV["MOVIES_DIR"], ENV["SHOWS_DIR"]],
                "providers": {key: {"name": name, "connections": most} for key, (name, _, most) in tools.PROVIDERS.items()}, "languages": jellyfin.LANGUAGES,
                "others": [os.path.basename(path) for library in LIBRARIES.values() for path in library.others],
                "have": {**tools.configured(), "subtitles": jellyfin.subtitles_saved()} if JOB.state != "running" else {},
                "library": {key: library.report() for key, library in LIBRARIES.items()} if JOB.state == "done" else {},
            })
        elif rest == "qr" and JOB.state == "done":
            self.send(200, qr_svg(tools.pairing(), "Pairing code"), "image/svg+xml")
        elif rest == "qr-app" and "app" in LINKS:
            self.send(200, qr_svg(LINKS["app"], "Code for the App Store"), "image/svg+xml")
        else:
            self.send(404, {"error": "Not found"})

    def do_POST(self):
        rest = self.route()
        if rest is None:
            return
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 2_000_000 or self.headers.get("Content-Type") != "application/json":
                raise Problem("Unexpected request.")
            data = json.loads(self.rfile.read(size) or b"{}")
            if rest == "test":
                self.send(200, {"ok": test(data)})
            elif rest == "setup":
                JOB.start(set_up, {k: field(data, k) for k in FIELDS})
                self.send(200, {"ok": True})
            elif rest == "resolve":
                JOB.start(resolve, data)
                self.send(200, {"ok": True})
            elif rest == "new-code" and JOB.state == "done" and "relay" in LINKS and tools.away()["on"]:
                tools.choose_relay(LINKS["relay"], new_code=True)
                self.send(200, {"ok": True})
            elif rest == "finish":
                self.send(200, {"ok": True})
                threading.Thread(target=self.server.shutdown).start()
            else:
                self.send(404, {"error": "Not found"})
        except Problem as problem:
            self.send(400, {"error": str(problem)})
        except (ValueError, AttributeError, TypeError):
            self.send(400, {"error": "Unexpected request."})

    def log_message(self, *_):  # addresses contain the one-time code
        pass


def switch_off_when_idle(server):
    while time.time() - server.last_used < IDLE or JOB.state == "running":
        time.sleep(30)
    server.shutdown()


if __name__ == "__main__":
    server = ThreadingHTTPServer(("", 8099), Page)
    server.daemon_threads, server.last_used = True, time.time()
    threading.Thread(target=switch_off_when_idle, args=(server,), daemon=True).start()
    print("Setup page is ready", flush=True)
    server.serve_forever()
    print("Setup page switched off", flush=True)
