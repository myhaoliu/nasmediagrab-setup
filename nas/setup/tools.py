"""Talks to the Usenet provider, the indexer, TMDB and the three download tools."""
import json
import os
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ENV = os.environ
MOVIES = "/library/" + ENV["MOVIES"]
SHOWS = "/library/" + ENV["SHOWS"]

# Name, news server and connections to start with. Addresses are from each provider's own help pages; all of
# them take 563 and 443. Everyone else types the address from the welcome email.
PROVIDERS = {
    "newshosting": ("Newshosting", "news.newshosting.com", 30),
    "eweka": ("Eweka", "news.eweka.nl", 20),
    "usenetserver": ("UsenetServer", "news.usenetserver.com", 20),
    "easynews": ("Easynews", "news.easynews.com", 20),
    "newsdemon": ("NewsDemon", "news.newsdemon.com", 20),
    "other": ("your Usenet provider", "", 20),
}

# Programs have no place in a movie or show download.
UNWANTED = "exe,com,bat,cmd,scr,msi,vbs,js,jar,lnk,ps1,apk,iso"


class Problem(Exception):
    """Something the person can act on. The text is shown to them as is."""


def request(url, data=None, headers=None, method=None, timeout=60):
    """Return (status, body). Never raises for HTTP errors, and never leaks the URL (it can hold a key)."""
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "MediaGrab", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, ssl.SSLError):
            raise Problem("The secure connection was refused. Check the NAS date and time, then try again.") from None
        raise Problem("No answer. Check the address and the NAS's internet connection.") from None


# ---------------------------------------------------------------- the three accounts

def news_server(provider, host):
    """Return (name for messages, address, ports to try). Someone may type nntps://news.example.com:563."""
    if not provider:
        raise Problem("Choose your Usenet provider.")
    name, known, _ = PROVIDERS.get(provider) or PROVIDERS["other"]
    if known:
        return name, known, (563, 443)  # some networks block 563
    host, _, port = re.sub(r"^[a-z]+://", "", host.strip().lower()).rstrip("/").partition(":")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        raise Problem("Enter the news server's address from your provider's welcome email, such as news.example.com.")
    if port and not (port.isdigit() and 0 < int(port) < 65536):
        raise Problem("The part after the colon must be a port number, such as 563.")
    return name, host, (int(port),) if port else (563, 443)


def test_usenet(provider, host, username, password):
    """Sign in to the news server. Returns the port that worked."""
    name, host, ports = news_server(provider, host)
    if not username or not password:
        raise Problem(f"Enter the username and password for {name}.")
    if re.search(r"[\r\n]", username + password):
        raise Problem("The username or password contains a line break. Type it again.")
    last = None
    for port in ports:
        try:
            with socket.create_connection((host, port), timeout=15) as raw, \
                    ssl.create_default_context().wrap_socket(raw, server_hostname=host) as line:
                stream = line.makefile("rwb")

                def ask(command=None):
                    if command:
                        stream.write(command.encode() + b"\r\n")
                        stream.flush()
                    return stream.readline().decode("utf-8", "replace").strip()

                greeting = ask()
                if not greeting.startswith("20"):
                    raise Problem(f"The news server of {name} is busy or refused the connection. Try again in a few minutes.")
                answer = ask("AUTHINFO USER " + username)
                if answer.startswith("381"):
                    answer = ask("AUTHINFO PASS " + password)
                if answer.startswith("281"):
                    ask("QUIT")
                    return port
                if answer.startswith("502"):
                    raise Problem("The username and password are right, but access was refused. The plan may be inactive, or in use elsewhere.")
                raise Problem(f"The news server of {name} did not accept that username and password. "
                              "Use the ones from the welcome email; they can differ from the website login.")
        except (OSError, ssl.SSLError) as error:
            last = error
    if isinstance(last, ssl.SSLCertVerificationError) and "ostname" in str(last):
        raise Problem(f"A server answered at {host}, but under another name. Check the address in the welcome email.")
    if isinstance(last, ssl.SSLError):
        raise Problem(f"Could not make a secure connection to {host}. Check the address, and the NAS's date and time.")
    raise Problem(f"Could not reach {host}. Check the address and the NAS's internet connection.")


