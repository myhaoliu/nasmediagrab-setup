"""Tells Radarr and Sonarr which movies and shows are already on the NAS.

Nothing here writes to the library: folders are only registered, unmonitored,
so the tools count them as owned and never go looking for replacements.
"""
import os
import re
import time
import unicodedata
from urllib.parse import quote

from tools import MOVIES, RADARR, SHOWS, SONARR, Problem

VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg", ".iso", ".webm", ".divx", ".flv", ".vob"}
SKIP = re.compile(r"^[.@#]|^(lost\+found|extras|trailers|samples?)$", re.I)

# Folders next to Movies and Shows that also count. Only names that cannot mean home videos.
MOVIE_FOLDERS = re.compile(r"^(movies?|films?|action|adventure|animation|animated|classics?|comed(y|ies)|crime|dramas?|epics?|fantasy|"
                           r"horror|musicals?|mystery|romance|sci[ ._-]?fi|science fiction|superhero(es)?|suspense|thrillers?|war|westerns?)$", re.I)
SHOW_FOLDERS = re.compile(r"^(tv|shows?|series|tv[ ._-]?(shows?|series))$", re.I)

# Words that belong to the copy, not to the title.
EDITION = re.compile(r"[ -]+(director'?s cut|extended( cut| edition)?|theatrical( cut| edition)?|unrated( cut)?|remastered)$", re.I)
SEASON = re.compile(r"[ -]+(complete )?(seasons? ?\d+|s\d{1,2}(e\d+)?)\b.*$", re.I)


