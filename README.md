# NASMediaGrab: SABnzbd, Radarr and Sonarr on your Synology NAS, with an iPhone app

Search for a movie or show on your iPhone, tap once, and it lands on your Synology NAS, unpacked and named.
What you already own is recognized, so you don't download it twice.

This free package (MediaGrab for short) installs SABnzbd, Radarr and Sonarr in Container Manager and connects them to each other and to
your accounts. Then you scan a code with the free iPhone app, [NASMediaGrab](https://apps.apple.com/app/id6852285426) in the App Store.

The [website](https://nasmediagrab.punvia.workers.dev/) has a [setup guide](https://nasmediagrab.punvia.workers.dev/setup) and
[common questions](https://nasmediagrab.punvia.workers.dev/faq).

<img src="docs/explore.jpg" width="230" alt="The app's Explore page: filters and rows of movie posters, with a check mark on the movies you have"> <img src="docs/quality.jpg" width="230" alt="The app asks whether to download a movie in 1080p or 4K"> <img src="docs/downloads.jpg" width="230" alt="The app's Downloads page with progress bars">

| It installs | For |
|---|---|
| SABnzbd | Downloading from Usenet and unpacking |
| Radarr | Movies |
| Sonarr | Shows, and new episodes when they air |
| Jellyfin, if you want it | Watching on a TV |

## What you need

- A Synology NAS that offers **Container Manager** in Package Center, with DSM 7.2 or newer. 4 GB of memory or more is best.
- A Mac or a Windows PC on the same network, only for the setup.
- An iPhone with iOS 18 or newer.
- Three accounts. The setup page tells you how to get each one:
  1. A **Usenet provider** (paid)
  2. An **indexer** with API access (usually paid)
  3. **TMDB**, for posters and descriptions (free)

So far this has been tested on one real NAS, a DS918+ with DSM 7.2.2. If you try another model, please
[tell us](mailto:support@punvia.com) how it went.

Not sure your NAS can do it? Start with the setup. If the setup page opens, the programs run on your NAS, and you
can get the accounts after that. Nothing else on your NAS is changed.

## Set it up

1. On the NAS, open **Package Center** and install **Container Manager**.
2. On the NAS, open **Control Panel > Terminal & SNMP** and tick **Enable SSH service**.
3. [Download the setup package](https://github.com/myhaoliu/nasmediagrab-setup/archive/refs/heads/main.zip) and unzip it.
4. **Mac:** open **Set Up NAS.command**. **Windows:** open **Set Up NAS.cmd**.
5. Answer its questions. It asks for your NAS password, and for your movie and show folders if it isn't sure.
6. The setup page opens in your browser. Fill in the boxes and press **Set up**.
7. [Install the app](https://apps.apple.com/app/id6852285426) and scan the code on the page.
8. Switch SSH off again if you don't use it.

**If your Mac won't open the file:** press Done, then open System Settings > Privacy & Security, scroll down and press
**Open Anyway**. macOS asks this for files it doesn't know.

**If Windows shows a blue warning:** press **More info**, then **Run anyway**.

## Good to know

- **Your library is safe.** Nothing in it is moved, renamed or deleted. The app replaces or deletes a file only when you ask it to.
- **Other programs are left alone**, including Plex and an earlier Sonarr or Radarr. MediaGrab installs its own copies next to them.
- **1080p** takes one copy and stops. **4K** takes 1080p if that is all there is, and replaces it once when a 4K copy appears.
- **Watching on a TV:** use Plex if you have it, or let the setup install Jellyfin, which is free. See below.
- **Away from home:** pick what you want as usual. The app saves it and sends it to your NAS when you open the app at home. To connect
  right away from anywhere, choose the relay in the setup. Tailscale works too: with it on the NAS and the iPhone, open Set Up NAS
  again and scan the new code. Saving and the relay need version 1.2 of the app or newer. Don't open ports on your router.
- **Your details stay yours.** Passwords and keys are saved only on your NAS and your iPhone. We collect nothing. The relay, if you
  choose it, passes on locked messages that it can't read. [What it can see](PRIVACY.md).

## Watch with Plex or Jellyfin

- **You have Plex:** keep it. The setup notices it, leaves it alone and doesn't add Jellyfin unless you say yes. Its last page shows how
  to point Plex at the two folders. File and folder names follow Plex's own rules.
- **You want Plex later:** get it from Package Center or from Plex. MediaGrab doesn't install it. Then open Set Up NAS again to see the steps.
- **You have neither:** let the setup install Jellyfin. You only sign in on the TV.

Subtitles that download by themselves work with Jellyfin only. Plex finds its own.

## Change, update or remove

- **Change an account or an option, or see the code again:** open Set Up NAS again. Empty boxes keep what was saved.
- **Update:** download the new package and open Set Up NAS. Your settings stay.
- **Remove:** open **Remove MediaGrab**. Your movies and shows stay, and the settings folder is renamed, not deleted.

## If something goes wrong

| It says | Do this |
|---|---|
| Could not sign in | Check that SSH is on (step 2), that the name is an administrator, and that you type the DSM password |
| This computer cannot open the setup page | In DSM: Control Panel > Security > Firewall > Edit Rules. Allow port 8099 from your home network |
| STOPPED, and a reason | Do what it says and open Set Up NAS again. That is always safe |
| A program does not run on this NAS | Open Remove MediaGrab, and report your NAS model |

Still stuck? Write to [support@punvia.com](mailto:support@punvia.com). When you report a problem, add `docker/mediagrab/INSTALL-DETAILS.txt` from your NAS. Look through it first; it names your
folders, but no passwords or keys. Never share a picture of the code from the setup page.

## Leave a tip

MediaGrab is free, and everything works the same whether you tip or not. If it is useful to you, a small tip helps keep it going:

1. Open **[ko-fi.com/punvia](https://ko-fi.com/punvia)**.
2. Choose an amount, and add a message if you like.
3. Pay. You don't need a Ko-fi account for that.

No money to spare? Telling someone who has a Synology NAS helps just as much.

## Please use it properly

MediaGrab comes with no movies, shows or links to them. Download only what you have the right to in your country.

It is not connected to Synology, SABnzbd, Radarr, Sonarr, Jellyfin, Plex, TMDB or OpenSubtitles. See [THIRD-PARTY.md](THIRD-PARTY.md).
Free to use, change and share under the [MIT licence](LICENSE).
