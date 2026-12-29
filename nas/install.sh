#!/bin/bash
# Installs the download tools and opens the one-time setup page. Safe to run again.
# "Set Up NAS" copies this folder to the NAS and runs:  sudo bash install.sh
#
# It creates:   docker/mediagrab          programs' settings and keys
#               <library>/.mediagrab      hidden folder for unfinished downloads
#               a NAS user "mediagrab"    cannot sign in; may only use the folders you choose
# It does not move, rename or delete anything in your library, and leaves every other program alone.

set -u
PATH="$PATH:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/syno/bin:/usr/syno/sbin:/var/packages/ContainerManager/target/usr/bin:/var/packages/Tailscale/target/bin"
export PATH LC_ALL=C

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="$(sed -n 's/^ *image: \(linuxserver\/sabnzbd:.*\)$/\1/p' "$HERE/compose.yaml" | head -n1)"
DETAILS=/dev/null

say()  { printf '%s\n' "$*"; }
stop() { say ""; say "STOPPED: $1"; shift; for line in "$@"; do say "$line"; done; exit 1; }

[ "$(id -u)" = 0 ] || stop "this must run as root (put 'sudo' in front)."
case "$(uname -m)" in x86_64|aarch64|arm64) ;; *) stop "this NAS has an older processor ($(uname -m)) that the tools no longer support." ;; esac
command -v docker >/dev/null 2>&1 || stop "Container Manager is not installed." \
  "In DSM, open Package Center, install Container Manager, then try again." \
  "If Package Center does not offer it, this NAS cannot run the tools."
docker version >/dev/null 2>&1 || stop "Container Manager is not running." "Open Package Center > Container Manager > Run, then try again."
if docker compose version >/dev/null 2>&1; then COMPOSE=(docker compose)
elif docker-compose version >/dev/null 2>&1; then COMPOSE=(docker-compose)
else stop "Container Manager is too old." "Update it in Package Center, then try again."; fi

SHARE=""
for folder in /volume*/docker; do [ -d "$folder" ] && SHARE="$folder" && break; done
[ -n "$SHARE" ] || stop "there is no shared folder called 'docker'." "Create it in Control Panel > Shared Folder, then try again."
TARGET="$SHARE/mediagrab"
mkdir -p "$TARGET" || stop "could not create $TARGET"
DETAILS="$TARGET/INSTALL-DETAILS.txt"
: >"$DETAILS" || exit 1
LOOK="The reason is in the file docker/mediagrab/INSTALL-DETAILS.txt on your NAS."
say_nas() { sed -n "s/^$1=\"\{0,1\}\([^\"]*\)\"\{0,1\}\$/\1/p" "$2" 2>/dev/null | head -n1; }
echo "$(say_nas upnpmodelname /etc.defaults/synoinfo.conf), DSM $(say_nas productversion /etc.defaults/VERSION), $(uname -rm)" >>"$DETAILS"
"${COMPOSE[@]}" version >>"$DETAILS" 2>&1

OLD_ENV="$TARGET/.env"
random_key() { head -c 64 /dev/urandom | md5sum | cut -c1-32; }
saved() { sed -n "s/^$1=//p" "$OLD_ENV" 2>/dev/null | head -n1; }

# ---------------------------------------------------------------- which folders

not_here='^/volume[0-9]+/(homes?|docker)(/|$)|/[.@#]' # private folders, programs' own data and the NAS's housekeeping

candidates() { # candidates <names, as a regular expression>: folders with such a name, the ones near the top first
  local depth found
  for depth in 2 3; do
    found="$(find /volume[0-9]* -mindepth 1 -maxdepth "$depth" -type d 2>/dev/null | grep -vE "$not_here" | grep -iE "/($1)\$" | sort)"
    [ -n "$found" ] && break
  done
  printf '%s' "$found"
}

