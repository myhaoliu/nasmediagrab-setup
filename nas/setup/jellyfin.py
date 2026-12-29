"""Sets up Jellyfin, which plays the library on the TV. Optional: ON says whether it was chosen."""
import json
import os
import re
import time

from library import MOVIE_FOLDERS, SHOW_FOLDERS, beside
from tools import ENV, MOVIES, RADARR, SHOWS, SONARR, Problem, request

ON = bool(ENV.get("WITH_JELLYFIN"))
BASE = "http://jellyfin:8096/"
VIEWER = "Home"  # what you pick on the TV
KEY_FILE, GPU_FILE, LANGUAGES_FILE = "/state/jellyfin", "/state/gpu", "/state/subtitles"
# Jellyfin's codes. "zho" gives Simplified Chinese. Tested one by one: each is fetched once and recognized afterwards.
# Left out on purpose: Greek and Brazilian Portuguese. Jellyfin files those under names the add-on cannot handle,
# so it would fetch the same subtitles again every day and use up the account's downloads.
LANGUAGES = {
    "ara": "Arabic", "bul": "Bulgarian", "zho": "Chinese (Simplified)", "hrv": "Croatian", "ces": "Czech", "dan": "Danish", "nld": "Dutch",
    "eng": "English", "est": "Estonian", "fin": "Finnish", "fra": "French", "deu": "German", "heb": "Hebrew", "hin": "Hindi",
    "hun": "Hungarian", "ind": "Indonesian", "ita": "Italian", "jpn": "Japanese", "kor": "Korean", "lav": "Latvian", "lit": "Lithuanian",
    "msa": "Malay", "nor": "Norwegian", "fas": "Persian", "pol": "Polish", "por": "Portuguese (Portugal)",
    "ron": "Romanian", "rus": "Russian", "srp": "Serbian", "slk": "Slovak", "slv": "Slovenian", "spa": "Spanish", "swe": "Swedish",
    "tam": "Tamil", "tel": "Telugu", "tha": "Thai", "tur": "Turkish", "ukr": "Ukrainian", "vie": "Vietnamese",
}
ADDON = "4b9ed42f-5185-48b5-9803-6ff2989014c4"  # Jellyfin's OpenSubtitles add-on, which install.sh puts there
ME = 'MediaBrowser Client="MediaGrab", Device="Setup page", DeviceId="mediagrab-setup", Version="1"'


def ask(path, data=None, method=None, token=""):
    return request(BASE + path, json.dumps(data).encode() if data is not None else None,
                   {"Authorization": ME + (f', Token="{token}"' if token else ""), "Content-Type": "application/json"}, method, 90)


def call(path, data=None, method=None, token=""):
    status, body = ask(path, data, method, token)
    if status >= 400:
        raise Problem(f"Jellyfin answered with error {status}.")
    try:
        return json.loads(body) if body else None
    except ValueError:
        return None


def wait(seconds=300):
    end = time.time() + seconds
    while time.time() < end:
        try:
            info = call("System/Info/Public")
            if info and info.get("Version"):
                return info
        except Problem:  # it answers with errors while it is starting
            pass
        time.sleep(2)
    raise Problem("Jellyfin did not start.")


