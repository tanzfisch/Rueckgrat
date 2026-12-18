# Rückgrat surveillance

The cameras on your network, live, through your Rückgrat hub (#273). The app is only a remote control and view:
it asks the hub to scan for cameras, lists them, lets you name them and enter their logins, and plays their streams.
Finding cameras, looking up their streams and relaying them happen on a node with the camera_relay module.
How to prepare Reolink, Tapo and other IP cameras for Rückgrat is in [docs/cameras.md](../../docs/cameras.md).

## How it fits together

    surveillance app --HTTPS (Bearer)--> hub --HTTP--> node: camera_relay
                                          |              discovery (ONVIF WS-Discovery, mDNS, RTSP/ONVIF port probe)
                                          |              stream lookup (ONVIF profiles, else known RTSP paths)
                                          |              go2rtc (RTSP from the cameras -> fragmented MP4)
                                          +-- cameras, their logins and streams in the hub's database

- A scan runs only when you press Scan. Every discoverer runs on each scan, and new cameras are saved for your user.
- Camera logins are stored on the hub with the camera. They are never shown again after you enter them, never
  listed, and never logged. The hub hands them to the node only to look up streams and set up go2rtc. The node keeps
  them in memory only.
- Streams are fragmented MP4 over HTTP(S), node -> hub -> app. The grid plays each camera's sub stream, and a
  camera on its own plays its main stream. The player is mpv (flet-video) with its low-latency profile, so expect
  about half a second to a second and a half of delay. When a stream can't play, the tile shows a still image every
  two seconds instead.
- Push-to-talk (the mic button of a camera on its own, tap to talk, tap again to stop) goes the other way: the app
  records the mic (chat's AudioStreamer, 16 kHz mono PCM) over a websocket to the hub (/ws/cameras/{id}/talk), the
  hub streams it on to the node, and the node's go2rtc plays it on the camera's speaker through the RTSP backchannel
  (ONVIF Profile T), in whatever codec the camera takes. go2rtc opens an RTSP session of its own for each talk and
  closes it when the talk ends. The camera's sound is muted while you talk. A camera without an RTSP backchannel
  answers "this camera takes no audio": TP-Link Tapo cameras (e.g. the C100) talk only over their own protocol
  (go2rtc's tapo:// source, which needs the Tapo cloud password), not over RTSP.

## Installing

./install.sh asks for both parts, and the default answer to each is no: "camera relay" under the node's services, and
"native surveillance client". The client's answer is saved as "surveillance": {} in the host's config entry, the
relay's as {"type": "camera_relay"} among the node's services, so a reinstall from the saved
config (./install.sh -c FILE) asks nothing. The relay switches the node to the host network and needs Docker Compose
2.24 or newer. The client installs the player libraries for your distro (Fedora has libmpv in RPM Fusion), a .venv here
and requirements.txt. The rest of this page is what the installer does, by hand.

Packages (#277): `./install.sh --linux-packages surveillance` builds .deb, .rpm, Arch, .tar.gz and .AppImage (rueckgrat-surveillance,
needs libmpv), `scripts\windows_installer.ps1 surveillance` the Windows installer and zip, both into dist/ like chat's. A published
release builds and attaches them too. The packaged app keeps its settings in the same place and asks for the hub at its first start.

## Getting go2rtc (on the node)

Add the module to the node's services in the infrastructure config, as {"type": "camera_relay"}, and deploy the
node again with the installer. The node image then downloads the go2rtc release binary (version and SHA-256 pinned
in node/Dockerfile) to /usr/local/bin/go2rtc. The binary is used as released, not patched. The installer also adds
compose.cameras.yml, which puts the node on the host network so discovery can reach the cameras' LAN
(multicast and broadcast don't cross Docker's bridge).

For a node outside Docker, put the go2rtc binary from https://github.com/AlexxIT/go2rtc/releases on the PATH or
point GO2RTC_BIN at it, and set USE_CAMERAS=true. GO2RTC_API_PORT (default 1984) is the port go2rtc's API uses on
127.0.0.1 only.

## Running the app (desktop)

The app runs on its own, the chat client is not needed (and not read): its settings are in
~/.config/RueckgratSurveillance/surveillance.conf (the hub's host and port, the login session), next to the
certificates it trusts. The installer asks for the hub and writes them (an IP address gets the hub's name rueckgrat.hub
in /etc/hosts, the hub's certificate is made for that name). By hand: python -m app.surveillance_config HOST PORT, or
start the app and it asks. At the first connection it shows the hub certificate's fingerprint and you trust it (trust
on first use, like chat). It needs only the libraries below and requirements.txt (sounddevice and PortAudio for push-to-talk).

    sudo apt install libmpv2 libgstreamer-plugins-base1.0-0 libportaudio2   # Debian/Ubuntu: the video player, the mic
    cd rueckgrat/surveillance
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    ./run.sh

The code it shares with chat is the rueckgrat_client package in ../client_common (#274): common, the hub client
(utils: hub.py, hub_trust.py and audio_streamer.py, the mic for push-to-talk) and the camera views (ui), without the rest
of chat's utils. requirements.txt installs it editable (-e ../client_common), flet build through [tool.flet.dev_packages].