real_folder() { # real_folder <what someone typed>: "video/Movies" or "/volume1/video/Movies" becomes the full path
  local typed volume
  typed="$(printf '%s' "$1" | sed 's/^[ \/]*//; s/[ \/]*$//')"
  case "$typed" in
    "") return 1 ;;
    volume[0-9]*/*) [ -d "/$(printf '%s' "$typed" | cut -d/ -f1-2)" ] && printf '/%s' "$typed" ;;
    *) for volume in /volume[0-9]*; do [ -d "$volume/${typed%%/*}" ] && { printf '%s/%s' "$volume" "$typed"; return; }; done; return 1 ;;
  esac
}

wrong_with() { # wrong_with <folder>: says why it cannot be used
  if printf '%s' "$1" | grep -qE "$not_here"; then echo "That folder is private or belongs to a program. Choose another."
  elif printf '%s' "$1" | grep -q '["$'"'"'\#:`]' || printf '%s' "$1" | grep -qE '(^|/)\.\.?(/|$)'; then echo "That name has a character the tools cannot use. Choose another."
  fi
}

choose_folder() { # choose_folder <movies or TV shows> <candidates> <suggestion for a new folder>: sets PICK
  local what="$1" list="$2" new="$3" number answer
  PICK=""
  if [ ! -t 0 ]; then stop "could not tell which folder holds your $what." "Run Set Up NAS on your computer; it lets you choose."; fi
  while [ -z "$PICK" ]; do
    say ""
    if [ -n "$list" ]; then
      say "Which folder holds your $what? New ones are saved there too."
      printf '%s\n' "$list" | awk '{print "  " NR ". " $0}'
      say "Type a number, or another folder the way File Station shows it, such as  video/Movies"
    else
      say "Where should $what be saved? Type a folder the way File Station shows it, such as  video/Movies"
      [ -n "$new" ] && say "Or just press Return to make a new one:  ${new#/volume*/}"
    fi
    read -r -p "> " answer || stop "no folder was chosen."
    if [ -z "$answer" ] && [ -z "$list" ]; then PICK="$new"
    elif printf '%s' "$answer" | grep -qE '^[0-9]+$'; then PICK="$(printf '%s\n' "$list" | sed -n "${answer}p")"
    else
      PICK="$(real_folder "$answer")"
      [ -n "$answer" ] && [ -z "$PICK" ] && say "There is no shared folder called '${answer%%/*}'. You can make one in DSM: Control Panel > Shared Folder."
    fi
    if [ -n "$PICK" ] && [ -n "$(wrong_with "$PICK")" ]; then wrong_with "$PICK"; PICK=""; fi
  done
}

share_of() { printf '%s' "$1" | cut -d/ -f1-3; }

MOVIES_DIR="$(saved MOVIES_DIR)"; SHOWS_DIR="$(saved SHOWS_DIR)"
if [ -z "$MOVIES_DIR" ] && [ -n "$(saved LIBRARY)" ]; then # set up before there was a choice
  MOVIES_DIR="$(saved LIBRARY)/$(saved MOVIES)"; SHOWS_DIR="$(saved LIBRARY)/$(saved SHOWS)"
fi
if [ -n "$MOVIES_DIR" ] && { [ ! -d "$MOVIES_DIR" ] || [ ! -d "$SHOWS_DIR" ]; }; then
  say "These folders from last time are gone or have a new name: $MOVIES_DIR, $SHOWS_DIR"
  MOVIES_DIR=""; SHOWS_DIR=""
