# Cameras

This document explains how to get IP cameras into Rückgrat: what a camera needs to offer, how to prepare Reolink, TP-Link Tapo and other common brands, and what to check when a camera is not found or shows no picture.

How the surveillance parts fit together and how to install them is in [rueckgrat/surveillance](../rueckgrat/surveillance/README.md). Where the camera relay sits among the node services is in [Communication](communication.md#nodes).

# Before you start

- **The camera relay:** one node runs the camera relay (the `camera_relay` service). It is off unless you turn on **Security Cameras** for that node on the hub's Cluster page (**Cluster Setup**). The hub then puts that node on the host network with `compose.cameras.yml` (Docker Compose 2.24 or newer), because the discovery messages are multicast and do not cross Docker's bridge network.
- **Same network:** the cameras have to be in the same IPv4 network as that node. Multicast does not cross routers or VLANs.
- **Standard protocols:** Rückgrat connects to cameras over ONVIF and RTSP. It does not speak a maker's own protocol (Reolink's port 9000, Tapo's cloud, and so on), so a camera must have RTSP or ONVIF switched on.
- **Who can add cameras:** a user who may change the surveillance (the surveillance manage permission) scans for cameras and enters their logins. Users who may only look at the cameras can watch them.

# How Rückgrat finds and connects to cameras

A scan runs only when you press **Scan** in the surveillance app. There is no way to add a camera by typing its address, so a camera has to be found by a scan. Every scan runs three ways of finding cameras at once, for about 8 seconds, and merges what they found by address:

| Way | What it does | Finds |
| --- | --- | --- |
| ONVIF WS-Discovery | sends a Probe to the multicast address `239.255.255.250`, UDP port 3702, and reads the answers | cameras with ONVIF discovery on, with their ONVIF service address, name, maker and model |
| mDNS (Bonjour) | looks for the services `_rtsp._tcp`, `_onvif._tcp` and `_axis-video._tcp` | Axis cameras, NAS recorders, OpenIPC and DIY cameras; many consumer ONVIF cameras announce nothing here |
| Port probe | tries every address of the node's local network (at most the /24 around the node's own address) and checks the open ports | RTSP on port 554 or 8554, when it answers RTSP; ONVIF on port 80, 8080, 8000, 8899 or 2020, when it answers ONVIF |

An open port alone is not enough: a router or a printer with a web page is not taken for a camera.

Then, for each camera:

1. A new camera shows **needs login**. Open it, open **Name and login** (the pencil), and enter the camera's own local user name and password under **Camera user** and **Camera password**. These are the camera's credentials, not your Rückgrat login. For some brands it is a separate account made for this (see Tapo below).
2. Rückgrat looks up the camera's streams: with ONVIF it reads the camera's media profiles (the largest is the main stream, the smallest the sub stream), otherwise it tries the known RTSP paths of the makers one after the other (Hikvision, Dahua, Amcrest, Reolink, TP-Link, Axis, Foscam, Uniview) and some generic ones.
3. When a stream is found, the camera plays. If the login is set but no stream answers, it shows **no stream found**.

**When a camera gets another address:** a scan also notes each camera's hardware address (MAC address) on the local network. A camera found again at a new address is recognised by its ONVIF id, or otherwise by its MAC address, and moved there with its streams. It keeps its name, login, settings, ignore zones and events, so it does not show up a second time. When a camera's feed is interrupted, or its stream or snapshot fails, the hub scans again on its own, at most once in 5 minutes, so a camera that moved comes back without pressing **Scan**. A camera that is switched off or off the network is not found and stays as it is. To keep addresses from changing at all, you can also give the cameras a fixed address (a DHCP reservation) in your router.

The logins are stored on the hub with the camera. They are never shown again after you enter them and never logged.

# Reolink

Reolink cameras (except battery-powered ones) come with RTSP and ONVIF switched off. Out of the box only Reolink's own port 9000 is open, so a scan does not find them until you switch RTSP and ONVIF on.

1. Open the camera in the Reolink app and go to the settings icon, **More Features**, **Advanced Network Settings**, **Server Settings**. In the Reolink Client on a PC it is **Device Settings**, **Network**, **Advanced**, **Server Settings**; in a web browser the gear icon, **Network**, **Advanced**, **Server Settings**, **Set Up**.
2. Turn on **RTSP** (port 554) and **ONVIF** (port 8000). RTSP is needed for the video. ONVIF is needed for zoom and for the camera spotlight and siren. Also turn on **HTTPS** (port 443) or **HTTP**: Rückgrat uses Reolink's HTTP API on those ports for the camera spotlight and siren, and you need them to open the camera's web page.
3. Press **Scan** in the surveillance app and enter the camera's user name and password (the ones you use in the Reolink app).

Notes:

