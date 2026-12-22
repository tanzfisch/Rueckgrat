# <img src="rueckgrat/chat/assets/icons/logo.png" width="50" alt="Logo">ückgrat

**AI tools running private and local.**

**Status**: Alpha. Experimental, under active development.

- expect rough edges and changes between releases
- ready-made installers for chat (Linux, Windows and Android) and surveillance (Linux and Windows) are on the [releases page](https://github.com/tanzfisch/Rueckgrat/releases)
- the backend (hub, nodes and services) is installed with [rueckgrat-agent](#linux)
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
- connect it to the hub on the hub's Cluster page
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

The backend (hub, nodes and services) is installed with **rueckgrat-agent**, a small service that runs on every Rückgrat machine. Install the agent on each machine, then set up the hub and the nodes in a browser. The machines find each other on the LAN.

### Prerequisites

- a Linux host with systemd (Debian, Ubuntu, Fedora, Arch or openSUSE)
- Docker with the Docker Compose plugin. The agent installer installs Docker if it is missing.
- for NVIDIA GPUs: the NVIDIA Container Toolkit (`nvidia-ctk`). The agent installer only warns when it is missing.
- for AMD GPUs: `/dev/kfd` and `/dev/dri` on the host
- internet access while the machines download the Rückgrat source and build the images

### Install rueckgrat-agent

On each machine, install the prebuilt agent from the latest [GitHub release](https://github.com/tanzfisch/Rueckgrat/releases):

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/install.sh | sudo bash
```

The installer picks the prebuilt `rueckgrat-agent-linux-<arch>` binary for the machine's CPU (`x86_64` or `aarch64`), downloads it together with its `.sha256` file from the latest release, checks the checksum and installs it as a systemd service.

To install the agent from a specific release tag instead of the latest one:

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/install.sh | sudo RUECKGRAT_AGENT_TAG=v0.51.0 bash
```

`RUECKGRAT_AGENT_URL=<url>` installs a binary from another address instead, optionally checked against `RUECKGRAT_AGENT_SHA256=<hash>`. `RUECKGRAT_REPO=<owner>/<repo>` uses another GitHub repository (default `tanzfisch/Rueckgrat`), and `RUECKGRAT_AGENT_PORT=<port>` changes the agent's port (default `8443`).

**From source**: build the agent and install the local build (used when `rueckgrat/agent/build/rueckgrat-agent` exists next to `install.sh`):

```bash
git clone https://github.com/tanzfisch/Rueckgrat.git
cd Rueckgrat/rueckgrat/agent
sudo apt install build-essential cmake ninja-build pkg-config libssl-dev git   # Debian/Ubuntu
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
sudo ./install.sh
```

See [rueckgrat/agent](rueckgrat/agent/README.md) for the build dependencies and details.

The installer puts the binary in `/usr/local/bin/rueckgrat-agent`, keeps its data in `/var/lib/rueckgrat-agent` and starts the systemd service `rueckgrat-agent`, which serves HTTPS on port `8443`. At the end it prints the address to open, e.g. `https://<host-ip>:8443`. The agent uses a self-signed certificate, so the browser warns the first time; continue anyway.

### Start a Hub

On the first machine open `https://<host-ip>:8443` in a browser. Under **Start a new Hub here**:

1. enter a **Cluster name** (e.g. `production`)
2. optionally change the **Source** under **Advanced**: a Rückgrat source tarball URL (`.tar.gz`) or a local checkout path. The Hub image is built locally from it.
3. click **Start Hub**

The page shows the build progress and the build log, with **Cancel** and **Retry**. When the Hub runs, **Open Hub →** opens the Hub Management pages.

The Hub runs with Caddy in front of it: plain HTTP on port `14223` and HTTPS on port `443`.

### Create the admin account

The Hub starts in invite signup mode (`SIGNUP_MODE=invite`). While it has no users, its sign-in screen asks for the first **admin account** instead. This account gets all permissions and manages the Hub.

Then use the Hub Management pages:

- **Dashboard** (`/dashboard`): overview of the hub, the nodes, the services and their state
- **Cluster** (`/cluster`): pair nodes, choose the services and models in **Cluster Setup** (with **Auto-suggest** to place each service on a node that has room for it), connect [Project NOMAD](#offline-with-project-nomad) and an optional Cloudflare Tunnel, and deploy with **Apply & Deploy**. The **Advanced** tab holds the cluster settings (signup mode, ports, HTTPS / Caddy, file sharing, ...).
- **Users** (`/users`): create users, reset passwords and set permissions

The Hub picks the PyTorch CUDA build for each NVIDIA node from the CUDA version its driver reports (`TORCH_CUDA_INDEX`, `cu128` when unknown).

### Add more machines

Install rueckgrat-agent on each additional machine as above and open `https://<node-ip>:8443`. The page shows a 6-digit pairing code under **Join an existing Hub** and lists the Hubs it found on the LAN under **Discovered Hubs on LAN**. Open the Hub's **Cluster** page (from that list or at `http://<hub-ip>:14223/cluster`): the new machine appears under **Add / Discovered Nodes**, or add it with **Probe host** by its `IP:port`. Enter the pairing code and click **Approve & Pair**. Then give it services in **Cluster Setup** and click **Apply & Deploy**; the node downloads its models and builds its images locally.

The chat client and the surveillance client are separate apps, see the sections below and the [releases page](https://github.com/tanzfisch/Rueckgrat/releases).

Run chat natively:

```bash
cd rueckgrat/chat
./run.sh
```

For cameras, turn on **Security Cameras** for one node in **Cluster Setup**. That node runs the camera relay, which finds IP cameras in the node's network and relays their live streams through the hub, on the host network, and needs Docker Compose 2.24 or newer. The surveillance client works without the chat client and starts with:

```bash
cd rueckgrat/surveillance
./run.sh
```

See [rueckgrat/surveillance](rueckgrat/surveillance/README.md) for how the parts fit together, and [Cameras](docs/cameras.md) for how to add Reolink, Tapo and other IP cameras.

### Uninstall rueckgrat-agent

On each machine, remove the agent and the Rückgrat containers it deployed:

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/uninstall.sh | sudo bash
```

By default this keeps the data volumes (Hub DB, Caddy certs, files, contact backups) and the downloaded models (`/var/lib/Rueckgrat/models`, or the models directory set in **Cluster Setup**), so a later install can reuse them. Docker itself stays installed.

To also delete them, set `RUECKGRAT_PURGE_VOLUMES=true` (data volumes, locally built images and contact backups), `RUECKGRAT_PURGE_MODELS=true` (downloaded models) or `RUECKGRAT_PURGE_ALL=true` (both):

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/uninstall.sh | sudo RUECKGRAT_PURGE_ALL=true bash
```

From a checkout, run `sudo ./uninstall.sh` in `rueckgrat/agent` with the flags `--purge-volumes`, `--purge-models` or `--purge-all`; the piped script takes the same flags with `| sudo bash -s -- --purge-all`. `--dry-run` (or `RUECKGRAT_DRY_RUN=true`) only shows what would be removed and can run without root.

## Android

Download the APK from the [releases page](https://github.com/tanzfisch/Rueckgrat/releases), or build it from a checkout with the build script:

```bash
./install.sh --apk
adb install -r dist/rueckgrat-chat[version].apk
```

## Chat packages for Linux

The build script can also pack the chat client for Linux: a `.deb` (Debian, Ubuntu), an `.rpm` (Fedora, RHEL, openSUSE), a `.pkg.tar.zst` (Arch), a `.tar.gz` and an `.AppImage` for every other distribution. They are built for the CPU of the machine you build on, and need its GTK 3 development files. Ready-made packages are on the [releases page](https://github.com/tanzfisch/Rueckgrat/releases).

```bash
./install.sh --linux-packages
sudo apt install ./dist/rueckgrat-chat[version]-x86_64.deb
```

The app lands in `/opt/rueckgrat-chat`, started with `rueckgrat-chat` or from the application menu.

The surveillance app is packed the same way with `./install.sh --linux-packages surveillance`: `rueckgrat-surveillance` in `/opt/rueckgrat-surveillance`, menu entry "Rückgrat Surveillance". It needs libmpv for the video (the build installs `libmpv-dev`); the release packages are built on Ubuntu 24.04 and need libmpv.so.2, so Debian 13, Ubuntu 24.04 or newer.

Publishing a GitHub release also builds these packages of chat and surveillance for x86_64 and aarch64, and the Android APK, and attaches them to the release. To build them again for an existing tag, run the Release workflow from the Actions tab.

## Chat installer for Windows

Download `rueckgrat-chat-[version]-x64-setup.exe` from the [latest release](https://github.com/tanzfisch/Rueckgrat/releases/latest) and run it. It installs the chat client for the current user only (no admin rights) in `%LOCALAPPDATA%\Programs\Rueckgrat`, with a Start menu entry "Rückgrat", an optional desktop icon and an uninstaller; installing a newer one updates it in place. The `.zip` of the release holds the same app and runs from any folder.

To build it yourself you need Windows 10 or 11 (64 bit), Python 3.13, git, Visual Studio or the Build Tools with the "Desktop development with C++" workload, [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`) and Windows' Developer Mode (Flutter needs it for symlinks). At its first connection the app shows the hub certificate's fingerprint and asks you to trust it (trust on first use).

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

Users can be managed on the hub's Users page (`/users`). Invites and users are also managed with the hub management tool. Run the hub container, then use it inside the hub container as follows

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

The models of this setup are in [config_example.json](rueckgrat/config/config_example.json).

# Development

If you like to contribute please check out [DEVELOPMENT.md](DEVELOPMENT.md).

# FAQ

| Issue/Question | Answer |
| --- | --- |
| The chat bot seems to fail doing anything right | Use at least a 24B LLM (e.g. `cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L`). Smaller models often fail to generate valid JSON tool calls. |
| What does Rückgrat mean? | Rückgrat (or the alternative spelling Rueckgrat) is a German word, and it looks cool as a logo. |
| Can I use Rückgrat for commercial projects? | No. |
| A model is missing | Install it with the [registry manager](#models), e.g. `docker exec -it rueckgrat_node python -m app.registry_manager install [model_name]`. |

# Special thanks to

✨ **Gebrielle** 🎉

🎊 **spychodelics** 🚀

👶 **Naomi** 🍼