fi
if [ -z "$MOVIES_DIR" ]; then
  MOVIE_LIST="$(candidates 'movies?|films?|filmes?|filmer|peliculas')"
  SHOW_LIST="$(candidates 'shows?|tv|tv[ ._-]?shows?|series|serien|tv[ ._-]?series')"
  FRESH=""
  for name in video media data movies; do for folder in /volume[0-9]*/"$name"; do [ -z "$FRESH" ] && [ -d "$folder" ] && FRESH="$folder"; done; done
  while :; do
    ASKED=""
    MOVIES_DIR="$MOVIE_LIST"; SHOWS_DIR="$SHOW_LIST"
    if [ "$(printf '%s\n' "$MOVIE_LIST" | grep -c .)" != 1 ] || [ -n "${AGAIN:-}" ]; then choose_folder movies "$MOVIE_LIST" "${FRESH:+$FRESH/Movies}"; MOVIES_DIR="$PICK"; ASKED=1; fi
    if [ "$(printf '%s\n' "$SHOW_LIST" | grep -c .)" != 1 ] || [ -n "${AGAIN:-}" ]; then
      NEXT_TO="$(dirname "$MOVIES_DIR")"; [ "$NEXT_TO" = "$(dirname "$(share_of "$MOVIES_DIR")")" ] && NEXT_TO="$FRESH"
      choose_folder "TV shows" "$SHOW_LIST" "${NEXT_TO:+$NEXT_TO/Shows}"; SHOWS_DIR="$PICK"; ASKED=1
    fi
    AGAIN=1
    case "$MOVIES_DIR/" in "$SHOWS_DIR"/*) say ""; say "Movies and shows need separate folders, not one inside the other."; [ -t 0 ] && continue; exit 1 ;; esac
    case "$SHOWS_DIR/" in "$MOVIES_DIR"/*) say ""; say "Movies and shows need separate folders, not one inside the other."; [ -t 0 ] && continue; exit 1 ;; esac
    [ -n "$ASKED" ] || break
    say ""
    for folder in "$MOVIES_DIR" "$SHOWS_DIR"; do [ -d "$folder" ] && say "  $folder" || say "  $folder  (new)"; done
    read -r -p "Is that right? Press Return for yes, or type no to choose again: " answer || exit 1
    case "$answer" in [Nn]*) continue ;; esac
    mkdir -p "$MOVIES_DIR" "$SHOWS_DIR" || stop "could not make those folders."
    break
  done
fi
for folder in "$MOVIES_DIR" "$SHOWS_DIR"; do [ -z "$(wrong_with "$folder")" ] || stop "the folder $folder cannot be used." "$(wrong_with "$folder")"; done

LIBRARY="$(share_of "$MOVIES_DIR")"; WORK="$LIBRARY/.mediagrab"
if [ "$(share_of "$SHOWS_DIR")" = "$LIBRARY" ] && [ "$MOVIES_DIR" != "$LIBRARY" ] && [ "$SHOWS_DIR" != "$LIBRARY" ]; then
  # One shared folder for both: a finished download moves into place at once.
  APART=""; MOVIES="${MOVIES_DIR#"$LIBRARY"/}"; SHOWS="${SHOWS_DIR#"$LIBRARY"/}"
  FOLDERS=(-v "$LIBRARY:/library")
else
  # Two shared folders, or a whole one. The tools see only these; a finished download is copied into place.
  APART=1; MOVIES=Movies; SHOWS=Shows
  FOLDERS=(-v "$WORK:/library/.mediagrab" -v "$MOVIES_DIR:/library/Movies" -v "$SHOWS_DIR:/library/Shows")
fi
say "Movies are saved in  $MOVIES_DIR"
say "Shows are saved in   $SHOWS_DIR"

# ---------------------------------------------------------------- watching on a TV

# Plex as a DSM package, or in a container. It is only noticed, never changed.
WITH_PLEX=""
if [ -d /var/packages/PlexMediaServer ] || [ -d "/var/packages/Plex Media Server" ] || docker ps -a --format '{{.Image}}' | grep -qiE '(^|/)(plex|pms-docker)'; then WITH_PLEX=yes; fi

if grep -q '^WITH_JELLYFIN=' "$OLD_ENV" 2>/dev/null; then WITH_JELLYFIN="$(saved WITH_JELLYFIN)"
elif [ -n "$(saved JELLYFIN_PORT)" ]; then WITH_JELLYFIN=yes # set up before there was a choice
elif [ -t 0 ] && [ -n "$WITH_PLEX" ]; then
  say ""
  say "Plex is on this NAS. It can play what you download; the setup page shows how."
  read -r -p "Jellyfin is a free program that does the same. Press Return to go on without it, or type yes to install it too: " answer
  case "$answer" in [Yy]*) WITH_JELLYFIN=yes ;; *) WITH_JELLYFIN="" ;; esac
elif [ -t 0 ]; then
  say ""
  say "Jellyfin is a free program that plays your library on a TV, tablet or phone."
  read -r -p "Install it too? Press Return for yes. Type no if you use Plex or something else: " answer
  case "$answer" in [Nn]*) WITH_JELLYFIN="" ;; *) WITH_JELLYFIN=yes ;; esac
elif [ -n "$WITH_PLEX" ]; then WITH_JELLYFIN=""
else WITH_JELLYFIN=yes; fi
if [ -z "$WITH_JELLYFIN" ] && [ -n "$(saved WEB_PASSWORD)" ] && [ -t 0 ]; then
  say ""
  read -r -p "Jellyfin, for watching on a TV, is not installed. To add it now, type yes. Otherwise press Return: " answer
  case "$answer" in [Yy]*) WITH_JELLYFIN=yes ;; esac
fi
WITH=(); [ -n "$WITH_JELLYFIN" ] && WITH=(--profile tv)
# The setup page offers the relay once there is one.
HELPER=(); grep -q '"relay": *"https://' "$HERE/setup/links.json" && HELPER=(--profile away)

# ---------------------------------------------------------------- who runs the tools

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  say "Downloading the tools..."
  docker pull -q "$IMAGE" >>"$DETAILS" 2>&1 || stop "could not download the tools." "Check the NAS's internet connection, then try again."
fi

mkdir -p "$WORK/incomplete" "$WORK/complete/movies" "$WORK/complete/tv" || stop "could not create $WORK"

can_write() { # can_write <user id> <group id>
  [ -n "$1" ] && [ "$1" != 0 ] || return 1
  chown -R "$1:$2" "$WORK/incomplete" "$WORK/complete"
  docker run --rm -u "$1:$2" "${FOLDERS[@]}" --entrypoint sh "$IMAGE" -c '
    for folder in "$@"; do
      test="/library/$folder/.mediagrab-write-test"
      : >"$test" && rm "$test" || exit 1
    done' - "$MOVIES" "$SHOWS" .mediagrab/incomplete .mediagrab/complete/movies .mediagrab/complete/tv >>"$DETAILS" 2>&1
}

if ! id mediagrab >/dev/null 2>&1; then
  # 1 = switched off for signing in; the tools only need its number.
  synouser --add mediagrab "Mg1!$(random_key)" "MediaGrab downloads" 1 "" 0 >>"$DETAILS" 2>&1
fi
SHARES="$(basename "$LIBRARY")"
[ "$(share_of "$SHOWS_DIR")" = "$LIBRARY" ] || SHARES="$SHARES and $(basename "$(share_of "$SHOWS_DIR")")"
for folder in "$LIBRARY" "$(share_of "$SHOWS_DIR")"; do synoshare --setuser "$(basename "$folder")" RW + mediagrab >>"$DETAILS" 2>&1; done

PUID="$(id -u mediagrab 2>/dev/null)"; PGID="$(id -g mediagrab 2>/dev/null)"
[ -n "$PUID" ] || stop "the NAS did not let me create the user 'mediagrab'." \
  "In DSM: Control Panel > User & Group > Create. Name it mediagrab, give it any long password," \
  "tick Read/Write for $SHARES and nothing else, finish, then try again."
can_write "$PUID" "$PGID" || stop "the tools are not allowed to save into your library yet." \
  "In DSM: Control Panel > Shared Folder. For $SHARES: Edit > Permissions," \
  "tick Read/Write for the user 'mediagrab', press Save, then try again."

# ---------------------------------------------------------------- settings and keys

keep_or() { local value; value="$(saved "$1")"; printf '%s' "${value:-$2}"; }
IN_USE="$(netstat -tuln 2>/dev/null || ss -tuln 2>/dev/null)"
free_port() { # free_port <saved name> <first choice>
  local port; port="$(saved "$1")"
  [ "$1" = FINDER_PORT ] && [ -n "$(saved JELLYFIN_PORT)" ] && port="${port:-$2}" # in use by our own Jellyfin
  if [ -z "$port" ]; then
    port="$2"
    while printf '%s\n' "$IN_USE" | grep -qE "[:.]$port[[:space:]]"; do port=$((port + 1)); done
  fi
  printf '%s' "$port"
}

NAME="$(hostname)"
LAN="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n1)"
AWAY="$(tailscale ip -4 2>/dev/null | head -n1)"
ADDRESSES="$(printf '%s\n' "$LAN" "$NAME.local" "$AWAY" | grep . | tr '\n' ',' | sed 's/,$//')"
ZONE="$(readlink -f /etc/localtime 2>/dev/null | sed -n 's#.*/zoneinfo/##p')"