def first_time(locale):
    """The questions Jellyfin normally asks in the browser. Titles and descriptions follow the browser's language, such as de-AT."""
    match = re.fullmatch(r"([a-z]{2})(?:-[A-Za-z]{4})?(?:-([A-Z]{2}))?", locale)
    language, country = (match[1], match[2] or "US") if match else ("en", "US")
    call("Startup/Configuration", {"ServerName": ENV["NAS_NAME"], "UICulture": "en-US", "MetadataCountryCode": country, "PreferredMetadataLanguage": language})
    call("Startup/User")  # makes the first account, which the next line names
    call("Startup/User", {"Name": "mediagrab", "Password": ENV["WEB_PASSWORD"]})
    call("Startup/RemoteAccess", {"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False})
    call("Startup/Complete", {})


def sign_in():
    """A lasting key, made once and kept with the other keys."""
    try:
        with open(KEY_FILE) as file:
            key = file.read().strip()
        call("System/Info", token=key)
        return key
    except (OSError, Problem):
        pass
    token = call("Users/AuthenticateByName", {"Username": "mediagrab", "Pw": ENV["WEB_PASSWORD"]})["AccessToken"]
    keys = lambda: [x["AccessToken"] for x in call("Auth/Keys", token=token)["Items"] if x["AppName"] == "MediaGrab"]
    if not keys():
        call("Auth/Keys?app=MediaGrab", {}, token=token)
    key = keys()[0]
    with open(os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(key)
    return key


def ready(locale=""):
    if not wait().get("StartupWizardCompleted"):
        first_time(locale)
    return sign_in()


def users(key):
    """'mediagrab' can change settings and stays hidden. 'Home' needs no password, can only watch, and only at home.
    With an OpenSubtitles account 'Home' may also fetch other subtitles, for when some are out of step."""
    people = {x["Name"]: x for x in call("Users", token=key)}
    if VIEWER not in people:
        people[VIEWER] = call("Users/New", {"Name": VIEWER}, token=key)
        rights = {"IsAdministrator": False, "IsHidden": False, "EnableContentDeletion": False, "EnableRemoteAccess": False,
                  "EnableAllFolders": True, "EnableCollectionManagement": False}
        people[VIEWER]["Policy"].update(rights, EnableSubtitleManagement=None)  # None: not saved yet
    if people[VIEWER]["Policy"]["EnableSubtitleManagement"] != bool(languages()):
        call(f"Users/{people[VIEWER]['Id']}/Policy", {**people[VIEWER]["Policy"], "EnableSubtitleManagement": bool(languages())}, token=key)
    if "mediagrab" in people and not people["mediagrab"]["Policy"]["IsHidden"]:
        call(f"Users/{people['mediagrab']['Id']}/Policy", {**people["mediagrab"]["Policy"], "IsHidden": True}, token=key)


def libraries(key):
    """The same folders the download tools count. Nothing else in the shared folder is added."""
    there = {x["Name"]: x for x in call("Library/VirtualFolders", token=key)}
    for name, kind, root, pattern in (("Movies", "movies", MOVIES, MOVIE_FOLDERS), ("Shows", "tvshows", SHOWS, SHOW_FOLDERS)):
        folders = [path for path in [root, *beside(root, pattern)] if os.access(path, os.R_OK | os.X_OK)]
        if name not in there:
            # Radarr and Sonarr say when something changes, so there is no need to watch thousands of folders.
            options = {"PathInfos": [{"Path": path} for path in folders], "EnableRealtimeMonitor": False, "SaveLocalMetadata": False,
                       "EnableTrickplayImageExtraction": False, "EnableChapterImageExtraction": False}
            call(f"Library/VirtualFolders?name={name}&collectionType={kind}&refreshLibrary=false", {"LibraryOptions": options}, token=key)
            continue
        for path in folders:
            if path not in there[name]["Locations"]:
                call("Library/VirtualFolders/Paths?refreshLibrary=false", {"Name": name, "PathInfo": {"Path": path}}, token=key)
    call("Library/Refresh", {}, token=key)


def video_chip(key):
    """install.sh tried the NAS's video chip and wrote down what it can do. Without it, only the processor converts."""
    try:
        with open(GPU_FILE) as file:
            works = file.read().split()
    except OSError:
        works = []
    settings = call("System/Configuration/encoding", token=key)
    settings.update({"HardwareAccelerationType": "vaapi" if works else "none", "VaapiDevice": "/dev/dri/renderD128", "HardwareDecodingCodecs": works,
                     "EnableHardwareEncoding": bool(works), "EnableDecodingColorDepth10Hevc": "hevc" in works,
                     "AllowHevcEncoding": False, "AllowAv1Encoding": False, "EnableTonemapping": False, "EnableVppTonemapping": False})
    call("System/Configuration/encoding", settings, token=key)


# ---------------------------------------------------------------- subtitles

def test_subtitles(user, password, locale=""):
    if not user or not password:
        raise Problem("Enter your OpenSubtitles username and password.")
    if "@" in user:
        raise Problem("Use your OpenSubtitles username here, not your email address.")
    status, body = ask("Jellyfin.Plugin.OpenSubtitles/ValidateLoginInfo", {"Username": user, "Password": password}, token=ready(locale))
    try:
        reply = json.loads(body)
    except ValueError:
        reply = {}
    if status == 200:
        return reply.get("Downloads") or 0
    if status == 404:
        raise Problem("The subtitle add-on is missing. Run Set Up NAS again. To set up the rest now, leave the subtitle boxes empty.")
    said = str(reply.get("Message", ""))
    if status == 401 and ("invalid" in said.lower() or said.startswith("401")):
        raise Problem("OpenSubtitles did not accept that username and password. Use the ones for opensubtitles.com, not .org.")
    raise Problem("OpenSubtitles did not answer as expected. Try again later, or leave the subtitle boxes empty for now." + (f" It said: {said[:200]}" if said else ""))


def languages():
    """The ones chosen on the setup page. Empty means no subtitle downloads."""
    try:
        with open(LANGUAGES_FILE) as file:
            return [x for x in file.read().split() if x in LANGUAGES]
    except OSError:
        return []


def subtitles_saved():
    """The chosen languages, if the account that goes with them still works."""
    if not ON or not languages():
        return []
    try:
        account = call(f"Plugins/{ADDON}/Configuration", token=sign_in())
        return languages() if account.get("Username") and not account.get("CredentialsInvalid") else []
    except Problem:  # still starting, so this can't be checked now
        return languages()


def save_subtitles(user, password, chosen):
    """Without a name it keeps the account and only changes the languages."""
    if user:
        key = ready()
        account = call(f"Plugins/{ADDON}/Configuration", token=key)
        call(f"Plugins/{ADDON}/Configuration", {**account, "Username": user, "Password": password, "CredentialsInvalid": False}, token=key)
    with open(LANGUAGES_FILE, "w") as file:
        file.write(" ".join(dict.fromkeys(x for x in chosen.split(",") if x in LANGUAGES)))


def download_subtitles(key):
    """From now on Jellyfin looks for missing ones every day. Text subtitles only: the TV draws those itself, while
    picture subtitles are too much work for the NAS. They are kept in Jellyfin's own folder."""
    if not languages():
        return
    # Not the moment a file arrives (the two False below): Jellyfin then only knows its name, and could pick those of a remake.
    call("System/Configuration/subtitles", {"DownloadLanguages": languages(), "DownloadMovieSubtitles": False, "DownloadEpisodeSubtitles": False,
                                            "SkipIfEmbeddedSubtitlesPresent": False, "SkipIfAudioTrackMatches": False, "RequirePerfectMatch": False}, token=key)
    for library in call("Library/VirtualFolders", token=key):
        if library["Name"] in ("Movies", "Shows"):  # None: go by the settings above
            options = {**library["LibraryOptions"], "SubtitleDownloadLanguages": None, "SaveSubtitlesWithMedia": False}
            call("Library/VirtualFolders/LibraryOptions", {"Id": library["ItemId"], "LibraryOptions": options}, token=key)
    task = next(x for x in call("ScheduledTasks", token=key) if x["Key"] == "DownloadSubtitles")
    call(f"ScheduledTasks/Running/{task['Id']}", {}, token=key)


def tell_when_new(key):
    """New downloads and deletions reach the TV within a minute or two."""
    for arr, extra in ((RADARR, ("onMovieDelete", "onMovieFileDelete")), (SONARR, ("onSeriesDelete", "onEpisodeFileDelete"))):
        arr.upsert("notification", arr.from_schema(
            "notification", "MediaBrowser", "Jellyfin", {"host": "jellyfin", "port": 8096, "apiKey": key, "notify": False, "updateLibrary": True},
            **dict.fromkeys(("onDownload", "onUpgrade", "onRename", *extra), True)))


def name_titles(seconds=7200):
    """Jellyfin guesses titles from folder names. Radarr and Sonarr know them for certain, so pass that on."""
    key, end = sign_in(), time.time() + seconds
    time.sleep(5)
    while any(x["Key"] == "RefreshLibrary" and x["State"] != "Idle" for x in call("ScheduledTasks", token=key)) and time.time() < end:
        time.sleep(5)
    for arr, path, kind in ((RADARR, "movie", "Movie"), (SONARR, "series", "Series")):
        known = {x["path"].rstrip("/"): x for x in arr.call(path)}
        for item in call(f"Items?recursive=true&fields=Path,ProviderIds&includeItemTypes={kind}", token=key)["Items"]:
            title = known.get(item["Path"] if kind == "Series" else os.path.dirname(item["Path"]))
            if not title:
                continue
            ids = {name: str(title[field]) for name, field in (("Tmdb", "tmdbId"), ("Tvdb", "tvdbId"), ("Imdb", "imdbId")) if title.get(field)}
            if all(item["ProviderIds"].get(name) != ids[name] for name in ids if name != "Imdb"):
                try:
                    call(f"Items/RemoteSearch/Apply/{item['Id']}?replaceAllImages=true", {"Name": title["title"], "ProductionYear": title.get("year"), "ProviderIds": ids}, token=key)
                except Problem as problem:  # one stubborn title must not stop the others
                    print(f"Jellyfin did not take a title: {problem}", flush=True)
    download_subtitles(key)  # last, because it searches by title


def set_up(locale):
    """Safe to repeat."""
    key = ready(locale)
    users(key)
    video_chip(key)
    libraries(key)
    tell_when_new(key)