def clean_indexer_url(url):
    url = (url or "").strip().rstrip("/")
    url = re.sub(r"/api$", "", url)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise Problem("The indexer address must start with https://")
    return url


def test_indexer(url, key):
    url = clean_indexer_url(url)
    if not key:
        raise Problem("Enter the indexer's API key. It is on your profile or account page there.")
    query = urllib.parse.urlencode({"t": "search", "cat": "2000", "limit": 1, "apikey": key})
    status, body = request(f"{url}/api?{query}", timeout=30)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise Problem("That address answered, but not like an indexer. Check the address.") from None
    if root.tag == "error":
        code = root.get("code", "")
        if code.startswith("1"):
            raise Problem("The indexer did not accept that key. Copy it again, and check that your plan includes API access.")
        raise Problem("The indexer said: " + root.get("description", "unknown error")[:200])
    if status != 200:
        raise Problem(f"The indexer answered with error {status}. Try again later.")
    return url


def tmdb_auth(key):
    """TMDB hands out a short 'API key' and a long 'read access token'. Accept either."""
    return ({}, {"api_key": key}) if re.fullmatch(r"[0-9a-f]{32}", key) else ({"Authorization": "Bearer " + key}, {})


def test_tmdb(key):
    if not key or re.search(r"\s", key):
        raise Problem("Paste the TMDB key: Settings > API on themoviedb.org.")
    headers, query = tmdb_auth(key)
    status, _ = request("https://api.themoviedb.org/3/configuration?" + urllib.parse.urlencode(query), headers=headers, timeout=20)
    if status in (401, 403):
        raise Problem("TMDB did not accept that key. Copy it again from Settings > API.")
    if status != 200:
        raise Problem(f"TMDB answered with error {status}. Try again later.")


# ---------------------------------------------------------------- Radarr and Sonarr

class Arr:
    def __init__(self, name, port, key):
        self.name, self.base, self.key = name, f"http://{name}:{port}", key

    def call(self, path, data=None, method=None, timeout=90):
        status, body = request(
            f"{self.base}/api/v3/{path}", json.dumps(data).encode() if data is not None else None,
            {"X-Api-Key": self.key, "Content-Type": "application/json"}, method, timeout)
        try:
            reply = json.loads(body) if body else None
        except ValueError:
            reply = None
        if status >= 400:
            if isinstance(reply, list) and reply:
                message = "; ".join(str(item.get("errorMessage", "")) for item in reply)
            else:
                message = (reply or {}).get("message") or f"error {status}"
            raise Problem(f"{self.name.capitalize()}: {message[:300]}")
        return reply

    def wait(self, seconds=300):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if self.call("system/status", timeout=10):
                    return
            except Problem:
                pass
            time.sleep(2)
        raise Problem(f"{self.name.capitalize()} did not start. Wait a minute, then press Set up again.")

    def upsert(self, kind, item):
        """Create it, or update the one with the same name. Makes every step safe to repeat."""
        old = next((x for x in self.call(kind) if x["name"] == item["name"]), None)
        if old:
            return self.call(f"{kind}/{old['id']}", {**item, "id": old["id"]}, "PUT")
        return self.call(kind, item, "POST")

    def from_schema(self, kind, implementation, name, fields, **settings):
        item = next(x for x in self.call(f"{kind}/schema") if x["implementation"] == implementation)
        item.pop("presets", None)
        for field in item["fields"]:
            if field["name"] in fields:
                field["value"] = fields[field["name"]]
        return {**item, "name": name, **settings}

    def change(self, path, **settings):
        self.call(path, {**self.call(path), **settings}, "PUT")

    def profile(self, name, allowed, cutoff, upgrade):
        item = self.call("qualityprofile/schema")
        for entry in item["items"]:
            label = entry.get("name") or entry["quality"]["name"]
            entry["allowed"] = label in allowed
            for quality in entry["items"]:
                quality["allowed"] = entry["allowed"]
            if label == cutoff:
                item["cutoff"] = entry.get("id") or entry["quality"]["id"]
        return self.upsert("qualityprofile", {**item, "name": name, "upgradeAllowed": upgrade})["id"]