mkdir -p "$TARGET/config/sabnzbd" "$TARGET/config/radarr" "$TARGET/config/sonarr" "$TARGET/config/jellyfin" "$TARGET/config/setup" "$TARGET/config/away" || stop "could not create $TARGET"
JELLYFIN_PORT="$(free_port JELLYFIN_PORT 8096)"
CODE_SENT="$(grep -xE '[0-9a-f]{32}' "$HERE/code.txt" 2>/dev/null)" # from the Windows starter, so it knows the setup page's address
VIDEO_CHIP=/dev/null; [ -e /dev/dri/renderD128 ] && VIDEO_CHIP=/dev/dri # speeds up converting for TVs that need it
NEW_ENV="$(cat <<END
PUID=$PUID
PGID=$PGID
TZ=${ZONE:-UTC}
LIBRARY=$LIBRARY
MOVIES=$MOVIES
SHOWS=$SHOWS
MOVIES_DIR=$MOVIES_DIR
SHOWS_DIR=$SHOWS_DIR
WITH_JELLYFIN=$WITH_JELLYFIN
WITH_PLEX=$WITH_PLEX
COMPOSE_PROFILES=${WITH_JELLYFIN:+tv}
NAS_NAME=$NAME
NAS_ADDRESSES=$ADDRESSES
SABNZBD_PORT=$(free_port SABNZBD_PORT 8080)
RADARR_PORT=$(free_port RADARR_PORT 7878)
SONARR_PORT=$(free_port SONARR_PORT 8989)
SETUP_PORT=$(free_port SETUP_PORT 8099)
JELLYFIN_PORT=$JELLYFIN_PORT
FINDER_PORT=$(free_port FINDER_PORT 7359)
JELLYFIN_URL=http://${LAN:-$NAME.local}:$JELLYFIN_PORT
VIDEO_CHIP=$VIDEO_CHIP:$VIDEO_CHIP
SABNZBD_KEY=$(keep_or SABNZBD_KEY "$(random_key)")
RADARR_KEY=$(keep_or RADARR_KEY "$(random_key)")
SONARR_KEY=$(keep_or SONARR_KEY "$(random_key)")
WEB_PASSWORD=$(keep_or WEB_PASSWORD "$(random_key)")
SETUP_CODE=${CODE_SENT:-$(random_key)}
END
)"
(umask 077; printf '%s\n' "$NEW_ENV" >"$OLD_ENV.new") && chmod 600 "$OLD_ENV.new" && mv "$OLD_ENV.new" "$OLD_ENV" || stop "could not save the settings."

