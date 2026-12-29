#!/bin/bash
# Takes MediaGrab's programs off the NAS. Movies, shows and finished downloads stay where they are.
# The settings folder is renamed, not deleted. "Remove MediaGrab" runs:  sudo bash uninstall.sh

set -u
PATH="$PATH:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/syno/bin:/var/packages/ContainerManager/target/usr/bin"
export PATH LC_ALL=C
say()  { printf '%s\n' "$*"; }
stop() { say ""; say "STOPPED: $1"; shift; for line in "$@"; do say "$line"; done; exit 1; }

[ "$(id -u)" = 0 ] || stop "this must run as root (put 'sudo' in front)."
TARGET=""
for folder in /volume*/docker/mediagrab; do [ -f "$folder/compose.yaml" ] && [ -f "$folder/.env" ] && TARGET="$folder" && break; done
[ -n "$TARGET" ] || stop "MediaGrab is not on this NAS."
docker version >/dev/null 2>&1 || stop "Container Manager is not running." "Open Package Center > Container Manager > Run, then try again."
if docker compose version >/dev/null 2>&1; then COMPOSE=(docker compose); else COMPOSE=(docker-compose); fi
saved() { sed -n "s/^$1=//p" "$TARGET/.env" | head -n1; }

say "This removes MediaGrab's programs: SABnzbd, Radarr, Sonarr$([ -n "$(docker ps -aq --filter name='^mediagrab-jellyfin-1$')" ] && echo " and Jellyfin")."
say "Your movies and shows stay. Downloads that are not finished are lost."
read -r -p "Type yes and press Return to remove them. To keep them, just press Return: " answer
case "$answer" in [Yy][Ee][Ss]) ;; *) say "Nothing was changed."; exit 0 ;; esac

cd "$TARGET" || exit 1
"${COMPOSE[@]}" --profile setup --profile tv --profile away down || stop "Container Manager could not remove the programs." "Restart the NAS, then try again."
# Only the versions MediaGrab brought. One that another program uses is refused, and so stays.
sed -n 's/^ *image: *//p' compose.yaml | sort -u | while read -r image; do docker image rm "$image" >/dev/null 2>&1; done

WORK="$(saved LIBRARY)/.mediagrab"
if [ -n "$(saved LIBRARY)" ] && [ -d "$WORK" ]; then
  rm -rf "$WORK/incomplete"
  find "$WORK" -depth -type d -empty -delete 2>/dev/null # anything finished but not yet filed is kept
  [ -d "$WORK" ] && say "Some files are left in $WORK. Have a look before you delete them."
fi

cd / || exit 1
OLD="$TARGET.old-$(date '+%Y-%m-%d-%H%M%S')"
mv "$TARGET" "$OLD" || stop "the programs are gone, but the settings folder could not be renamed: $TARGET"
say ""
say "MediaGrab is off this NAS."
say "The old settings, with your account details, are in $OLD"
say "If you don't want them back, delete that folder in File Station."
say "The NAS user 'mediagrab' is still there and cannot sign in. You can delete it in Control Panel > User & Group."
