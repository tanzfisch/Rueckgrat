# Development

The author develops primarily on a private copy of this repo. Feel free to open tickets here anyway or contact directly via martinloga@protonmail.com

## First steps

1. install rueckgrat-agent and start a Hub as described in [Getting started](README.md#linux). To build from your own checkout, enter its path (e.g. `/home/<user>/dev/Rueckgrat`) as the **Source** under **Advanced** on the agent's bootstrap page, or later as **Default Source URL or checkout path** on the Cluster page (**Advanced** tab).
2. change code
3. deploy again from the hub's Cluster page (**Apply & Deploy**) so the nodes rebuild their images from that source
4. run `cd rueckgrat/chat && ./run.sh` to start the native chat

## Communication

Chat talks to the hub over HTTPS and websockets. The hub talks to the nodes over HTTP and websockets on your network. Clients can reach the hub on the LAN through Caddy, or from the internet through an optional Cloudflare tunnel. See [docs/communication.md](docs/communication.md) for the components, ports, authentication and the typical message and audio flows.

## Test Prompts Library

Since it is cumbersome to reinvent prompts for testing all the time. Please find some test prompts here [docs/test_prompts.md](docs/test_prompts.md).

## Local web pages

By default the AI can only open public websites. It cannot open pages in your home network or on the hub machine itself.

If you want the AI to read your own local websites or services, list them in **Local web fetch allowlist (HUB_FETCH_ALLOW)** on the hub's Cluster page (**Advanced** tab, **Hub & Access**). Separate entries with commas. You can list a single address, a whole network, or a machine name:

```bash
HUB_FETCH_ALLOW=192.168.2.0/24,nas.local,127.0.0.1
```

Write `private` to allow your whole home network. This does not include the hub machine itself (`127.0.0.1`), which you have to list on its own.

The setting is kept in the cluster settings and written to the hub environment on the next deploy.

Project NOMAD (see [Project NOMAD](#project-nomad)) does not need to be listed: the hub allows its address and its library on its own.

## Project NOMAD

If you run [Project NOMAD](https://www.projectnomad.us/) in your network, you can connect it to the hub on the hub's Cluster page (**Cluster Setup**, **NOMAD (Offline Knowledge)**). The hub then falls back on it for *websearch* and *show_map* when the internet is down.

You can also set or clear the address later, without a reinstall, with the hub management tool (see [Hub management](README.md#hub-management)):

```bash
docker exec -it rueckgrat_hub python -m app.hub_management offline nomad [url | --clear | --reset]
```

### Improving offline websearches

Rückgrat's *websearch* searches the offline library of Project NOMAD (its kiwix-serve, the Information Library) when the internet is down, or next to the web when it is up. Two things make those offline searches better: more books in the library, for example the DevDocs coding references, and a Meilisearch index of selected books.

#### More books in the Information Library

Kiwix publishes ZIM files of many sites, for example the [DevDocs](https://download.kiwix.org/zim/devdocs/) coding references (C++ Docs from cppreference.com, Python Docs, CMake, Qt, ...), manuals and Stack Exchange sites.

1. download the `.zim` files and copy them into the ZIM folder of NOMAD on the NOMAD machine:

```bash
sudo cp ~/Downloads/devdocs_*.zim /opt/project-nomad/storage/zim/
```

2. NOMAD's kiwix-serve runs in library mode (`--library /data/kiwix-library.xml --monitorLibrary`), so restarting `nomad_kiwix_server` alone does not pick up new files. Let NOMAD rebuild `kiwix-library.xml` from the folder, either with the reload button for the content files in NOMAD's [ZIM Remote Explorer](http://<nomad-host>:8080/settings/zim/remote-explorer), or on the NOMAD machine:

```bash
sudo rm /opt/project-nomad/storage/zim/kiwix-library.xml && sudo docker restart nomad_admin
```

3. check that the books are listed:

```bash
grep -c '<book ' /opt/project-nomad/storage/zim/kiwix-library.xml
```

With hundreds of books, kiwix-serve can run out of open files (the container's limit of open file descriptors) and answer searches or pages with "Internal Server Error" ("Error opening ZIM file"). Restarting it closes the files it holds:

```bash
sudo docker restart nomad_kiwix_server
```

Rückgrat's offline search asks kiwix-serve for at most 20 books per search request and searches the DevDocs books a query names (for example C++ Docs for `std::vector`) on their own first (#323).

#### Meilisearch as a Custom App

[Meilisearch](https://www.meilisearch.com/) is a search engine that ranks titles and code symbols well. It can be installed next to NOMAD as a Custom App:

1. open NOMAD's Command Center at `http://<nomad-host>:8080` and go to the Supply Depot
2. choose to install a Custom App and enter:
   - image: `getmeili/meilisearch:latest`
   - port: container port `7700` to host port `8600`
   - volume: `/opt/project-nomad/storage/meilisearch` to `/meili_data`
   - environment variables:
     - `MEILI_ENV=development`, or `MEILI_ENV=production` together with `MEILI_MASTER_KEY=<a long secret key>` (production requires a master key of at least 16 bytes)
     - `MEILI_NO_ANALYTICS=true`
   - resource limits: `4096` MB of RAM and `2` to `4` CPUs
3. install it and check that it answers:

```bash
curl -s http://<nomad-host>:8600/health
```

#### Indexing selected books into Meilisearch

[`scripts/index_zims.py`](scripts/index_zims.py) reads the articles of selected ZIM files with `libzim` and stores their title, path, headings and text in the Meilisearch index `kiwix`. By default it indexes only the DevDocs books (`devdocs_*.zim`). `--include` and `--exclude` choose the books, so giant books such as the full Wikipedia can be left out while DevDocs, manuals and Q&A sites are indexed.

Copy the script to the NOMAD machine, then make a virtual environment there and install what the script needs:

```bash
python3 -m venv ~/zim-indexer
~/zim-indexer/bin/pip install libzim beautifulsoup4 requests
```

Index the DevDocs books (with `MEILI_ENV=production`, pass the master key with `--api-key` or set `MEILI_MASTER_KEY`):

```bash
~/zim-indexer/bin/python scripts/index_zims.py
```

More examples:

```bash
# DevDocs and the Stack Exchange books
~/zim-indexer/bin/python scripts/index_zims.py --include 'devdocs_*.zim' --include '*stackexchange*.zim'

# every book except Wikipedia and Gutenberg
~/zim-indexer/bin/python scripts/index_zims.py --include '*.zim' --exclude 'wikipedia_*.zim' --exclude 'gutenberg_*.zim'

# index the selected books again, also the unchanged ones
~/zim-indexer/bin/python scripts/index_zims.py --force
```

`--help` lists all options (`--zim-dir`, `--meili-url`, `--api-key`, `--index`, `--max-chars`, `--batch-size`, `--state-file`). The script remembers the size and modification time of each indexed book in its state file (default `~/.cache/rueckgrat-zim-indexer/state.json`), so a later run skips unchanged books. A book that changed is deleted from the index and indexed again.

Check the index with a search:

```bash
curl -s -X POST http://<nomad-host>:8600/indexes/kiwix/search \
  -H 'Content-Type: application/json' \
  -d '{"q": "std::vector", "limit": 5}'
```

The hits name the book (`book_id`) and the article (`path`), which is the page `http://<nomad-host>:8090/content/<book_id>/<path>` in the Information Library.

#### Rückgrat's offline search with Meilisearch

Rückgrat finds Meilisearch on its own: the hub's `Library` looks for it on the NOMAD host (the host of the library's kiwix-serve) on port `8600`, in the index `kiwix`. No extra Rückgrat configuration is needed once Meilisearch runs there on port `8600`. If Meilisearch runs on another port, set it in **Meilisearch port** next to the NOMAD host on the hub's Cluster page (**Cluster Setup**, **NOMAD (Offline Knowledge)**). It is saved as `hub.meilisearch_port` in the hub host's configuration (only when it is not `8600`) and written to `.env` as `NOMAD_MEILISEARCH_PORT`. An existing configuration without it uses `8600`.

When Meilisearch answers, its hits come first, as links to the articles in the Information Library (`http://<nomad-host>:8090/content/<book_id>/<path>`), so the pages are still read from kiwix-serve. When Meilisearch has fewer hits than asked for, the kiwix-serve search adds its hits, without duplicates, which also covers books that are not in the Meilisearch index, such as Wikipedia. When Meilisearch is not installed, not reachable, or has no index `kiwix`, the offline search uses kiwix-serve only, and Meilisearch is tried again after 120 seconds, so a missing Meilisearch does not slow down every search.

## Chat on Android

Build the APK by hand instead of with the installer

```bash
cd rueckgrat/chat
source .venv/bin/activate
flet clean && flutter pub get && flet build apk
```

The app icon is `assets/icon.png` (the Rückgrat logo, the same as `icon_linux.png` and `icon_windows.png`): flet build makes the launcher icons of it, the adaptive icon on the background `adaptive_icon_background` in pyproject.toml. The notifications (replies, images, and the foreground service's) use the white logo `ic_stat_rueckgrat.png` in `android/src/main/res/drawable-*` of the extensions flet_notifications and flet_foreground_service, the status bar draws a small icon by its alpha only.

This may install flutter SDK, android SDK if not there already

On your phone enable Developer options → USB debugging
Check if it is available with `adb devices`

Install on android phone, open the app on the phone and follow its logs

```bash
adb uninstall com.flet.chat && adb install build/apk/*.apk && adb logcat -s flet.python
```

## Chat packages for Linux

`./install.sh --linux-packages` runs `flet build linux` in `rueckgrat/chat` (the dependencies are listed in `[tool.flet.linux]` of its pyproject.toml, without the Android extensions) and packs `build/linux` with [nfpm](https://nfpm.goreleaser.com) (pinned in install.sh, downloaded to `~/.cache/rueckgrat`) into `dist/`. The nfpm config is generated in `rueckgrat/chat/build/linux-pkg/nfpm.yaml`, it holds the dependency names per distribution. Check a package without installing it: `dpkg-deb -I -c dist/*.deb`, `rpm -qplR dist/*.rpm`, `tar -tf dist/*.pkg.tar.zst`.

A published GitHub release runs the same commands (`.github/workflows/release.yml`) for x86_64 and aarch64, plus `./install.sh --apk`, and uploads the files to that release.

`./install.sh --linux-packages surveillance` does the same in `rueckgrat/surveillance` (`build_linux_packages` and `prepare_flet_build` take the app). flet-video links the build machine's libmpv, so the build installs `libmpv-dev` and the packages depend on the libmpv it linked (read from the plugin with `readelf`), plus GStreamer's base plugins. The release builds it on Ubuntu 24.04, not 22.04 like chat: 22.04 only has libmpv.so.1, which Debian 12+ and Ubuntu 24.04+ no longer ship. The code it shares with chat is the `rueckgrat_client` package in `rueckgrat/client_common` (#274): both pyproject.toml list it as `rueckgrat-client` and point `[tool.flet.dev_packages]` at `../client_common`, so flet pip installs it into the build like the extensions, and the requirements install it editable (`-e ../client_common`) for `run.sh`.

## Chat installer for Windows

`.\install.ps1 -Installer` in `rueckgrat/chat` (it runs `scripts\windows_installer.ps1 chat`) does what `./install.sh --linux-packages` does for Linux: it copies the caddy certificate, `CREDITS.md`, `THIRD_PARTY_LICENSES.md` and `changelog.md` into `assets\` (like `prepare_flet_build` in install.sh), runs `flet build windows` (the dependencies are listed in `[tool.flet.windows]` of its pyproject.toml, without the Android extensions; the exe is named by `artifact`, the product name `Rückgrat` is passed on the command line, the company and copyright of the file properties are set in `[tool.flet]`) and packs `build\windows` with [Inno Setup](rueckgrat/chat/windows/rueckgrat-chat.iss) and as a zip into `dist\`. The version in the file names is the release tag, or the short commit hash when HEAD has no tag. The icon is `assets/icon_windows.png`, flet makes the exe's `.ico` of it. The `.iss` file is UTF-8 with a BOM (Inno Setup reads it as ANSI otherwise) and its `AppId` must never change, it is what makes a new setup update the old install. Per-user data (config, pinned hub certificate, session token) lives in the app's data folder flet gives it (`FLET_APP_STORAGE_DATA`), the uninstaller leaves it.

`scripts\windows_installer.ps1 surveillance` builds the surveillance's (`rueckgrat-surveillance.exe`, product name `Rückgrat Surveillance`). Its [.iss](rueckgrat/surveillance/windows/rueckgrat-surveillance.iss) sets the name, exe, its own `AppId` and folder and includes chat's, so the two install side by side. The shared `rueckgrat_client` package is pip installed by flet from `rueckgrat/client_common`, like on Linux.

The Release workflow builds both on `windows-2022` (Visual Studio 2022 and Inno Setup 6 are on the image) and attaches `dist/rueckgrat-<app>-*-x64*` to the release. To try the workflow from a branch: push the branch, Actions → Release → Run workflow, pick the branch under "Use workflow from", type the branch name as `ref` and untick "upload". The files are kept as artifacts of the run (Linux packages, APK and Windows installer).

## Client updates

The chat (Android, Linux, Windows) and the surveillance app (Linux, Windows) update themselves from the GitHub release of their hub's version, without an app store (#285).

- **Build number:** every build carries `assets/build.json` (`version` from changelog.md, `code` = `git rev-list --count HEAD`, `hash`), written by `prepare_flet_build` in install.sh and by `scripts\windows_installer.ps1`. The code is also flet's `--build-number` (Android's versionCode), so CI checks out the full history (`fetch-depth: 0`). An app installs a build with a higher code only.
- **Update entry:** every build writes `dist/rueckgrat-<app>-update-<platform>.json` next to its files (`update_entry` in install.sh, the Windows script): `{app: {platform: {version, code, files: {kind: {file, sha256, size}}}}}`, platform `android`, `linux-x86_64`, `linux-aarch64` or `windows`, kind `apk`, `exe`, `deb`, `rpm`, `archlinux`, `tar.gz` or `AppImage`. The release workflow attaches it to the release with the builds. Local `--apk` and `--linux-packages` builds write it too but publish nothing.
- **Apps:** `ClientUpdate` (`rueckgrat_client/utils/client_update.py`) takes the hub's version from its heartbeat and asks `GitHubRelease` for the release tagged `v<version>` or `<version>` (`api.github.com/repos/tanzfisch/Rueckgrat/releases/tags/…`, no token, the system's CAs). It looks at the start, every 4 hours, when the hub's version changes and right away when the hub blocks the chat for its API. Its update entry names this platform's file; a higher code is downloaded into the app's cache, checked against sha256 and size and handed to the platform's installer. No GitHub, no release or no entry: nothing happens. When GitHub's limit of 60 requests an hour is reached it is not asked again before the limit resets.
- **Installers:** Android: the extension `flet_apk_installer` (PackageInstaller, silent from Android 12 on once the user allowed "install unknown apps"). Windows: the Inno setup runs with `/VERYSILENT /RELAUNCH=1` (only an install by the setup, not the zip). Linux: an AppImage is replaced, a tar.gz folder is swapped, both start again. A deb, rpm or Arch package shows the one line that installs the downloaded package (`sudo apt install …`). A source checkout or `run.sh` never updates itself. The chat's Settings, Preferences, Updates switches it off (surveillance: `[app] auto_update = false`).
- **Android signing:** Android installs an update only with the installed app's signature. The release APK is signed with the release key from the repository secrets `ANDROID_KEYSTORE_BASE64` (`base64 -w0` of the keystore), `ANDROID_KEYSTORE_PASSWORD` and `ANDROID_KEY_ALIAS`; without the secret the APK job fails. Back the keystore up. Local `./install.sh --apk` builds use the key the `FLET_ANDROID_SIGNING_*` variables name, else `~/.android/debug.keystore`: a separate dev line, the phones don't take release updates over it (and the other way round) without a reinstall.

## Laya tuning

Add tune data to rueckgrat/hub/laya_tune/dataset.jsonl then run:

```bash
cd rueckgrat/hub
./laya_tune/tune.sh
```

## better logging

Install doozle-agent on remote machines

```
docker run -d --name dozzle-agent \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -p 7007:7007 \
  amir20/dozzle:latest agent
```

Install doozle on your machine refering to the remote machines. For Example:

```
docker run -d --name dozzle \
  -p 8088:8080 \
  -e DOZZLE_REMOTE_AGENT=192.168.1.10:7007,192.168.1.11:7007 \
  amir20/dozzle:latest
```

Then open with http://localhost:8088/ in browser

## Network drive

The files the AI works with (bash, written documents, one folder per contact) can be mounted on your computer as a network drive, over WebDAV or SMB. Log in with your hub user name and password (make sure the user has a password). The app's settings, tab Network, list each contact's folder address with a copy button.

Use the hub machine's name or address in your network for `rueckgrat.hub`.

The AI can write a contact's files while you have them open, over WebDAV or SMB. Nothing holds it back, so know when it's working on them.

Virtual environments, caches and installed packages are not shared, they only work where they were made. They don't show up on the drive and can't be created there; copying a folder leaves them out. The AI keeps them in its sandbox. Configure the list with `HUB_FILE_SHARE_EXCLUDE` in `rueckgrat/.env`, comma separated, for example `HUB_FILE_SHARE_EXCLUDE=.venv,venv,__pycache__,build`. Names match whole file or folder names at any depth. The default list is `.venv,venv,__pycache__,node_modules,.mypy_cache,.pytest_cache,.ruff_cache,.tox,.nox,.gradle,.cache`; without the variable (or empty) the hub uses the same list.

### Using WebDAV

The hub can share the AI's sandbox files over WebDAV, one folder per contact, named `<name> (<id>)`. Turn it on with **File share kind** (`webdav` or `smb`) on the hub's Cluster page (**Advanced** tab, **File Sharing**) and log in with your hub user name and password. Always go through Caddy (`https://rueckgrat.hub/dav/`), never the plain hub port, or the password travels unencrypted.

WebDAV is served by the hub through its https address, so it also works from outside your network (Cloudflare tunnel):

- **Linux**: in the file manager (Nautilus, Dolphin, Thunar) open `davs://rueckgrat.hub/dav/`, or `gio mount davs://rueckgrat.hub/dav/`, or with davfs2: `sudo mount -t davfs https://rueckgrat.hub/dav/ /mnt/rueckgrat`
- **macOS**: Finder, Go, Connect to Server, `https://rueckgrat.hub/dav/`
- **Windows**: Explorer, This PC, Map network drive, `https://rueckgrat.hub/dav/` (the hub's certificate must be trusted by Windows)

A good way to work in the share on Linux is davfs2 for the mount and direnv for a venv that lives outside it.

### Mount the share with davfs2

```
sudo apt install davfs2      # answer "Yes" to letting unprivileged users mount
sudo usermod -aG davfs2 $USER
mkdir -p ~/rueckgrat ~/.davfs2/certs
```

Log out and back in so the group change takes effect.

Add this line to `/etc/fstab` (replace `martin` with your user):

```
https://rueckgrat.hub/dav/  /home/martin/rueckgrat  davfs  user,noauto,rw,uid=martin,gid=martin  0  0
```

Store the login so it isn't asked every time:

```
echo 'https://rueckgrat.hub/dav/ <user> <password>' >> ~/.davfs2/secrets
chmod 600 ~/.davfs2/secrets
```

The hub uses a self-signed certificate. Copy it (or Caddy's root CA) to `~/.davfs2/certs/rueckgrat.pem` and add this line to `~/.davfs2/davfs2.conf`:

```
trust_server_cert ~/.davfs2/certs/rueckgrat.pem
```

Mount and unmount:

```
mount ~/rueckgrat
umount ~/rueckgrat
```

davfs2 caches files locally and uploads a file when it's closed, so a save can take a moment to reach the AI.

The app's settings (tab Network, below the hub connection, only with a file share) list the folders' addresses: `GET /file_share` gives `FileShare.connect` (`SandboxDav` / `SandboxSmb`: title, notes, the user's contacts with a folder, each name and address; `null` without a file share). The addresses use the host the app reached the hub with (the request's `Host`), SMB's the hub's `HUB_SMB_PORT` (compose passes it to the hub too). SMB leaves out the contacts without a share yet and adds a note when the user has no SMB login yet. The mount commands stay here: davfs2 above, mount.cifs below.

### Using SMB

With `HUB_FILE_SHARE=smb` the `smb` service (`rueckgrat/smb`, Samba, compose profile `smb`) shares each contact's files as an SMB share named `<name> (<id>)`. Only the contact's user can open it and sees it in the list.

SMB is faster than WebDAV and stays in your local network only. Log in to the app once after SMB is turned on (or after your password changed elsewhere): SMB needs a form of the password the hub only gets when you type it. A contact's share shows up once the AI has used its files.

Start it with the hub:

```
cd rueckgrat
docker compose --profile smb up -d --build hub smb
```

How it fits together:

- The hub writes the users and shares into the volume `hub_smb` (`/hub/smb` in the hub, `/state` in the smb service): `passwd` (one unix user `rg<user id>` per hub user, uid 20000 + id), `smbpasswd` (their NT hashes), `users.map` (the hub user name each logs in with) and `shares.conf` (the shares, included by `smb.conf`). It refreshes them every 15 s and right after a login. The smb service reloads its config when `shares.conf` changes. No restarts.
- SMB logins check an NT hash (MD4 of the password), and the hub keeps only the argon2 hash. So the hub takes the NT hash when the password is typed: signup, login, password change. It's dropped when the hub password changes another way, for example through hub management, until the user logs in again. Empty passwords get no SMB login.
- The shares are the contacts' docker volumes, read straight from docker's volumes folder. The folder is passed to the smb service as `HUB_SMB_VOLUMES` (`docker info`'s root plus `/volumes`, default `/var/lib/docker/volumes`). Samba works in them as the sandbox user (uid 1000), so what you create belongs to the AI's sandbox user too. A share exists once the contact's volume does, which is after the AI first used its files.
- Excluded names are `veto files`: hidden, can't be opened or created, and a folder holding only those can still be deleted.
- SMB3 only, signing required, encryption when the client supports it. No guests. Clients from private addresses only (`hosts allow`), published on IPv4 at `HUB_SMB_PORT` (default 445; the container listens on 445 either way). Set it in `rueckgrat/.env` when something on the host already uses 445.

Mount on Linux with a credentials file:

```
sudo apt install cifs-utils
printf 'username=<user>\npassword=<password>\n' > ~/.smb-rueckgrat && chmod 600 ~/.smb-rueckgrat
sudo mkdir -p /mnt/lena
sudo mount -t cifs "//rueckgrat.hub/Lena (3)" /mnt/lena -o credentials=$HOME/.smb-rueckgrat,uid=$(id -u),gid=$(id -g),vers=3.1.1
```

or in `/etc/fstab` (`\040` is a space):

```
//rueckgrat.hub/Lena\040(3)  /mnt/lena  cifs  credentials=/home/martin/.smb-rueckgrat,uid=martin,gid=martin,vers=3.1.1,noauto,user  0  0
```

With `HUB_SMB_PORT` other than 445, add `port=<n>` to the mount options (both lines above), use `smb://rueckgrat.hub:<n>/...` for gio and macOS and `smbclient -p <n>`. Windows only connects to 445.

Without root: in the file manager open `smb://rueckgrat.hub/`, or `gio mount "smb://rueckgrat.hub/Lena (3)"`. It's mounted under `/run/user/$(id -u)/gvfs/`. `smbclient -L //rueckgrat.hub -U <user>` lists your shares. macOS: Finder, Go, Connect to Server, `smb://rueckgrat.hub`. Windows: Explorer, `\\rueckgrat.hub`, then right-click a contact, Map network drive, or `net use L: "\\rueckgrat.hub\Lena (3)" /user:<user>`.

### Keep the venv outside the share with direnv

A venv only works on the machine that made it, and it's slow over the network, so keep it outside the share.

Install [uv](https://docs.astral.sh/uv/) and direnv:

```
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo apt install direnv
echo 'eval "$(direnv hook bash)"' >> ~/.bashrc
source ~/.bashrc
```

Create the venv outside the share and install the project's requirements:

```
cd ~/rueckgrat/<contact>/<project>
uv venv ~/.venvs/<project>
VIRTUAL_ENV=~/.venvs/<project> uv pip install -r requirements.txt
```

Create a file `.envrc` in the project folder:

```
export VIRTUAL_ENV=~/.venvs/<project>
PATH_add "$VIRTUAL_ENV/bin"
```

Allow it once:

```
direnv allow
```

From now on the venv is active whenever you `cd` into the project folder, and `python main.py` uses it.