cp "$HERE/compose.yaml" "$TARGET/compose.yaml" && mkdir -p "$TARGET/setup" "$TARGET/away" && cp "$HERE/away/away.py" "$TARGET/away/" &&
  cp "$HERE"/setup/*.py "$HERE/setup/page.html" "$HERE/setup/links.json" "$TARGET/setup/" && chmod -R a+rX "$TARGET/setup" "$TARGET/away" || stop "could not copy the setup page."

if [ -n "$APART" ]; then
  sed -i -e 's#"${LIBRARY}:/library:ro"#"${MOVIES_DIR}:/library/Movies:ro", "${SHOWS_DIR}:/library/Shows:ro"#' \
    -e 's#"${LIBRARY}:/library"#"${LIBRARY}/.mediagrab:/library/.mediagrab", "${MOVIES_DIR}:/library/Movies", "${SHOWS_DIR}:/library/Shows"#' "$TARGET/compose.yaml"
fi

# SABnzbd makes up its own key unless it finds one.
INI="$TARGET/config/sabnzbd/sabnzbd.ini"
[ -s "$INI" ] || cat >"$INI" <<END
__version__ = 19
__encoding__ = utf-8
[misc]
api_key = $(saved SABNZBD_KEY)
host_whitelist = sabnzbd,
download_dir = /library/.mediagrab/incomplete
complete_dir = /library/.mediagrab/complete
END
# Jellyfin's own add-on for downloading subtitles, a fixed version with a known fingerprint.
ADDONS="$TARGET/config/jellyfin/data/plugins"; NEW_ADDON=""
if [ -n "$WITH_JELLYFIN" ] && ! ls "$ADDONS"/Open\ Subtitles_*/Jellyfin.Plugin.OpenSubtitles.dll >/dev/null 2>&1; then
  ZIP="$TARGET/subtitles.zip"
  curl -fsSL -m 120 -o "$ZIP" https://github.com/jellyfin/jellyfin-plugin-opensubtitles/releases/download/v24/open-subtitles_24.0.0.0.zip 2>>"$DETAILS" &&
    mkdir -p "$ADDONS/Open Subtitles_24.0.0.0" &&
    docker run --rm -v "$ZIP:/addon.zip:ro" -v "$ADDONS/Open Subtitles_24.0.0.0:/out" --entrypoint /lsiopy/bin/python3 "$IMAGE" -c '