RADARR = Arr("radarr", 7878, ENV["RADARR_KEY"])
SONARR = Arr("sonarr", 8989, ENV["SONARR_KEY"])
HD = {"HDTV-1080p", "WEB 1080p", "Bluray-1080p"}
UHD = {"WEB 2160p", "Bluray-2160p"}


def configure_arr(arr):
    """Everything except the indexer. Returns nothing; safe to repeat."""
    movies = arr is RADARR
    root = MOVIES if movies else SHOWS
    if not any(x["path"].rstrip("/") == root for x in arr.call("rootfolder")):
        arr.call("rootfolder", {"path": root}, "POST")

    category = "movieCategory" if movies else "tvCategory"
    arr.upsert("downloadclient", arr.from_schema(
        "downloadclient", "Sabnzbd", "SABnzbd",
        {"host": "sabnzbd", "port": 8080, "apiKey": ENV["SABNZBD_KEY"], category: "movies" if movies else "tv"},
        enable=True, removeCompletedDownloads=True, removeFailedDownloads=True))

    # 1080p: take one and stop. 4K: take 1080p if that is all there is, replace it once when 4K appears.
    arr.profile("1080p", HD, "WEB 1080p", False)
    arr.profile("4K", HD | UHD, "WEB 2160p", True)

    # New downloads only. The year keeps two shows with the same name in separate folders.
    rename = {"renameMovies": True} if movies else {"renameEpisodes": True, "seriesFolderFormat": "{Series TitleYear}"}
    arr.change("config/naming", **rename)
    arr.change("config/mediamanagement", downloadPropersAndRepacks="doNotUpgrade", minimumFreeSpaceWhenImporting=10240)
    arr.change("config/host", authenticationMethod="forms", authenticationRequired="enabled",
               username="mediagrab", password=ENV["WEB_PASSWORD"], passwordConfirmation=ENV["WEB_PASSWORD"],
               analyticsEnabled=False)


def configure_indexer(arr, name, url, key):
    arr.upsert("indexer", arr.from_schema(
        "indexer", "Newznab", name, {"baseUrl": url, "apiKey": key},
        enableRss=True, enableAutomaticSearch=True, enableInteractiveSearch=True))


# ---------------------------------------------------------------- SABnzbd

def sab(mode, **fields):
    data = urllib.parse.urlencode({"mode": mode, "output": "json", "apikey": ENV["SABNZBD_KEY"], **fields}).encode()
    status, body = request("http://sabnzbd:8080/api", data)
    try:
        reply = json.loads(body)
    except ValueError:
        reply = {}
    if status != 200 or reply.get("status") is False or reply.get("error"):
        raise Problem("SABnzbd: " + str(reply.get("error") or f"error {status}")[:200])
    return reply


def wait_sab(seconds=300):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if sab("get_config", section="misc"):
                return
        except Problem:
            pass
        time.sleep(2)
    raise Problem("SABnzbd did not start. Wait a minute, then press Set up again.")


def gigabytes(text):
    """SABnzbd writes 200G. Returns 200, or 0 if nothing is set."""
    match = re.fullmatch(r"\s*([\d.]+)\s*([KMGTP]?)B?\s*", str(text or "").upper())
    return round(float(match[1]) * {"": 1 / 1024 ** 3, "K": 1 / 1024 ** 2, "M": 1 / 1024, "G": 1, "T": 1024, "P": 1024 ** 2}[match[2]]) if match else 0