def plain(text):
    """For comparing titles: no accents, punctuation or capitals. Other alphabets are kept."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", re.sub("['\u2019]", "", text.casefold().replace("&", " and "))).split())


def beside(root, pattern):
    """The other folders for the same kind of video, next to the main one."""
    parent = os.path.dirname(root)
    return sorted(f"{parent}/{name}" for name in os.listdir(parent)
                  if pattern.match(name) and f"{parent}/{name}" not in (MOVIES, SHOWS) and os.path.isdir(f"{parent}/{name}"))


def parse(folder, movies=True):
    """'The.Thing.1982.1080p' -> ('The Thing', 1982). A title that is only a year keeps it: '1917 (2019)'."""
    match, year, title = None, None, folder
    for found in re.finditer(r"(?<!\d)(?:19|20)\d{2}(?!\d)", folder):
        if found.start() > 0:
            match = found
            if folder[found.start() - 1] in "([{":
                break
    if match:
        year, title = int(match.group()), folder[:match.start()]
    title = re.sub(r"[\[({][^\])}]*[\])}]", " ", title)
    title = re.sub(r"[._]+", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -([{")
    title = (EDITION if movies else SEASON).sub("", title)
    return title or folder, year


def videos(path):
    """Every video in a folder, leaving out samples, extras and NAS housekeeping."""
    for folder, folders, files in os.walk(path):
        folders[:] = [f for f in folders if not SKIP.match(f)]
        for name in files:
            stem, kind = os.path.splitext(name)
            if kind.lower() in VIDEO and not name.startswith(".") and not re.search(r"(^|[-._ ])(sample|trailer)$", stem, re.I):
                yield os.path.join(folder, name)


def names(item):
    yield item.get("title")
    yield item.get("originalTitle")
    for other in item.get("alternateTitles") or []:
        yield other.get("title")


class Library:
    def __init__(self, arr):
        self.arr = arr
        self.movies = arr is RADARR
        self.root = MOVIES if self.movies else SHOWS
        self.others = beside(self.root, MOVIE_FOLDERS if self.movies else SHOW_FOLDERS)
        self.kind = "movie" if self.movies else "series"
        self.id = "tmdbId" if self.movies else "tvdbId"
        self.found = {}   # (path, id) -> lookup result, for the review step
        self.review, self.copies, self.loose, self.empty, self.unread, self.unknown, self.closed = [], [], [], [], [], [], []
        self.misses = 0  # lookups in a row that failed

    def lookup(self, term):
        """One odd reply must not stop the whole scan; several in a row means the database is unreachable."""
        for attempt in range(2):
            try:
                found = self.arr.call(f"{self.kind}/lookup?term={quote(term, safe='')}") or []
                self.misses = 0
                return [x for x in found if x.get(self.id)]
            except Problem:
                time.sleep(2)
        self.misses += 1
        if self.misses >= 3:
            raise Problem("The title database is not answering right now. Wait a few minutes, then press Set up again.")
        return []

    def decide(self, folder, results):
        """Return the one certain match, or None. A wrong match would hide a title you do not own."""
        title, year = parse(folder, self.movies)
        same = [x for x in results if plain(title) in {plain(n) for n in names(x)}]
        if year:
            same = [x for x in same if x.get("year") == year]
        elif self.movies:
            return None  # too many remakes to guess without a year
        ids = {x[self.id] for x in same}
        return same[0] if len(ids) == 1 else None

    def guess(self, folder, results):
        """The likely answer, only to save the person some tapping: they still confirm it."""
        title, year = parse(folder, self.movies)
        mine = set(plain(title).split())
        for item in results[:6]:
            if year and abs((item.get("year") or 0) - year) > 1:
                continue
            for name in names(item):
                theirs = set(plain(name).split())
                if theirs and (theirs == mine or year and theirs <= mine):
                    return item[self.id]
        return 0

    def label(self, path):
        """'Alien (1979)', or 'SciFi/Alien (1979)' when it is not in the main folder."""
        folder, name = os.path.split(path.rstrip("/"))
        return name if folder == self.root else f"{os.path.basename(folder)}/{name}"

    def scan(self, progress):
        owned = {x[self.id]: x["path"] for x in self.arr.call(self.kind)}
        known = {path.rstrip("/") for path in owned.values()}
        allowed = lambda path: os.access(path, os.R_OK | os.X_OK)
        self.closed = [os.path.basename(root) for root in self.others if not allowed(root)]
        inside = [f"{root}/{name}" for root in [self.root, *filter(allowed, self.others)]
                  for name in sorted(os.listdir(root), key=str.lower) if not SKIP.match(name)]
        folders = [path for path in inside if os.path.isdir(path) and path not in known]
        self.review, self.copies, self.empty, self.unknown, self.found = [], [], [], [], {}
        self.loose = [self.label(path) for path in inside if os.path.isfile(path) and os.path.splitext(path)[1].lower() in VIDEO]
        matched, batch = 0, []
        for number, path in enumerate(folders, 1):
            name = os.path.basename(path)
            progress(number, len(folders))
            if not allowed(path):
                self.closed.append(self.label(path))
                continue
            if not any(videos(path)):
                self.empty.append(self.label(path))
                continue
            title, year = parse(name, self.movies)
            results = self.lookup(f"{title} {year}" if year and self.movies else title)
            match = self.decide(name, results)
            if not results:
                self.unknown.append(self.label(path))
            elif not match:
                choices = results[:6]
                for item in choices:
                    self.found[(path, item[self.id])] = item
                self.review.append({"name": self.label(path), "path": path, "guess": self.guess(name, results), "choices": [
                    {"id": x[self.id], "label": f"{x['title']} ({x.get('year') or '?'})"} for x in choices]})
            elif match[self.id] in owned:
                self.copies.append({"title": match["title"], "a": self.label(owned[match[self.id]]), "b": self.label(path)})
            else:
                owned[match[self.id]] = path
                batch.append(self.entry(match, path))
                matched += 1
            if len(batch) == 25:
                self.add(batch)
                batch = []
        self.add(batch)
        return matched

    def entry(self, item, path):
        profile = next(x["id"] for x in self.arr.call("qualityprofile") if x["name"] == "1080p")
        extra = ({"minimumAvailability": "released", "addOptions": {"searchForMovie": False}} if self.movies else
                 {"seasonFolder": True, "addOptions": {"monitor": "none", "searchForMissingEpisodes": False}})
        return {**item, "path": path, "rootFolderPath": os.path.dirname(path), "qualityProfileId": profile, "monitored": False, **extra}

    def add(self, batch):
        if batch:
            self.arr.call(f"{self.kind}/import", batch, "POST", timeout=300)

    def resolve(self, answers):
        """answers: {folder path: id or 0 for 'leave out'}"""
        owned = {x[self.id]: x["path"] for x in self.arr.call(self.kind)}
        added = 0
        for row in list(self.review):
            choice = answers.get(row["path"])
            if choice is None:
                continue
            item = self.found.get((row["path"], choice))
            if item and choice in owned:
                self.copies.append({"title": item["title"], "a": self.label(owned[choice]), "b": row["name"]})
            elif item:
                self.add([self.entry(item, row["path"])])
                owned[choice] = row["path"]
                added += 1
            self.review.remove(row)
        return added

    def count(self, progress, seconds=7200):
        """Wait until the tool has looked inside every folder, then count what it says we own."""
        end, last, still = time.time() + seconds, -1, 0
        while time.time() < end:
            items = self.arr.call(self.kind)
            have = sum(1 for x in items if self.has_file(x))
            progress(have, len(items))
            busy = any(c["status"] in ("queued", "started") for c in self.arr.call("command"))
            still = still + 1 if have == last and not busy else 0
            if still >= 2 or (have == len(items) and not busy):
                break
            last = have
            time.sleep(2)
        self.unread = []
        for item in items:
            if item["monitored"]:
                continue  # wanted by the app, not part of the old library
            if self.movies and not item["hasFile"]:
                if self.register(item):
                    have += 1
                elif any(videos(item["path"])):
                    self.unread.append(item["title"])
            elif not self.movies:
                seen, total = item["statistics"]["episodeFileCount"], sum(1 for _ in videos(item["path"]))
                if seen < total:
                    self.unread.append(f"{item['title']}: {seen} of {total} files")
        return have, len(items)

    def register(self, item):
        """Radarr skips a file when neither it nor its folder names a year. Tell it which movie it is.
        The file is inside the movie's own folder, so Radarr leaves it where it is."""
        files = self.arr.call(f"manualimport?folder={quote(item['path'], safe='')}&movieId={item['id']}&filterExistingFiles=false")
        wanted = set(videos(item["path"]))
        files = [f for f in files if f["path"] in wanted]
        if not files:
            return False
        main = max(files, key=lambda f: f["size"])
        self.arr.call("command", {"name": "ManualImport", "importMode": "auto", "files": [
            {"path": main["path"], "movieId": item["id"], "quality": main["quality"], "languages": main["languages"]}]}, "POST")
        for _ in range(30):
            if self.arr.call(f"movie/{item['id']}")["hasFile"]:
                return True
            time.sleep(1)
        return False

    def has_file(self, item):
        return item.get("hasFile") if self.movies else (item.get("statistics") or {}).get("episodeFileCount", 0) > 0

    def report(self):
        return {"review": self.review, "copies": self.copies, "loose": self.loose, "empty": self.empty, "unknown": self.unknown, "unread": self.unread, "closed": self.closed}