import hashlib, sys, zipfile
if hashlib.sha256(open("/addon.zip", "rb").read()).hexdigest() != sys.argv[1]: sys.exit("The add-on has the wrong fingerprint.")
zipfile.ZipFile("/addon.zip").extractall("/out")' a540f7ff7c39709862c19df0a7d9b5b337b2fc8bec46e61c19486067304a9984 >>"$DETAILS" 2>&1 &&
    NEW_ADDON=1 || say "Could not download the subtitle add-on. Everything else works; to try again, run Set Up NAS again."
  rm -f "$ZIP"
fi

# Setting the mode also replaces any permissions Synology copied from the 'docker' shared folder.
chown -R "$PUID:$PGID" "$TARGET/config" && chmod -R u+rwX,go-rwx "$TARGET/config"
docker run --rm -u "$PUID:$PGID" -v "$TARGET/config:/config" --entrypoint sh "$IMAGE" -c '
  for tool in sabnzbd radarr sonarr jellyfin setup away; do : >"/config/$tool/.write-test" && rm "/config/$tool/.write-test" || exit 1; done' \
  >>"$DETAILS" 2>&1 || stop "the tools cannot save their settings in $TARGET." "$LOOK"

# ---------------------------------------------------------------- start

say "Starting the tools (the first time takes a few minutes)..."
cd "$TARGET" || exit 1
[ -n "$NEW_ADDON" ] && "${COMPOSE[@]}" "${WITH[@]}" stop jellyfin >>"$DETAILS" 2>&1 # it looks for add-ons only when it starts
"${COMPOSE[@]}" --profile setup ${HELPER[@]+"${HELPER[@]}"} up -d --force-recreate setup ${HELPER[@]+away} >>"$DETAILS" 2>&1 &&
  "${COMPOSE[@]}" ${WITH[@]+"${WITH[@]}"} up -d >>"$DETAILS" 2>&1 || stop "the tools did not start." "$LOOK" "$(tail -n 2 "$DETAILS")"

