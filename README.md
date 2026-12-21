# <img src="rueckgrat/chat/assets/icons/logo.png" width="50" alt="Logo">ückgrat

**AI tools running private and local.**

**Status**: Alpha. Experimental, under active development.

- expect rough edges and changes between releases
- ready-made installers for chat (Linux, Windows and Android) and surveillance (Linux and Windows) are on the [releases page](https://github.com/tanzfisch/Rueckgrat/releases)
- the backend (hub, nodes and services) is installed with the [install script](#linux)
- see the [changelog](https://github.com/tanzfisch/Rueckgrat/blob/master/changelog.md) for more details

# Features

Rückgrat is a self-hosted AI platform: a backend (hub and nodes) plus a chat client for everyday use, from quick questions and agent jobs to tools and companions. Quality of the experience depends on the models you run which is limited by the hardware you have available.

## Backend

- runs on Linux only
    - Debian ✅
    - Ubuntu (not tested)
    - Fedora (not tested)
    - Arch (not tested)
    - openSUSE (not tested)
- multi-host: one **hub** (control + DB + STT) and one or more **nodes** (workers)
- Caddy for HTTPS
- services running on the nodes, each one optional except the LLM
    - LLM using llama.cpp (llama-server), required
    - instruct LLM (second llama-server) for fast tool detection next to Laya
    - image generation via Diffusers / SDXL
    - STT using Silero VAD + faster-whisper
    - TTS using Chatterbox
    - text embeddings using fastembed for long-term memory
    - tool detection and memory filtering using Laya
- GPU: NVIDIA and AMD. Intel GPUs are not supported/tested.

### Agent Jobs

- one agent works on the job in a loop, keeping its plan and notes in the project folder
- a follow-up in the same conversation continues the same project; messages in the chat reach the running job
- progress is shown in the chat; results are reported as the final answer
- details: [Agents](docs/agents.md)

### Persistent Companion

- opt-in per contact; may write first between conversations
- plans its day each night: events, news, a reflection and check-ins
- may send a message, sometimes with a photo
- details: [Companion passes](docs/agents.md#companion-passes)

### Offline with Project NOMAD

- an optional offline library in your network
- fallback for *websearch* and *show_map* when the internet is down
- register it with the hub during installation
- details: [Project NOMAD](DEVELOPMENT.md#project-nomad)

### Access AI's files as a network drive

- mount the AI's files over WebDAV or SMB, one folder per contact
- log in with your hub user name and password
- folder addresses are listed in the app's Network settings
- details: [Network drive](DEVELOPMENT.md#network-drive)

### Tools available to the AI
| Name | Description |
|-|-|
| bash | run bash commands in a sandbox |
| calculate | calculate given expression |
| convert | conversion between numerous units and currencies (exchange rates are saved once a day, so currencies still convert without internet) |
| current_time | current time for given location |
| date_calc | date calculations |
| fetch_url | fetch content for given URL |
| find_tools | helps the AI to find tools it needs |
| generate_image | generate an image on request or on its own |
| join_files | join audio or text files from the sandbox into one file in the given order (e.g. audiobook chapters), used by agent jobs and tasks |
| make_pdf | make a PDF document from markdown, with flow charts and other charts drawn from mermaid blocks, downloadable by the user in chat |
| show_map | show a place on an OpenStreetMap map in the chat, tapping it opens the maps app |
| poll | ask the user a question with options to pick from in the chat |
| price_finder | looks for the best price of something and then shows you a ranked result in the chat |
| remember | keep a short fact about the user, per contact |
| search_memory | find saved facts by meaning (384-dimension vectors, sqlite-vec on the hub) |
| spawn_job | hand a bigger task to a background agent job that reports back when it is done; also how code is written and run (its workers use bash, read_file and edit_file in a loop until the goal's check passes) |
| task | do something at a set time, once or repeating (reminders, alarms, wake-up calls, daily news or a price check); also list, change and cancel these tasks |
| take_photo | generate a photo of self, user, or both from current context |
| text_to_speech | speak a short text or text files (e.g. the chapters of an audiobook) with the contact's voice, or the voice chosen in the preferences, into one audio file (WAV, MP3 or Ogg), downloadable by the user in chat |
| weather | weather forecast for given location |
| websearch | search the web and the offline library when requested or needed; a Wikipedia article among the top hits includes its summary |
| write_file | write text or code files, downloadable by the user in chat |
| share_file | attach files or folders already in the sandbox to the answer, downloadable by the user in chat |
| reset_sandbox | start the contact's sandbox over from the clean image (files kept), or on request bring its files back to the backup made before the last agent job |

## Frontend Tools

### Chat
- running on Linux, Windows and Android
- chat with a locally installed LLM
- several conversations per contact
- in-chat image generation based on use prompt
- self image generation. Like taking a picture of self based on current context.
- maps, polls and price rankings shown in the chat
- source links under answers that used the web
- code highlighting, copy button on code blocks and blockquotes
- files from the AI: one file as itself, several files of one answer as a single zip
- preview text files in the chat with syntax highlighting, without downloading them
- file browser for the files of a conversation
- speak into the chat with the mic (needs an STT node)
- spoken answers start playing while the text is still streaming
- progress of background agent jobs in the chat, with a cancel button
- contacts, character templates, character-creation wizard, settings
- choose a voice for a contact (predefined or your own recording, needs a TTS node)
- view and delete a contact's memories
- opt-in companion per contact, from the contact profile
- assiting a conversation with someone in an other language (using your own llm for translation)
- transcribe: record a transcript, bookmark moments, edit the text, export as markdown, get a summary or a cleaned-up copy (recording needs an STT node)
- image generation tool and a gallery of your images (needs an image node)
- tasks and alarms (list, change or cancel them); alarms can ring in the app
- notifications when a reply or image is ready
- dark or light theme and text size
- Enter sends a message (or Ctrl+Enter when that is off)
- a banner when the hub is unreachable or a configured service is down

Some screenhots of the app ...

<img src="docs/screenshots/contact_list.png" width="200" alt="contact list"> <img src="docs/screenshots/chat_image.png" width="200" alt="image gen in chat"> <img src="docs/screenshots/chat_foto.png" width="200" alt="self image in chat"> <img src="docs/screenshots/translate.png" width="200" alt="code in chat">

... [youtube](https://youtube.com/playlist?list=PLEiDLLdcvZI8&si=xLnlNBgkKbJ4BABX) playlist

# Getting started

## Linux

```bash
wget https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/install.sh
chmod +x install.sh
./install.sh
```

The installer supports multi-host deploy, component selection (native chat, native surveillance client, hub, node, llama-server, ImageGen, TTS, STT, text embeddings, Laya decisions, camera relay), an optional Cloudflare tunnel, an optional [Project NOMAD](#offline-with-project-nomad) in your network, an optional [network drive](#access-ais-files-as-a-network-drive) (WebDAV or SMB) of the AI's files and an optional Android APK of the chat client.
Before each component it says in a line or two what the component brings and what is missing without it. The LLM (llama-server on one node) is required, and the installer warns when no host runs one.

In a terminal the setup is a tree of screens made with [gum](https://github.com/charmbracelet/gum): first the machines, then for each machine its features (hub, node, chat client, surveillance client), then a settings form per feature with the defaults filled in (enter on "continue" keeps them), then the extras (Cloudflare tunnel, default users, Android APK) and a summary to install, go back or cancel. The title bar always shows where you are, e.g. `host 192.168.2.39 › node › settings`, and esc goes one screen back without losing your answers. The installer downloads gum (a pinned version, checked against its sha256) to `~/.cache/rueckgrat` the first time. Without internet, with `-c` or `-y`, or with `--plain` it asks its plain questions instead.

Run chat natively:

```bash
cd rueckgrat/chat
./run.sh
```

The camera relay (a node service) and the native surveillance client are off unless you say yes to them, the default answer is no. The camera relay finds IP cameras in the node's network and relays their live streams through the hub, so the installer switches that node to host networking and needs Docker Compose 2.24 or newer (it stops with an explanation when yours is older). The surveillance client works without the chat client: it asks for the hub, installs libmpv and GStreamer with your distro's package manager, makes its own venv and starts with:

```bash
cd rueckgrat/surveillance
./run.sh
```

See [rueckgrat/surveillance](rueckgrat/surveillance/README.md) for how the parts fit together, and [Cameras](docs/cameras.md) for how to add Reolink, Tapo and other IP cameras.

Alternatively clone first and then install:

```bash
git clone https://github.com/tanzfisch/Rueckgrat.git
cd Rueckgrat
./install.sh
```

Reinstall from a saved config, skipping the setup questions:

```bash
./install.sh -c rueckgrat/config/config_example.json -y
```

### Running multiple hosts

**What every machine needs**

- `ssh` and `rsync` installed
- the same user name on every machine, and that user is allowed to use sudo
- your ssh key, so the installer can log in from the machine you install from

The user should also be in the `docker` group, so it can run the containers. If docker was not installed already the installer adds it after it installs Docker automatically.

**Recommended: a separate user for Rueckgrat**

The easiest way is a separate user just for Rueckgrat, with your ssh key and sudo without a password. Then the installer never asks for a password. Set it up as described in [Creating a Rückgrat user](#creating-a-rückgrat-user), then install with:

```bash
./install.sh -u rueckgrat
```

`-u` tells the installer which user to log in as on every machine. Without it, it uses the user you are logged in as. Rueckgrat is then installed in that user's home folder (`~/Rueckgrat-install`).

Keep in mind that sudo without a password means anyone who gets your ssh key can do anything on those machines. Protect your key with a passphrase.

**Picking the machines**

The installer searches your LAN for machines it can install on (your ssh key works there, the user has sudo, `rsync` is installed) and lists them. Select them with `x`, "add a machine by its address" types an IP (with `--plain`: pick one by its number or type an IP, an empty answer ends the list). `--no-scan` skips the search.

### Creating a Rückgrat user

The installer logs in to every machine with ssh and needs sudo there to install Docker, packages and the containers. With your normal user it has to ask for your sudo password on each machine, and Rückgrat ends up mixed in with your own files. A separate user with your ssh key and sudo without a password lets the installer, and later reinstalls and updates, run on all machines without asking for anything, and keeps everything Rückgrat installs in that user's home folder, apart from your own account.

Run this from the machine you install from, once for every machine (`HOST` as you reach it with ssh, `localhost` for this one). It asks for your sudo password on that machine:

```bash
HOST=localhost
ssh -t $HOST 'sudo bash -c "
  id rueckgrat >/dev/null 2>&1 || useradd -m -s /bin/bash rueckgrat
  usermod -aG sudo rueckgrat 2>/dev/null || usermod -aG wheel rueckgrat
  echo \"rueckgrat ALL=(ALL) NOPASSWD: ALL\" > /etc/sudoers.d/rueckgrat
  chmod 0440 /etc/sudoers.d/rueckgrat
  install -d -m 700 -o rueckgrat -g rueckgrat /home/rueckgrat/.ssh
  getent group docker >/dev/null && usermod -aG docker rueckgrat || true
"'
ssh $HOST 'sudo tee -a /home/rueckgrat/.ssh/authorized_keys >/dev/null && sudo chown rueckgrat:rueckgrat /home/rueckgrat/.ssh/authorized_keys && sudo chmod 600 /home/rueckgrat/.ssh/authorized_keys' < ~/.ssh/id_ed25519.pub
ssh rueckgrat@$HOST 'sudo -n true && echo OK'
```

The last line prints `OK` when the key login and sudo without a password work.

### Uninstall

```bash
./uninstall.sh
```

It searches the LAN for machines with Rückgrat (or takes them as arguments, e.g. `./uninstall.sh 192.168.2.10`), shows what it found on each and asks before it removes anything: the Rückgrat containers, images and network, `~/Rueckgrat-install` and the chat certificate. Your data volumes (users, chats, images, voices, files) and the downloaded models are only deleted when you say yes to the separate questions, or with `--volumes` and `--models`. `--dry-run` only shows what would be removed. To only stop Rückgrat without removing anything, use `./uninstall.sh --stop` (or answer `s` when it asks per machine); start the containers again with `docker start $(docker ps -aq --filter label=com.docker.compose.project=rueckgrat)`. Docker, the NVIDIA toolkit and the packages the installer added stay, and so does a git checkout you installed from.

## Android

Make sure to run the installer at least once before so it can generate the caddy certificate the client needs.
Either select build apk in the installer or alternatively you can manually build the apk with:

```bash
./install.sh --apk
adb install -r dist/rueckgrat-chat[version].apk
```

## Chat packages for Linux

The installer can also pack the chat client for Linux: a `.deb` (Debian, Ubuntu), an `.rpm` (Fedora, RHEL, openSUSE), a `.pkg.tar.zst` (Arch), a `.tar.gz` and an `.AppImage` for every other distribution. They are built for the CPU of the machine you build on, and need its GTK 3 development files. Run the installer at least once before so it can generate the caddy certificate the client needs.

```bash
./install.sh --linux-packages
sudo apt install ./dist/rueckgrat-chat[version]-x86_64.deb
```

The app lands in `/opt/rueckgrat-chat`, started with `rueckgrat-chat` or from the application menu.

The surveillance app is packed the same way with `./install.sh --linux-packages surveillance`: `rueckgrat-surveillance` in `/opt/rueckgrat-surveillance`, menu entry "Rückgrat Surveillance". It needs libmpv for the video (the build installs `libmpv-dev`); the release packages are built on Ubuntu 24.04 and need libmpv.so.2, so Debian 13, Ubuntu 24.04 or newer.

Publishing a GitHub release also builds these packages of chat and surveillance for x86_64 and aarch64, and the Android APK, and attaches them to the release. To build them again for an existing tag, run the Release workflow from the Actions tab.

## Chat installer for Windows

Download `rueckgrat-chat-[version]-x64-setup.exe` from the [latest release](https://github.com/tanzfisch/Rueckgrat/releases/latest) and run it. It installs the chat client for the current user only (no admin rights) in `%LOCALAPPDATA%\Programs\Rueckgrat`, with a Start menu entry "Rückgrat", an optional desktop icon and an uninstaller; installing a newer one updates it in place. The `.zip` of the release holds the same app and runs from any folder.

To build it yourself you need Windows 10 or 11 (64 bit), Python 3.13, git, Visual Studio or the Build Tools with the "Desktop development with C++" workload, [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`) and Windows' Developer Mode (Flutter needs it for symlinks). Run the installer at least once before so it can generate the caddy certificate the client needs, and copy `rueckgrat/caddy/rueckgrat-caddy.cert` to the Windows machine, without it the app asks to trust the hub when it first connects.

```powershell
cd Rueckgrat\rueckgrat\chat
.\install.ps1 -Installer
```

The files land in `dist\`. Publishing a GitHub release builds them as well and attaches them to the release.

The surveillance app has its own installer, `rueckgrat-surveillance-[version]-x64-setup.exe` (in `%LOCALAPPDATA%\Programs\RueckgratSurveillance`, Start menu entry "Rückgrat Surveillance"), built from the repository root with `.\scripts\windows_installer.ps1 surveillance`.

## Windows

Native client only, to run it from the source (the installer above is the easier way):

```powershell
git clone https://github.com/tanzfisch/Rueckgrat.git
cd Rueckgrat\rueckgrat\chat
.\install.ps1
.\run.ps1
```

# Models

Edit `rueckgrat/node/data/registry.json` to add models to the registry

Manage installs with the registry manager.

Launch any node container then run the following to control it's registry

```bash
docker exec -it rueckgrat_node python -m app.registry_manager --help
docker exec -it rueckgrat_node python -m app.registry_manager list -v
docker exec -it rueckgrat_node python -m app.registry_manager list -v -t llm
docker exec -it rueckgrat_node python -m app.registry_manager install [model_name]
docker exec -it rueckgrat_node python -m app.registry_manager nodes
```

Models default location is `/var/lib/Rueckgrat/models` on the host.

# Hub management

Invites and users are managed with the hub management tool. Run the hub container, then use it inside the hub container as follows

```bash
docker exec -it rueckgrat_hub python -m app.hub_management --help
docker exec -it rueckgrat_hub python -m app.hub_management invite create --email [e-mail]
docker exec -it rueckgrat_hub python -m app.hub_management invite list
docker exec -it rueckgrat_hub python -m app.hub_management user create [user_name]
docker exec -it rueckgrat_hub python -m app.hub_management user list
docker exec -it rueckgrat_hub python -m app.hub_management companion status [contact_id]
docker exec -it rueckgrat_hub python -m app.hub_management maintenance status
docker exec -it rueckgrat_hub python -m app.hub_management stats
docker exec -it rueckgrat_hub python -m app.hub_management offline status
docker exec -it rueckgrat_hub python -m app.hub_management offline nomad [url | --clear | --reset]
docker exec -it rueckgrat_hub python -m app.hub_management offline simulate [on | off]
docker exec -it rueckgrat_hub python -m app.hub_management log-level [debug | info | warning | error | critical]
docker exec -it rueckgrat_hub python -m app.hub_management protocol list
```

**Note: The invite token is printed only once, copy it immediately.**

To let the AI read websites on your home network or on the hub machine, see [Local web pages](DEVELOPMENT.md#local-web-pages).

# Hardware requirements

There is no minimum requirements but for a good experience about 40 GB of VRAM in total is a comfortable minimum.
To be able to run the stack with useful models. It can sit in one machine or be spread over several cards or machines.

Following an example setup that worked fine for the dev

| Component | HW specs | VRAM usage |
| --- | --- | --- |
| LLM (Dolphin Venice Edition Q4) | AMD RX 7900 XTX 24GB | ~22 GB |
| Image generation (DreamShaperXL_Turbo_V2-SFW) | AMD RX 9060 XT 16GB | ~12-13 GB |
| TTS (Chatterbox) | NVIDIA RTX 3080 10GB | ~4-5 GB |
| Text embeddings (bge-small-en-v1.5) | CPU | 0 GB |

See [config_example.json](rueckgrat/config/config_example.json) for the dev setup.

# Development

If you like to contribute please check out [DEVELOPMENT.md](DEVELOPMENT.md).

# FAQ

| Issue/Question | Answer |
| --- | --- |
| The chat bot seems to fail doing anything right | Use at least a 24B LLM (e.g. `cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L`). Smaller models often fail to generate valid JSON tool calls. |
| What does Rückgrat mean? | Rückgrat (or the alternative spelling Rueckgrat) is German for spine. Idea was to create a framework that is the base for a bunch of tools. Plus it looks cool as a logo. |
| Can I use Rückgrat for commercial projects? | No. |
| A model is missing | Install it with the [registry manager](#registry-manager), e.g. `docker exec -it rueckgrat_node python -m app.registry_manager install [model_name]`. |

# Special thanks to

✨ **Gebrielle** 🎉

🎊 **spychodelics** 🚀

👶 **Naomi** 🍼