def keep_free():
    """Downloads pause when less than this many GB is left. First time: a tenth of the disk, at most 200."""
    saved = gigabytes(sab("get_config", section="misc")["config"]["misc"].get("download_free"))
    if saved:
        return saved
    disk = os.statvfs(MOVIES)
    return max(5, min(200, disk.f_blocks * disk.f_frsize // 1024 ** 3 // 10))


def configure_sab(free=None):
    free = f"{free or keep_free()}G"
    settings = {
        "username": "mediagrab", "password": ENV["WEB_PASSWORD"],
        "download_free": free, "complete_free": free, "fulldisk_autoresume": 1,
        "no_dupes": 4, "no_smart_dupes": 4,  # tag repeats
        "cache_limit": "1G", "check_new_rel": 0,
        "unwanted_extensions": UNWANTED, "action_on_unwanted_extensions": 2,
    }
    for keyword, value in settings.items():
        sab("set_config", section="misc", keyword=keyword, value=value)
    sab("get_cats")  # makes SABnzbd create its default categories now, not later over ours
    for category in ("movies", "tv"):
        sab("set_config", section="categories", keyword=category, name=category, dir=category)


def news_servers():
    return sab("get_config", section="servers")["config"].get("servers") or []


def configure_usenet(provider, host, username, password, port, connections=None):
    """One provider at a time: a new one replaces the last. Servers someone added in SABnzbd itself stay."""
    provider = provider if provider in PROVIDERS else "other"
    name, host, _ = news_server(provider, host)
    sab("set_config", section="servers", keyword=provider, name=provider, displayname=host if provider == "other" else name,
        host=host, port=port, ssl=1, ssl_verify=3, username=username, password=password,
        connections=connections or PROVIDERS[provider][2], enable=1)
    for server in news_servers():
        if server["name"] in PROVIDERS and server["name"] != provider:
            sab("del_config", section="servers", keyword=server["name"])


def change_connections(connections):
    for server in news_servers():
        if server["name"] in PROVIDERS:
            sab("set_config", section="servers", keyword=server["name"], connections=connections)


def configured():
    """What a previous run already filled in, so blanks can mean 'keep it'."""
    have = {"usenet": False, "indexer": False, "tmdb": bool(read_tmdb())}
    try:
        servers = news_servers()
        have["usenet"] = bool(servers)
        have["keepFree"] = keep_free()
        ours = next((x for x in servers if x["name"] in PROVIDERS), None)
        if ours:
            have.update(provider=ours["name"], host=ours["host"], connections=int(ours["connections"]))
    except Problem:
        pass
    try:
        have["indexer"] = bool(RADARR.call("indexer")) and bool(SONARR.call("indexer"))
    except Problem:
        pass
    return have


def read_tmdb():
    try:
        with open("/state/tmdb") as file:
            return file.read().strip()
    except OSError:
        return ""


def save_tmdb(key):
    write_private("/state/tmdb", key)


def write_private(path, text):
    """All at once, so nobody reads half of it."""
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
    os.replace(path + ".new", path)


# Away from home. The helper (away/away.py) runs next door: it reads the choice and writes down how it goes.
def read_away(name):
    try:
        with open(f"/away/{name}.json") as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def choose_relay(link, new_code=False):
    """The key is made here and only leaves inside the code on the page. The relay never gets it."""
    made, relay = read_away("choice"), "wss://" + link.removeprefix("https://").rstrip("/")
    if new_code or not made or made["relay"] != relay:
        forget_away("status")
        write_private("/away/choice.json", json.dumps({"relay": relay, "key": secrets.token_urlsafe(32)}))


def forget_away(name="choice"):
    try:
        os.remove(f"/away/{name}.json")
    except FileNotFoundError:
        pass


def away():
    """For the page: whether the relay was chosen, and how it goes."""
    return {"on": True, "state": "connecting", "text": "", **(read_away("status") or {})} if read_away("choice") else {"on": False}


def pairing():
    """What the QR code tells the app."""
    made = read_away("choice")
    return json.dumps({
        "mediagrab": 1, "name": ENV["NAS_NAME"], "hosts": ENV["NAS_ADDRESSES"].split(","),
        "radarr": [int(ENV["RADARR_PORT"]), ENV["RADARR_KEY"]],
        "sonarr": [int(ENV["SONARR_PORT"]), ENV["SONARR_KEY"]],
        "sabnzbd": [int(ENV["SABNZBD_PORT"]), ENV["SABNZBD_KEY"]],
        "tmdb": read_tmdb(), **({"away": [made["relay"], made["key"]]} if made else {}),
    }, separators=(",", ":"))