answers() { # answers <address> <seconds>
  local end=$((SECONDS + $2))
  while [ "$SECONDS" -lt "$end" ]; do curl -fsS -m 5 "http://127.0.0.1:$1" >/dev/null 2>&1 && return 0; sleep 2; done
  return 1
}
for tool in "SABnzbd $(saved SABNZBD_PORT)/api?mode=version" "Radarr $(saved RADARR_PORT)/ping" "Sonarr $(saved SONARR_PORT)/ping"; do
  name="${tool%% *}"
  answers "${tool#* }" 240 && continue
  docker logs --tail 60 "mediagrab-$(printf '%s' "$name" | tr 'A-Z' 'a-z')-1" >>"$DETAILS" 2>&1
  stop "$name does not run on this NAS." "$LOOK" "To take everything off again, open Remove MediaGrab on your computer."
done

if [ -n "$WITH_JELLYFIN" ]; then
  if answers "$JELLYFIN_PORT/health" 240; then
    # Let the video chip convert a second of each kind of video, and note which ones it can do.
    docker exec -u abc mediagrab-jellyfin-1 sh -c '
      ffmpeg=/usr/lib/jellyfin-ffmpeg/ffmpeg; chip=/dev/dri/renderD128; cd /tmp
      try() { $ffmpeg -v error -y -f lavfi -i testsrc2=s=1280x720:d=1 -c:v "$2" -pix_fmt "$3" "chip-$1.mkv" &&
        timeout 60 $ffmpeg -v error -init_hw_device vaapi=v:$chip -hwaccel vaapi -hwaccel_device v -hwaccel_output_format vaapi -i "chip-$1.mkv" \
          -vf scale_vaapi=w=640:h=360:format=nv12 -c:v h264_vaapi -f null - && echo "$1"; rm -f "chip-$1.mkv"; }
      [ -e $chip ] && try h264 libx264 yuv420p && try hevc libx265 yuv420p10le' >"$TARGET/config/setup/gpu" 2>>"$DETAILS"
    chown "$PUID:$PGID" "$TARGET/config/setup/gpu"
    echo "Video chip can convert: $(tr '\n' ' ' <"$TARGET/config/setup/gpu")" >>"$DETAILS"
  else
    say "Jellyfin did not start. The download tools are not affected."
    docker logs --tail 60 mediagrab-jellyfin-1 >>"$DETAILS" 2>&1
  fi
fi

PORT="$(saved SETUP_PORT)"; CODE="$(saved SETUP_CODE)"
if ! answers "$PORT/$CODE/status" 120; then
  docker logs --tail 40 mediagrab-setup-1 >>"$DETAILS" 2>&1
  stop "the setup page did not start." "$LOOK"
fi

# One link per line, best first. The Mac starter opens the first that answers.
(umask 077; printf '%s\n' "$LAN" "$NAME.local" | grep . | sed "s#.*#http://&:$PORT/$CODE/#" >"$HERE/setup-link.txt")
[ -n "${SUDO_USER:-}" ] && chown "$SUDO_USER" "$HERE/setup-link.txt"
# Once the setup page is switched off, the helper for the relay goes too, unless it was chosen there.
if [ -n "${HELPER[*]-}" ]; then
  PAGE="$(docker ps -q --no-trunc --filter 'name=^mediagrab-setup-1$')"
  (trap '' HUP; docker wait "$PAGE"; sleep 60
    [ -z "$(docker ps -q --filter 'name=^mediagrab-setup-1$')" ] && [ ! -e "$TARGET/config/away/choice.json" ] &&
      "${COMPOSE[@]}" "${HELPER[@]}" rm -sf away) </dev/null >/dev/null 2>&1 &
fi
say ""
say "Ready. The setup page is:"
say "  $(head -n1 "$HERE/setup-link.txt")"
