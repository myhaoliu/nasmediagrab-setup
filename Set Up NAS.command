#!/bin/bash
# Double-click me on a Mac. Installs the download tools on the NAS, then opens
# the setup page in your browser. Safe to run again, for example to see the
# iPhone pairing code once more or to change an account.
# Your password goes straight to the NAS; it is not saved anywhere.
# "Remove MediaGrab.command" starts this same file to take everything off again.

cd "$(dirname "$0")" || exit 1
TASK="${1:-install}"
ADDRESS_FILE="nas-address.txt" # one line: user@nas
NAS="$(head -n1 "$ADDRESS_FILE" 2>/dev/null)"

SOCKET_DIR="$(mktemp -d /tmp/mediagrab.XXXXXX)" # one shared connection, so one SSH password
KIT="/tmp/mediagrab-$(basename "$SOCKET_DIR" | cut -d. -f2)$RANDOM$RANDOM" # on the NAS, gone afterwards
SSH=(ssh -S "$SOCKET_DIR/s" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10)
goodbye() {
  "${SSH[@]}" "$NAS" "rm -rf $KIT" 2>/dev/null
  "${SSH[@]}" -O exit "$NAS" 2>/dev/null
  rm -rf "$SOCKET_DIR"
}
trap goodbye EXIT
stop() { printf '\n%s\n' "$@"; exit 1; }

ask_address() {
  local address name
  echo
  echo "What do you type in your browser to open your NAS? For example: 192.168.1.20 or mynas.local"
  read -r -p "NAS address: " address || exit 1
  read -r -p "Your sign-in name on the NAS (an administrator): " name || exit 1
  address="$(printf '%s' "$address" | tr -d ' ' | sed -E 's#^[a-zA-Z]+://##; s#[/:].*##')"
  NAS="$name@$address"
}

echo "Step 1 of 3: connecting to your NAS"
[ -n "$NAS" ] || ask_address
while :; do
  echo
  # The NAS hangs up on a password prompt left waiting, so start only when someone is here.
  read -r -p "Press Return when you are ready to type the NAS password for $NAS. " || exit 1
  echo "Type the password and press Return. Nothing appears while you type; that is normal."
  "${SSH[@]}" -M -f -N "$NAS" && break
  echo
  echo "Could not sign in to $NAS. Check these three:"
  echo "  1. In DSM, Control Panel > Terminal & SNMP: Enable SSH service is ticked."
  echo "  2. The address and name are right, and the name is an administrator."
  echo "  3. This Mac is on the same network as the NAS."
  read -r -p "Press Return to try again, or type n and Return for another address or name: " answer || exit 1
  case "$answer" in [Nn]*) ask_address ;; esac
done
printf '%s\n' "$NAS" >"$ADDRESS_FILE"

echo
echo "Step 2 of 3: copying the setup files"
COPYFILE_DISABLE=1 tar -czf - -C nas compose.yaml install.sh uninstall.sh away/away.py setup/server.py setup/tools.py setup/library.py setup/jellyfin.py setup/qrcodegen.py setup/page.html setup/links.json |
  "${SSH[@]}" "$NAS" "umask 077; mkdir $KIT && tar -xzf - -C $KIT" || stop "Could not copy the files to the NAS."

echo
if [ "$TASK" = remove ]; then echo "Step 3 of 3: removing"; else echo "Step 3 of 3: installing"; fi
echo "The NAS asks for the same password once more."
echo
if [ "$TASK" = remove ]; then
  "${SSH[@]}" -t "$NAS" "sudo -p 'NAS password: ' bash $KIT/uninstall.sh"
  exit
fi
"${SSH[@]}" -t "$NAS" "sudo -p 'NAS password: ' bash $KIT/install.sh" || stop "It did not finish. What to do is just above. It is safe to run this again."

LINKS="$("${SSH[@]}" "$NAS" "cat $KIT/setup-link.txt")"
while read -r link; do
  if curl -fsS -m 8 -o /dev/null "$link"; then
    printf '\nOpening the setup page in your browser. You can close this window.\n'
    if [ -n "${OPEN_WITH:-}" ]; then "$OPEN_WITH" "$link"; else open "$link"; fi
    exit 0
  fi
done <<<"$LINKS"
PORT="$(printf '%s\n' "$LINKS" | sed -nE '1s#.*:([0-9]+)/.*#\1#p')"
stop "The tools are installed, but this Mac cannot open the setup page." \
  "The NAS firewall may be blocking it. In DSM: Control Panel > Security > Firewall > Edit Rules," \
  "allow port $PORT from your home network, then run this again."