- Cameras added to a Reolink NVR or Home Hub get their port settings in the NVR's or Hub's settings, not in the camera's.
- The Reolink RTSP paths Rückgrat knows are `/h264Preview_01_main` / `/h264Preview_01_sub` and `/h265Preview_01_main` / `/h265Preview_01_sub`.
- **Power:** Reolink PoE cameras need 48 V active PoE (IEEE 802.3af or 802.3at). A passive PoE injector, for example one from an older Wi-Fi access point (often 24 V), does not power them.
- **Optical zoom:** a Reolink with a motorized zoom lens (e.g. the P437) can be zoomed in Rückgrat. The camera on its own shows **Zoom out** and **Zoom in** in its bar when the camera reports a zoom over ONVIF PTZ. Zoom needs ONVIF, so keep ONVIF on.

# TP-Link Tapo

Tapo cameras use a separate local account for RTSP and ONVIF, the **Camera Account**. Your Tapo (TP-Link cloud) account does not work for this.

1. In the Tapo app, open the camera, then its Device Settings (the icon in the top right corner), **Advanced Settings**, **Camera Account**. Agree to the notice and create a user name and password (6 to 32 characters each).
2. Press **Scan** in the surveillance app. Tapo cameras answer ONVIF on port 2020 and RTSP on port 554, both of which the scan checks.
3. Enter the Camera Account user name and password as **Camera user** and **Camera password**.

Notes:

- The Tapo RTSP paths are `/stream1` (high quality) and `/stream2` (low quality).
- Most wired Tapo cameras support RTSP and ONVIF. Battery-powered Tapo cameras and most battery doorbells do not support RTSP.
- **Two-way audio:** Tapo cameras speak only ONVIF Profile S, which has no audio backchannel. Push-to-talk in Rückgrat uses the RTSP backchannel, so a Tapo camera (e.g. the C100) answers "this camera takes no audio".
- Tapo can run only two of these three at the same time: Tapo Care, SD card recording, and streaming to an NVR, NAS or ONVIF software.

# Other brands

Any camera that offers ONVIF or RTSP on the ports above can be found. What to set up per brand:

| Brand | What to do | Ports and paths Rückgrat uses |
| --- | --- | --- |
| Hikvision | Enable ONVIF in the camera's web page (Network, Advanced, Integration Protocol) and add an ONVIF user there; use that user in Rückgrat | RTSP 554, `/Streaming/Channels/101` (main), `/Streaming/Channels/102` (sub) |
| Dahua / Amcrest | RTSP and ONVIF are usually on; use a camera user with streaming rights | RTSP 554, `/cam/realmonitor?channel=1&subtype=0` (main), `subtype=1` (sub) |
| Axis | RTSP is on by default; Axis cameras announce themselves over mDNS (`_axis-video._tcp`) | RTSP 554, `/axis-media/media.amp` |
| Foscam | Turn on RTSP and ONVIF in the camera's settings if they are off | `/videoMain`, `/videoSub` |
| Uniview | Turn on RTSP and ONVIF in the camera's settings if they are off | `/unicast/c1/s0/live`, `/unicast/c1/s1/live` |
| Generic ONVIF / RTSP | Turn on ONVIF and RTSP, and create a user allowed to stream. Note the ONVIF and RTSP ports | ONVIF 80, 8080, 8000, 8899 or 2020; RTSP 554 or 8554; generic paths `/live`, `/stream`, `/h264`, `/1`, `/` |
| Ubiquiti UniFi Protect | Not supported at the moment: Protect cameras stream through the Protect controller, and their RTSP stream is on port 7447 (RTSPS on 7441) at a path with the camera's own id. The scan checks neither of those ports, and the known paths do not include it | none |

Menu names differ between firmware versions; look for "ONVIF", "RTSP" or "port" in the camera's network settings.

The streams have to be H.264 or H.265. A camera that sends MJPEG on one of its streams can still play through its other streams.

# Troubleshooting

**The camera is not found by Scan**

- Check that the node with the camera relay is running and has **Security Cameras** turned on, so it runs on the host network (`compose.cameras.yml`). Without the host network the multicast discoveries get no answers.
- Check that the camera is powered and on the network: does it show up in the router's list of clients? Is it in the same network as the node? A PoE camera that does not power on may be on a passive PoE injector (see Reolink).
- Turn on RTSP and ONVIF on the camera (Reolink has them off by default). A camera that only answers on its maker's own port is not found.
- If the node's network is larger than a /24, the port probe only checks the /24 around the node's own address. ONVIF WS-Discovery and mDNS still work across the whole network.

**The camera shows "needs login"**

Enter the camera's local user name and password under **Name and login**. For Tapo this is the Camera Account, not the Tapo account.

**The camera shows "no stream found"**

- The login is wrong, or the user is not allowed to stream (Hikvision ONVIF users, for example, have their own rights).
- ONVIF or RTSP is switched off, or the camera uses other ports or paths than the ones above.
- After changing the camera's settings, open the camera's **Name and login** and press Save: saving looks up the streams again, also when the login stays the same.

**No Zoom buttons**

The buttons show only when the camera has ONVIF and reports a zoom over ONVIF PTZ. A camera found only over RTSP, or one without a motorized zoom, has none.

**"this camera takes no audio" when talking**

Push-to-talk needs an RTSP audio backchannel (ONVIF Profile T). Cameras without one, such as Tapo cameras, cannot play your voice.
