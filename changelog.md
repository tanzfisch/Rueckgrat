Changelog
=========

0.62.4
------

- Hub Management Cluster page: each node card lists the containers of its stack with their state and a Stop or Start button per container. The request is stored on the hub and handed to the node's agent in its heartbeat responses (within about 10 s), and the agent runs `docker compose stop|start <service>` for that service of its own stack only. The command is sent again until the container reports the requested state, and dropped after 2 minutes. Needs the updated agent on the nodes
- Hub Management Dashboard and Cluster page: a deployed, online node with a stopped container of its stack (e.g. the LLM stopped by hand to free memory) is now shown as Degraded (amber dot and "Degraded" on the Stack line, amber dot next to the node name), and the Dashboard's Hub status shows Degraded
- rueckgrat-agent: the heartbeat now reports stopped containers too (`docker compose ps -a`), so a stopped container no longer just disappears from the node's container list

0.62.3
------

- small screen layout

0.62.2
------

- fixed translation bug in apk ui

0.62.1
------

- Hub Management Cluster settings export: `export_settings()` now includes the auto-saved Cluster Setup draft (when one exists before Apply & Deploy), so unapplied service and node selections — including Agent Sandboxes and its per-node checkboxes — are written to `cluster.enabled_roles` and each node's `roles` instead of only exporting the last deployed state
- WebSocket `/ws`: malformed JSON, non-object JSON frames, and invalid `chat` payloads (e.g. missing required fields) now return `{"error": "..."}` and keep the socket open instead of crashing `receiver()` with close code `1011`
- Notes tool (`NotesTool` / `UserNotes`): creating a note or list with a title that already exists for the contact and kind (case-insensitive) now reuses and updates the existing entry — adding only new list items without duplicating existing ones — preventing duplicate notes/lists and failed follow-up item updates when rapid messages merge into an active turn
- Multilingual tool detection & memory: expanded `generate_image`, `notes`, `task`, and `write_file` criteria (plus multilingual Laya questions for drawing/painting and clearer `remember` prompt guidance) so German `"zeichne mir..."` triggers image generation without requiring `"Bild"`, `"merk dir..."` personal facts/habits route to `remember` instead of creating a note or a spurious alarm, and Spanish/German/French `"crea una nota..."` note requests no longer attach an unrequested downloadable text file
- #264 Agent jobs: strengthened `WORKER_CLARIFY_PART` so workers do at most one quick read-only workspace check and ask the user via `poll` or `ask_user` before creating files or guessing when the goal is open-ended/underspecified or expected workspace files are missing
- Hub API: `GET /conversations/{conversation_id}/messages` now accepts an optional `max_messages` query parameter (default `100`) and no longer requires a JSON request body, while remaining backwards compatible with existing clients that send a JSON body
- Hub Management responsive layout: fixed narrow-viewport and mobile (`768px` / `430px`) layout issues across English and German — wrapped `.site-nav` so mobile nav links no longer clip off-screen, prevented `CHAT-APP / HTTPS` mid-domain URL breaks on Dashboard, raised the Cluster Setup tree stacking breakpoint to `900px` with `min-width: 0; max-width: 100%` selects so VRAM/HDD hints no longer overlap or overflow, widened the Users create-card grid minimum so the `No password` / `Kein Passwort` description no longer squeezes into a 1-word column at `768px`, and wrapped wide Dashboard, Analytics, Protocols, and Debug tables in `overflow-x: auto` containers
- Hub Management Dashboard and Cluster node cards: the Stack status dot is now amber instead of green while a deployed node is still Initialising (or its stack is Stopped), and only turns green once the node is Ready
- Hub Management UI: enlarged `.status-dot` and `.role-dot` indicators from `8px` to `12px` (keeping the Dashboard Hub Status card dot at `1rem` and flex-centred with `Ok`), with `flex-shrink: 0` and `vertical-align: middle`, and widened the Dashboard online-clients dot column to `1.5rem`
- Hub contact profile pictures: `ProfileImageRefresh` now checks on `GET /contacts` and `GET /contact/{id}` whether image generation is online and queues background profile image generation for contacts still on the fallback avatar (with in-flight deduplication, a 10-minute retry cooldown, and a re-check before generating so existing or newly uploaded pictures are never overwritten)
- Chat header fallback avatar: `Contact` now reads `gender`, `name`, `role`, and `personality` from nested `identity` when top-level keys are absent (as returned by `GET /contact/{id}`), so female contacts on a fallback avatar no longer show the male silhouette in the chat header
- Surveillance & Chat startup checks: extracted Chat's hub certificate trust, `/health` version/API compatibility, and update-check logic into shared `HubStartupChecks` (`client_common/rueckgrat_client/utils/hub_startup_checks.py`) and wired Surveillance to use it — removing Surveillance's 60-second delay before its first `/health` check, re-checking pending certificates every 10 s, and showing the Incompatible hub dialog + urgent update prompt immediately on version mismatch
- Hub Management Analytics: added configurable per-host GPU, CPU, and RAM utilization graphs (inline SVG sparklines placed directly under each host's progress bar in the Per-Host Utilization table) with a `1h` / `6h` / `12h` / `24h` window selector (default `1h`, auto-reloading with no Save button), backed by `GET /api/cluster/analytics/hosts?hours=` (clamped to `1..24`, averaging `inference_usage_hosts` samples per 1/5/10/15-minute bucket with `null` gaps and hover tooltips) and translations across all 11 locales
- Hub Management UI: gave `.lang-select` custom chevron styling (`appearance: none` with `right .75rem center` SVG arrow and matching `.75rem` left padding) so the flag and dropdown arrow sit symmetrically inside the frame
- Cluster Setup VRAM estimates: zeroed false `vram_gb` estimates for CPU-only models in `node/data/registry.json` (all 24 `camera-*` models, `bge-small-en-v1.5`, and `sdxl-base-config`) and in `ClusterPlanner.ROLE_RESOURCE_ESTIMATES` (`cameras` and `embedding`), so Camera detection & alerts and Embeddings report `0` VRAM (HDD only in the UI), and updated no-GPU cluster placement so 0-VRAM services pick the fitting node with the most free RAM
- Agent & Paired Nodes CPU GFLOPS: `HardwareProbe` in the C++ install agent now runs a cached, once-per-process multi-core FP32 multiply-add benchmark (~170 ms on first probe) and reports `cpu_gflops` in its hardware JSON (including LAN discovery round-trips), and Hub Management Paired Nodes and discovered-peer cards display it next to the CPU count (e.g. `20 CPU · 142 GFLOPS`, omitted for older agents that don't report it) across all 11 locales
- Surveillance logo: updated `docs/logo_surveillance.svg` and regenerated `rueckgrat/surveillance/assets/icon.png` (512×512 RGBA PNG)
- Camera settings upside-down flip: added hardware camera rotation control via per-vendor `CameraFlip` classes (`ReolinkCameraFlip` using Reolink `GetIsp`/`SetIsp` `rotation`, sharing HTTP login/session helpers in `ReolinkCamera` with `ReolinkCameraDeterrence`, plus `OnvifCameraFlip` fallback using ONVIF `Rotate` 180°), wired through Node (`GET/POST /cameras/flip`), Hub (`GET /cameras/{id}/flip` and settings update), and the shared auto-saving `CameraDialog` switch across all 11 client locales
- Live camera detection boxes: Node camera detection now tracks the latest boxes per camera (expiring stale boxes automatically), Hub serves them via `GET /cameras/detections`, and the shared `CamerasPage` / `CameraTile` draws them on live tiles every second whenever the existing "Show detection boxes" toggle is enabled (exposed in Surveillance's Live top bar and Chat's `CameraViewerPage` header)
- Tapo camera privacy mode: wired hardware privacy mode (`CameraPrivacy` / `TapoCameraPrivacy` via `pytapo` on port 443, `POST /cameras/privacy` on Node) directly into the existing camera enable/disable switch in Hub (`CameraBroker.update` turns privacy mode off before enabling and on after disabling, best-effort for cameras without privacy support), added an optional masked TP-Link cloud password field (`cameras.cloud_password`, never returned in API responses) for Tapo cameras in the shared `CameraDialog` across all 11 locales, and added `pytapo` to `node/requirements_cameras.txt`

0.62.0
------

- #264 Agent jobs: when an agent job starts, its worker can now read the task and inspect existing project context first, and ask the user to clarify genuine ambiguities before committing to a direction — preferring the existing poll tool whenever there are concrete options and falling back to a short open-ended question (`ask_user`) otherwise. Asking pauses the job in a persisted waiting state until the user submits the poll or replies in the same conversation, then resumes seamlessly with the answer in context
- Hub Management Cluster page: Paired Nodes no longer flashes the red `Failed to fetch` message for a moment when a single background refresh (every 5 s) fails, e.g. during a brief hub restart or network hiccup. There is no client-side fetch timeout; the browser reports `Failed to fetch` when the connection drops, and the page replaced the whole node list with that error on the first failed refresh. Background refreshes now keep the last loaded nodes and only show the error after 3 consecutive failed refreshes (about 15 s); any successful refresh resets the count. The initial load and the Refresh button still show an error right away, and a background refresh is skipped while the previous load is still running, so refreshes no longer overlap
- Hub Management Cluster page: fixed loading the cluster state failing with `setVal is not defined` (shown in red under Paired Nodes), because `setVal` and `val` were only defined inside other functions; both are now shared helpers. This also stopped the discovered-node list from refreshing after pairing, so a node stayed visible with its Approve & Pair button after "Paired ..." and clicking it again failed with `Agent pairing rejected (409): Node is already paired with an active Hub`. In addition, Approve & Pair and its pairing code input are now disabled while the pairing request runs, so a double click sends only one request, and the paired node's card is removed from the discovered, existing and probed lists as soon as pairing succeeds (a failed pairing re-enables the button)

0.61.0
------

- Hub Management first-run admin setup: the Create Admin Account form now asks for the password twice (Confirm password field, shown only while no user exists) and refuses to create the account when the two entries differ, showing "Passwords do not match." and focusing the confirm field. Checked in the browser only; the `/api/cluster/setup-admin` request is unchanged. Translated in all 11 locales
- Distinct app icons for Chat and Surveillance, so their Linux taskbar buttons (e.g. Dash to Panel) no longer look the same: the Chat icon is the Rückgrat R with a white speech bubble and three dark dots at the lower right, the Surveillance icon is the R with a white video camera (lens pointing left) and a red recording dot, both with a clear gap between the R and the badge. The vector sources are `docs/logo_chat.svg` and `docs/logo_surveillance.svg`; the plain Rückgrat logo stays unchanged everywhere else (Hub Management, Chat side menu, Android notification icons)
- Cluster deploys: fixed Caddy (and the hub/node `./config` mounts) staying attached to the previous, later deleted `stack/` directory after the agent replaced it, which left Caddy serving the bootstrap TLS certificate while the hub handed paired worker nodes the new certificate's fingerprint ("Configured Hub TLS certificate fingerprint mismatch", nodes orphaned). After `docker compose up -d`, the agent now recreates every service that bind-mounts files from the stack directory (`caddy`, `hub`, `node`) with `--force-recreate --no-deps`; services that only mount external paths or named volumes (e.g. `llama-server`) are not restarted, and a failed rollback also recreates them. The Hub bootstrap now also passes the source chosen under Advanced → Source on to the Hub (`RUECKGRAT_DEFAULT_SOURCE_URL`, or `RUECKGRAT_LOCAL_SOURCE_DIR` for a local checkout), so the cluster install builds from the same branch instead of falling back to `master`
- #289 Built-in notes, lists, and bookmarks tool + Chat Notes page: added `UserNotes` (`hub/app/utils/user_notes.py`), `NotesTool` (`hub/app/tools/notes_tool.py`, tool name `notes`), `notes` and `note_items` tables (bumping hub DB schema version from 13 to 14), and `/notes` REST routes. Contacts can create, read, search, update, append, and delete notes, manage checklists (add/remove/check/uncheck items, defaulting to the most recently changed list), and bookmark messages from the conversation. Added a full Notes page in the Chat app's tools menu (`chat/app/ui/notes_page.py`) with kind/contact filters, search, auto-saving edits (no Save button), instant checklist toggling, and translations across all 11 locales
- #325 Network printing AI tool: added `HubPrinter` (`hub/app/utils/printer.py`) and `PrintTool` (`hub/app/tools/print_tool.py`, tool name `print`, also enabled in `JOB_TOOLS`) to print to the hub machine's default CUPS printer. Supports printing existing PDFs, images, and text files from the contact's sandbox files (`SandboxVolume.resolve`), rendering Markdown or Markdown files to PDF via `document_render.Document`, checking printer status, and configuring `copies`, `sides`, `title`, and optional `printer` override. Installed `cups-client` in `hub/Dockerfile` and mounted `/run/cups:/run/cups` into the hub container in both `stack_renderer.py` and the agent's `stack_manager.cpp`

0.60.0
------

- #245 Run agent sandboxes on other cluster hosts: added a multi-node `sandbox` role in `ClusterPlanner`, `StackRenderer`, `ClusterManager`, and Hub Management → Cluster Setup (with auto-save, multi-node toggle chips, resource-headroom-aware Auto-suggest, and translations in all 11 locales). Extracted the shared Docker sandbox engine into `rueckgrat/client_common/rueckgrat_client/common/sandbox_docker.py` and exposed `/sandbox/*` endpoints on `rueckgrat_node` behind `NodeAuth` and Cluster CA HTTPS (with `docker.sock`, `HOST_DOCKER_GID`, and the `rueckgrat-sandbox:latest` image rendered onto sandbox nodes, and `docker.sock` omitted from `rueckgrat_hub` when cluster sandboxes run on nodes). New contacts are automatically placed on the sandbox node with the most remaining RAM/disk headroom after reserving resources for all configured services (running or idle) plus already-assigned sandboxes, and stay pinned in `contacts.sandbox_node_id` across restarts (reassigned cleanly if a node leaves the sandbox pool). `SandboxContainer`, `SandboxVolume`, WebDAV, `SandboxStorage` retention, `ConversationVolumeMaintenanceTask`, and `GitPushTool` route transparently to each contact's sandbox node while keeping local Docker fallback for standalone setups; `SandboxSmb` continues to serve local hub sandbox volumes and notes WebDAV for remote sandbox nodes.
- #327 Secure hub-to-node and agent-to-hub communication: the hub now maintains an internal ECDSA P-256 Cluster CA (`cluster_settings`, exported to `/hub/config/cluster-ca.crt`) and signs a per-node TLS server certificate (`config/node-tls.crt`, `config/node-tls.key.pem`) with the node's LAN IP, hostname, and local service names as SANs, automatically re-signing when a node's IP or hostname changes. `rueckgrat_node` serves HTTPS and WSS on `NODE_PORT` (8001) while keeping `NODE_AUTH_TOKEN` Bearer authentication, and the hub's `Infrastructure` and `WebSocketClientNode` verify every node certificate strictly against the internal Cluster CA (legacy manual `http://` entries without `tls: true` remain supported). Agent-to-hub heartbeats, desired-stack delivery, and local-source tarball downloads now use pinned HTTPS via Caddy (port 443) with the Caddy certificate fingerprint instead of plain HTTP on port 14223, without changing the existing Caddy certificate that Chat and Surveillance clients trust; existing paired agents keep working over HTTP during transition and switch automatically to pinned HTTPS once the agent verifies the hub's TLS endpoint
- #315 Cluster Setup: the camera person and animal detection model can be chosen. Hub Management → Cluster → Cluster Setup has a Model dropdown with an ⓘ hint on the Cameras row, auto-saved like the LLM, TTS and image model choices and applied on the next deploy. It offers all 21 compatible ONNX detectors from onnx-community, each pinned to its commit and checked by its sha256: D-FINE N, Nano, S (the default, unchanged), M, L and X trained on COCO, D-FINE S, M, L and X pretrained on Objects365 and fine-tuned on COCO, RT-DETR R18, R34, R50 and R101, RT-DETR R18, R50 and R101 pretrained on Objects365, and RT-DETRv2 R18, R34, R50 and R101 (15 MB to 311 MB). All take the same 640 x 640 input and give the same 300 queries with COCO class logits and boxes. The hub passes the choice to the camera node as CAMERA_DETECTION_MODEL, and the node checks the model file against the sha256 in its registry entry instead of a hard-coded one. The face models (YuNet, SFace) moved to their own fixed registry entry camera-faces, still in cameras/detection, so they stay installed whichever detector is chosen; sound, fire and smoke detection keep their fixed models

0.59.0
------

- Hub Management Dashboard: the "Clients Online" card is now a compact table with one row per connected app: status dot, client, user, IP, connected since and last seen, in the order the apps connected. On narrow screens the two time columns are hidden. Each app (Chat, Surveillance) now sends the hub one identifying string on its websocket connection, for example `Chat 0.58.0 | Linux (Debian 13) | devbox` (app, release, operating system and hostname), and the hub stores and shows that string as it is without interpreting it. Every connection is its own row, so Chat and Surveillance on the same computer show as two rows. Apps from older releases that do not send the string are shown as "Unknown client". The node agents do not use this connection (they report with heartbeats) and are not listed here; they stay on the node cards

0.58.0
------

- #329 Surveillance export/import of known people: the surveillance settings export is now one `.tar.gz` (`surveillance_settings_<date>.tar.gz`) holding `settings.json` (the previous settings export, now version 2), `people.json` (the known people with their groups and SFace face features) and `crops/<n>.jpg` (a face picture per sample). When a face is named or assigned, its crop (the face box with a margin, from the event snapshot) is kept with the person's sample in the hub DB (`camera_face_embeddings.crop`), outside the camera media, so the event retention never removes it; people named before get their crop on export while their event snapshot still exists. Importing the same `.tar.gz` restores the settings and merges the known people: a person with the same name gets the samples it does not have yet, a new person is added with its group, nobody is deleted or renamed, and samples already there (same features or same crop) are not added twice. If the export was made with another face model, the features are made anew from the crops on the hub (YuNet + SFace with onnxruntime, the models downloaded once into `/hub/models/faces`). Older JSON-only settings exports still import. The export warning now says the file contains the camera passwords and biometric data (faces), translated in all 11 languages; the button is `Export` instead of `Export JSON`. The Cameras page of Chat and Surveillance shares this dialog; Hub Management has no surveillance export
- #300 Hub Management Storage: unified age and size retention across all hub data kinds — camera media (14 days / 20 GB total, migrating the existing `camera_event_days` / `HUB_CAMERA_EVENT_DAYS` setting without keeping a duplicate), chats & files (365 days / 10 GB per user), transcripts (365 days / 2 GB total), LLM usage analytics (90 days / 200 MB total), finished companion calendar entries (90 days / 50 MB total; pending entries are never removed), contact memories (3650 days / 500 MB total), sandbox files (30 days idle / 5 GB per contact), and cached map tiles (30 days unused / 500 MB total). Setting either limit to 0 disables it; whichever limit hits first deletes oldest items first and removes DB rows and files together. Settings live in a new `Storage & retention` section under Cluster → Advanced with ⓘ info icons and auto-save, stored in the hub DB so changes take effect immediately without a redeploy. A single `RetentionMaintenanceTask` in the maintenance sweeper (plus live `CameraBroker.prune()`) enforces the limits. The Dashboard adds a cached `Storage` card showing size, item count, oldest entry and active limits per kind plus per-node free/total disk with a configurable low-disk warning threshold (default <10% or <20 GB; warning only, never deletes extra data). Translated in all 11 languages
- Hub Management: short explanations of single settings are now behind a small muted info icon (ⓘ) right next to the label or name they explain, instead of muted text under or beside it, which removes clutter. Clicking the icon opens the explanation (same translated text, all 11 languages) in a small bubble next to it; clicking the icon again, clicking elsewhere or pressing Escape closes it, and only one bubble is open at a time. The bubble stays inside the window on narrow screens, and clicking the icon does not change the setting. On Cluster → Advanced this covers the local source node and directory, the `Allow Hub Management from the internet` checkbox, nightly batch size, daytime interval and daytime small batch, min task repeat interval, file share kind, job worker max calls and max minutes, job worker JSON mode, sandbox runtime, idle minutes and backup max MB, camera detection and go2rtc API port; the hint paragraphs under the rows are removed, so the rows are compact again. Also converted: in Cluster Setup the descriptions of the features and services in the setup tree and of the NOMAD and Cloudflare Tunnel checkboxes; on Users the note under `Create user` (now next to the `Create user` heading) and the invite email note (now next to `Email (optional)`); on Debug the Offline Simulation explanation; on Logs the log level explanation. Left as they are: section intros (Cluster Setup, Backup & Restore, Analytics, Protocols), status and result messages, empty-state texts, the permission descriptions on Users, the `No password` warning and the note that a new invite token is shown only once
- Hub Management Users: an admin can create a user without a password, for example a guest account, regardless of the signup mode. The `Create user` form has a `No password` checkbox that switches the password field off and explains that anyone who knows the username can log in, from the local network or the internet, and that such a user cannot be an admin. The account is stored with an explicit flag and no password hash, never as an empty password. Such a user logs in with the username only and an empty password field in the Chat app, the Surveillance app and Hub Management; any other password is refused for it, and an empty password never logs in a user who has a password. Stay-logged-in sessions work as for other users, and login rate limiting still applies. Users without a password are marked `No password` in the users list, and their Admin checkbox is locked. With `Reset password` the admin can give such a user a password, or tick `No password` there to take the password of another user who is not an admin away; both log that user out of their stay-logged-in sessions. A user without a password can also set a password for themselves in the app's Account settings, leaving the current password empty
- Hub Management Users: `Create user` and `Create invite` are now one `Create user or invite` section. The permissions are listed once, one per line with a short description (NSFW content, Cameras, Surveillance tool, Manage surveillance, Admin), and apply to both ways to finish below: `Create user` (username and password, or `No password`) or `Create invite` (email, expiry, max uses). Admin only applies to a user created there, since an invite cannot make an admin. The endpoints and their behaviour are unchanged
- Hub Management Users: the explanatory notes under the users list and under the invites list are removed
- Hub Management Cluster page: the `Agent self-update` section in Advanced (`Agents install the latest Rückgrat release from GitHub …` with its `Update all agents` button) is removed, because the Updates card on the Dashboard already updates the agents. The per-node `Update agent` buttons on the Cluster node cards stay and now report their result in a message box; the backend endpoint `/api/cluster/agents/update` is unchanged
- Hub Management Cluster → Advanced → Jobs: the `Job worker JSON mode` setting has a short muted explanation under it: it only affects agent jobs (the longer sandbox jobs with a plan and tool calls), not normal chat; `true` (recommended) makes the node force every model reply into a fixed JSON format, so replies are always readable and a job only stops if the LLM fails repeatedly; `false` lets the model write freely and the worker reads tool calls from JSON, code blocks or `<tool_call>` tags, which some models reason better with, but a reply can occasionally be unreadable. The `true` option is labelled `true (recommended)`. Translated in all 11 languages
- Hub Management Cluster → Advanced: short muted explanations under the settings whose meaning is not obvious, in the same style as the Job worker JSON mode hint and placed under the whole row so the inputs stay aligned: local source node and directory (Apply & Deploy packs that checkout on the chosen node and sends it to all nodes instead of the Source URL), nightly batch size, daytime small batch with the daytime interval, min task repeat interval, file share kind, job worker max calls and max minutes, sandbox runtime, sandbox idle minutes, sandbox backup max MB, camera detection and go2rtc API port. The `Sandbox backup max MB` label said `(0=off)`, but 0 means no limit; it now says `(0 = no limit)`. The backup limit applies to the total size of a contact's sandbox files: above it, no new backup is made and the previous one stays. Translated in all 11 languages

0.57.0
------

- Hub Management Dashboard: a new "Clients Online" section below the paired nodes shows the Chat and Surveillance apps connected to the hub right now, in the same card style as the nodes: app and version, user, platform (Linux, Windows, Android), IP address, connected since and last seen, sorted by app and then user. The apps tell the hub what they are (app, release and platform) in headers of the websocket connection; apps from older releases that do not send them are shown as "Unknown client". The list is kept in memory only and is part of the admin-only `/api/dashboard` data
- Surveillance app: after saving a camera's settings and clicking Back, the view of all cameras stays. The earlier fix still let the finished save open the edited camera again when the app no longer agreed that all cameras were shown. Back now records that the user left the camera, and the reload after a save keeps the camera on its own only while it is still the view shown and Back was not clicked. Opening a camera again after Back shows it as usual
- Hub Management header: the language dropdown has more space on the right, so its arrow no longer sits cramped against the edge
- Hub Management Cluster setup: the file-tree lines of the service tree are drawn correctly again. The horizontal tick of each service started at its checkbox instead of at the vertical line and sat one line too low, next to the service description, because the tick was placed into the grid of the service row, which made the checkbox column its reference point. Each tick now runs from the vertical line to the checkbox, centred on the checkbox, service name and node dropdown, and the vertical line of each group still ends at its last service

0.56.0
------

- Hub Management layout and translation review: on the Cluster page, the estimated VRAM of a llama.cpp model whose `extra_args` keep expert layers (`--n-cpu-moe`, `--cpu-moe`) or named tensors (`-ot …=CPU`) in system RAM is scaled by the share of weight bytes that stays on the GPU, read from the GGUF headers of the installed model files. The primary LLM Qwen3.8-Flash-Next IQ3_S on devbox was estimated at `101.8 / 24.0 GB` VRAM and marked `Over capacity (VRAM)`, although it uses about 22 GB; it is now estimated at `22.3 / 24.0 GB` and shown as `Fits`. Models that are not installed keep the registry estimate
- Cluster node cards: the `Fits` / `Over capacity` pill and `estimated from registry.json` no longer run together (`Fitsestimated`); they are spaced and wrap as separate items
- Cluster → Advanced: the `Default Source URL or checkout path` field with its branch picker gets the full row, so the URL is readable instead of cut off, and the inputs of the Advanced sections line up at the bottom when labels wrap to two lines
- Analytics: model names are shown as the model name (e.g. `Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S`) instead of the full path `/models/llm/…/*.gguf` (the full path stays as tooltip), and latencies use one unit, seconds with one decimal, instead of mixed `ms` and `s`
- Hub Management translations: the node mode after `Online ·` (`hub`, `worker`), the Debug maintenance job names (`summaries`, `files`) and their detail labels, and the Protocols kind (`companion`, `job`, `task`) are translated in all 11 languages; in German the Analytics columns `Prompt` and `Completion` are `Prompt-Tokens` and `Antwort`

- Image generation node: frees GPU memory after every request, wraps Compel prompt encoding and pipeline inference in `torch.inference_mode()`, skips SDXL fp32 VAE upcasting on ROCm/HIP (`bfloat16`), retries once after unloading on GPU OOM, and returns a structured error in `ImageResponse` instead of HTTP 500. On the Hub, `generate_image` and `take_photo` only attach images after generation succeeds (no lazy-regeneration 404 placeholders) and notify the user when generation fails

- Chat streaming & tool setup: `ToolRegistry.split_reply` now holds back multi-line and fenced tool-call prefixes while streaming so JSON fragments like `{\n"tool` no longer leak into stored replies or suppress empty-reply retries; `MetaTask` syncs stored message content with the cleaned final reply and treats whitespace-only replies as blank. Tool setup rounds now cap their LLM timeout at 120 s and fall back to answering without tools when a round times out

- Tool detection & reply language: `price_finder` and `convert` now use combined classifier + Laya detection (`detection = "both"`) with raised thresholds (`0.75/0.85` and `0.6/0.7`), and `text_to_speech` raises its recommended threshold to `0.65`, preventing false triggers on greetings, drawings and general-knowledge questions. `ChatTask` now detects the language of the user message with the new shared `LanguageDetector` (falling back to the client UI language when the language cannot be told) and instructs the final answer to reply in that language. `LanguageDetector` lives in the shared client code used by the Hub and the nodes: a distinctive non-Latin script (e.g. Hindi, Bengali, Chinese, Russian) decides the language at once, otherwise `langid` decides among the languages the caller allows, and a short or unclear message gives no language. The multilingual TTS voice on the node uses the same `LanguageDetector`, limited to the languages it can speak, and still falls back to English when unsure. Laya's routing between its English and multilingual model is unchanged. `share_file` instructs the model not to invent file paths or claim missing files failed to attach, and the Hub ignores empty/whitespace-only chat messages

- Interactive uninstaller that keeps the models: `install.sh` now installs the uninstaller at `/usr/local/bin/rueckgrat-agent-uninstall` (from the checkout, or downloaded from the same Git ref as the installer), so it can be run on any machine without a checkout. `uninstall.sh` removes everything Rückgrat installed on the machine: the systemd service, the agent binary, the installed uninstaller, `/var/lib/rueckgrat-agent`, every Rückgrat Compose project it finds (by the compose files and working directory labels under the agent data directory, and by `rueckgrat_*` container names, so leftovers such as a `node-stack` project are removed too), contact sandbox containers, all Rückgrat Docker data volumes (Hub DB, files, images, voices, SMB, Caddy, node volumes, contact files and backups) and the locally built Rückgrat images. Downloaded models (`/var/lib/Rueckgrat/models`, or `HOST_MODELS_DIR` from a `.env` under the agent data directory) are kept unless `--purge-models` or `--purge-all` is given. On a terminal, also when piped from `curl ... | sudo bash`, it shows what will be deleted and kept and asks once: `[Y]es, delete everything except models / [k]eep data volumes / [n]o, cancel`. `--keep-data` keeps the Docker data volumes and locally built images, `-y`/`--yes` skips the question, `--dry-run` only shows what would be removed, and `--purge-volumes` is still accepted. Docker and gVisor themselves stay installed.

- The interface language pickers show each language's flag before its name (e.g. `🇩🇪 Deutsch`): in Chat and the Surveillance app under Settings → Preferences, and in the header language dropdown of Hub Management. The flags are 🇬🇧 English, 🇩🇪 German, 🇻🇳 Vietnamese, 🇵🇱 Polish, 🇨🇳 Chinese, 🇮🇳 Hindi, 🇪🇸 Spanish, 🇫🇷 French, 🇧🇩 Bengali, 🇵🇹 Portuguese and 🇷🇺 Russian. Chat and Surveillance draw them with the bundled Noto Color Emoji flag font, because Windows' emoji font has no flags. Hub Management serves a flag-only subset of Noto Color Emoji (SIL OFL-1.1, about 50 KB, renamed `Rueckgrat Flags`) from `/hub-fonts/`, so the flags also show in browsers on Windows, which would otherwise draw them as letter pairs

- Hub Management header: the language dropdown in the top right is now the same height as the `Sign out` button next to it and lines up with it (it was shorter, with smaller padding and font size)

- Surveillance app: after saving a camera's settings (e.g. its name and password) and clicking Back, the live view of all cameras no longer jumps back to the camera that was just edited. Saving reloads the cameras in the background, and when that reload finished it opened the saved camera again, even if Back had already been clicked. The reload after a save now keeps whatever is shown at that moment: the edited camera stays shown with its new settings, and if Back was clicked, the view of all cameras stays

0.55.0
------

- Agent updates are offered only once the binaries are downloadable: right after a release is published, GitHub's release asset storage can still answer the agent binary download with HTTP 403 although the release page already lists the files. Before the Dashboard offers an agent update, and before it hands a queued update to a node on its heartbeat, the Hub now checks that the agent binary of each needed architecture can be downloaded. It sends the same kind of request the agent uses, a GET that follows GitHub's redirect to the asset storage, and asks only for the first byte (`Range: bytes=0-0`). A binary that is not downloadable yet is checked again after 45 seconds, a downloadable one is trusted for 10 minutes. While the binaries are not ready, the NODE AGENTS row says e.g. `v0.55.0 published · binaries not downloadable yet, checking again shortly` with an amber dot and without the `Update all agents` button, and a queued update waits without being handed out
- Agent update retries are no longer shown as failures: while a queued update is retried after a transient download failure (HTTP 403, 408, 429, 5xx, 618 or a connection error), the NODE AGENTS row stays `Update in progress` with an amber dot, e.g. `Updating to v0.55.0: 1 / 4 nodes done · retrying download on 3 nodes`, and the node card's Agent line shows `retrying download` in amber with `View log`. The Hub gives up on a queued update when transient failures keep coming for 15 minutes after the first one, or at once for a failure that retrying cannot fix (e.g. HTTP 404 or a checksum mismatch). Only then the card shows `Update failed` in red, as one short line such as `Download failed (HTTP 404) on 3 nodes · View log` instead of the full error repeated for every node; the details stay in Logs under `Agent update`
- Dashboard `Chat App / HTTPS` card: the certificate fingerprint is no longer shown on this card (it stays in Cluster → Advanced). The Hub and LAN addresses are two small aligned rows labelled `Hub` and `LAN`, without truncation
- Dashboard `Live LLM Telemetry`: the queue depth, its peak and the LLM calls of the last 24 hours are a compact row of stats above the table. The model table has fixed column widths and right-aligned numbers, and the note `Average over the last 24 hours` is now a tooltip of the `Tokens/s (avg)` column. The hourly chart spans the full card width with readable axis labels (it was a narrow strip in the middle because the drawing was scaled to its height)
- Hub Management shows Hindi and Bengali on systems without those fonts: the header language dropdown showed `हिन्दी` and `বাংলা` as blank entries on Debian. The Hub now serves the bundled Noto Sans Devanagari and Noto Sans Bengali fonts (SIL OFL-1.1, copies of the client fonts, because the Hub image only contains the Hub sources) from `/hub-fonts/`, and the pages use them as fallback fonts, so the whole Hindi and Bengali UI renders
- Hub Management translation sweep: many texts were still English in other languages, e.g. on the French Cluster page the service tree (`Chat & Assistant`, `Primary LLM`, `Embeddings`, `Decision routing`, `Instruct model`, their descriptions, `Model`, `Advanced`), model option sizes (`GB VRAM`, `GB HDD`), most Advanced settings labels, and status, error and confirmation messages on the Cluster, Users, Logs, Protocols, Debug, Analytics and Dashboard pages. All of them now go through WebI18n in all 11 languages. The service and feature names and descriptions are translated by their id, deploy progress messages from the agent and known error messages from the Hub API are translated in the page, and unknown ones are shown as sent. Technical names such as model file names, llama.cpp, container names and URLs stay untranslated

0.54.0
------

- #337 Branch picker for the source: on the Hub Management Cluster page, `Default Source URL or checkout path` and each node's source override now have a `Branch…` dropdown next to the text field. It lists the branches of tanzfisch/Rueckgrat, which the Hub reads from the public GitHub API (all pages, cached for 5 minutes) through the new admin-only `/api/cluster/source-branches`. Picking a branch fills in its source tarball URL `https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/<branch>.tar.gz`, with each part of the branch name percent-encoded (e.g. `feature/#335_git_collaboration` becomes `feature/%23335_git_collaboration`), and saves it automatically like the text field does. When the current value is a branch tarball URL, that branch is preselected. The text field stays for custom URLs and local checkout paths; when GitHub cannot be reached or the Hub simulates being offline, the dropdown is disabled with a short hint and the text field keeps working
- Hub Management node cards (Dashboard and Cluster): each node card now has two labelled status lines with their own status dot. `Agent` shows the agent version and its self-update state (`update to vX queued`, `Update failed: reason (at time) · View log`, or `no update queued`), and `Stack` shows the deploy phase (`Pending`, `Downloading`, `Building`, `Deployed · Ready`, `Deploy failed · reason · View log`, ...) with its progress bar and elapsed time. This replaces the `Pending` / `Ready` chips in the card corner and the standalone red error line, so a failed agent self-update (e.g. `HTTP 403`) is no longer mistaken for a failed node deploy while the stack builds; other node errors still show on their own `Last error` line. The long container list became `4 / 4 containers`, with the container names and states in a tooltip
- Deploy logs moved to the Logs page: the Hub records each node's deploy runs (one entry per run, with its start time, the deploy log and the error) and agent self-update failures, and the Logs page offers them as the services `Deploy` and `Agent update`. The inline `Deploy log` toggle and `Copy` button are gone from the node cards; `View log` on a failed Agent or Stack line opens Logs filtered to that node and source. The last 20 deploy runs and self-update failures are kept per node and removed with the node
- Dashboard Updates card: the outdated-agent list was taken from the last update check, so nodes that had just updated to the latest release could still be listed as "older than the latest GitHub release" and the card said "Updates available". The Hub now compares the latest release with the agent versions the nodes report now whenever the Dashboard refreshes, and a node reporting the latest version is never shown as older. `Update all agents` no longer queues an update for nodes that already run the target version or a newer one. The buttons show their state from Hub data, so it survives a reload: they are disabled while the request runs (`Queuing…`), `Redeploy` shows `Deploying… 1 / 4` and is disabled while a deploy is queued or running, and `Update all agents` shows `Updating agents… 2 / 4` while updates are queued and is hidden when no agent needs an update. The green "queued" messages that stayed on the card are gone, the rows show progress and results instead, and failures link to their log in Logs. The header now reads `Up to date`, `Updates available`, `Update in progress` or `Update failed` to match the state, the Stack row says `Deployed source matches GitHub` instead of `Up to date with the configured source archive.`, and the `Checked ...` label now reads `Last checked ...` (all new and changed texts in all 11 Hub Management languages)

0.53.0
------

- #335/#336 Agent self-update: GitHub's release asset storage intermittently answers a download with HTTP 403 (or 618 jwt:expired) when its redirect points to a signed URL it then rejects, which is why all node agents could fail with "Self-update failed: Failed to download agent update (HTTP 403)" and succeed again later. The agent now retries HTTP 403 and 618 like server errors, starting again from the GitHub release URL so it gets a fresh redirect. The Hub used to hand a queued agent update to a node only once, so after one failed attempt nothing retried: a queued update now stays queued and is handed to the node again on later heartbeats until the node runs the target version, and is dropped only when an attempt fails for a reason retrying cannot fix (e.g. HTTP 404 or a checksum mismatch). Queueing an agent update clears the node's previous self-update error, and the old error the node still reports on the heartbeat that picks up the new update stays hidden until the node reports the outcome of the new attempt. Node errors on the Dashboard and Cluster page show when they were first reported, e.g. "(at 25/12/2026, 7:25:00 am)", so an old failure is easy to tell from a new one

0.52.0
------

- #233 Multilingual, phase 3 (Hub Management web UI & installers): added `WebI18n` (`app/cluster/web_i18n.py`) and 11 LTR JSON locale catalogs (English, German, Vietnamese, Polish, Mandarin Chinese, Hindi, Spanish, French, Bengali, Portuguese, and Russian; 230 keys each with 100% key and placeholder parity) for all 7 Hub Management pages (Dashboard, Cluster, Users, Analytics, Logs, Protocols, Debug) and the shared `HubShell` login/setup chrome. Language resolves from the `rg_lang` cookie, then the HTTP `Accept-Language` header, falling back to English, with an auto-saving native-name language switcher in the shared header (no Save button). Updated standalone `rueckgrat/agent/install.sh` and `rueckgrat/agent/uninstall.sh` with self-contained 11-language messages, OS locale auto-detection, `--lang` flag, and `RUECKGRAT_LANG` override; added 11-language bootstrap messages to `rueckgrat/chat/run.sh` and `rueckgrat/surveillance/run.sh`; and enabled Inno Setup built-in `[Languages]` in `rueckgrat-chat.iss` (shared with `rueckgrat-surveillance.iss`)
- #233 Multilingual, phase 2 (shared client i18n and 11 LTR UI locales): added `I18n` and `t()` in `rueckgrat_client.common.i18n` with 252-key JSON translation catalogs for English, German, Vietnamese, Polish, Mandarin Chinese, Hindi, Spanish, French, Bengali, Portuguese, and Russian (shipped via `client_common/pyproject.toml` package data, with English fallback and safe placeholder formatting). Added a `ui_language` setting (default `auto`, following the OS locale) to both Chat (`RueckgratConfig`) and Surveillance (`SurveillanceConfig`) and an auto-saving Interface language dropdown at the top of Settings -> Preferences in both apps that persists and re-renders the UI immediately without a Save button. Wired shared settings, login/hub setup, alarms/cameras, navigation tools, connection banner, and core Chat/Surveillance UI strings to `t()`, with unit tests covering all 11 locale catalogs and auto-save language switching in both clients
- #233 Multilingual, phase 1 (routing and tool detection): the nodes now get the multilingual Laya checkpoint together with the English one. The registry entry `laya` also lists the five files of `multilingual/` at the pinned revision 7b928d8 (rl_agent_config.json, model.safetensors, encoder/config.json, tokenizer/tokenizer.json, tokenizer/tokenizer_config.json), installed into decision/laya/multilingual, and its size grows from 846 MB to 1.52 GB. The node's DecisionModel sends English text to the English checkpoint and text in another language to the multilingual one, using Laya's own offline language detection (script and stopword heuristic, no network). Text whose language Laya cannot identify, such as short requests like "Narysuj mi kota" or "Dessine-moi un chat", also goes to the multilingual checkpoint, which loads on its first such text. The language is decided on the whole message, so every chunk uses the same checkpoint. When the multilingual folder is not on the node yet (before it downloads the updated registry files) or does not load, the English checkpoint decides for every language and the node logs one warning. The Hub's LLM tool classifier prompt now says that the TEXT may be written in any language and is judged against the English tool description and criteria. The English keyword scores of show_map (short "where is X"), bash (write a script and run it) and spawn_job (MessageShape: jobs of several steps) also recognise these requests in German, Vietnamese, Polish, Mandarin, Hindi, Spanish, French, Bengali, Portuguese and Russian. The English patterns are unchanged, and the shape and text scores of the 457 English rows of laya_tune/dataset.jsonl stay the same. The LLM rewrite of image prompts (the enhance button and generate_image) and the generate_image tool description now ask for the image prompt in English, also when the user writes in another language
- Dashboard: removed the redundant `Active Services & Models` section, which repeated the services and models already shown on the Paired Nodes cards and in Live LLM Telemetry
- Removed unused `rueckgrat/chat/web_run.sh` launcher and its reference in `docs/communication.md`

0.51.10
-------

- Client run scripts set up their own .venv: rueckgrat/surveillance/run.sh and rueckgrat/chat/run.sh now change into their own folder, create .venv if it is missing (or has no pip) and install the requirements, so ./run.sh sets up and starts the client in one go without the removed install.sh. Surveillance installs requirements.txt, chat requirements_desktop.txt, as the old install.sh did; both bring the shared client_common (-e ../client_common). A stamp file .venv/.requirements.sha256 remembers the installed requirements and client_common/pyproject.toml, so an up-to-date .venv starts right away and the requirements are only installed again when one of them changed. On Debian/Ubuntu without the python3-venv package (no ensurepip), the scripts create the venv without pip and fetch pip from bootstrap.pypa.io. Both create the logs folder ../../logs before starting and pass on any extra arguments
- Surveillance Alarms dialog: in the Alarm settings tab, the Situation selector (dropdown with the add, rename and delete buttons) now stays pinned above the scroll area instead of scrolling away with the settings. Below it, a divider and a subtly framed group hold the settings of the selected situation (the timing parameters and the Actions per category section), so it is clear that the situation is chosen at the top and what happens in it is edited below. Without alarm situations (an older hub) the selector is hidden
- Dashboard Activity: the section Hub Activity & Maintenance is renamed to Activity. Active users now counts the users who wrote a message, logged in or refreshed their login in the last 24 hours instead of the last 10 minutes. The Cameras card shows how many cameras are online of all configured cameras (e.g. 4 / 4 online): a camera counts as online while it is enabled, its streams are resolved and it has no ongoing feed interruption or camera down, and none count while the camera relay is unavailable
- Dashboard Capabilities: the section now shows only the capability status lights. The extra NOMAD (Offline Knowledge) line with its links below them is removed, and the Library and Offline map pills are renamed to NOMAD Library and NOMAD Map
- Protocols moved to their own top-level Hub Management page: the agent protocols (Recent Protocols, protocol details and Tool Stats), which were a section at the bottom of the Debug page, now have their own Protocols item in the navigation between Logs and Debug, at /protocols. The Debug page keeps Offline Simulation and Maintenance
- Dashboard Live LLM Telemetry: the model table now shows the clean model name (e.g. Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S) instead of the model file path, plus a Machine column naming the node that runs the model. The per-model tokens/sec, calls and averages now cover the last 24 hours instead of the last 5 minutes and come from the logged usage analytics, so they survive a Hub restart and show the recent history right away. Below the table, an hourly bar chart shows the LLM calls of the last 24 hours, with the calls and completion tokens of each hour in the hover tooltip
- Analytics Per-Host Utilization: removed the Samples column, and the GPU, CPU and RAM percentage bars are wider (up to 180 px, scaling down on narrow screens) to use the freed space
- Node revisions hidden in the Hub UI: the Dashboard and Cluster node cards no longer show the deployment revision (rev-N). The status reads Pending instead of Pending rev-N, the deploy progress strip no longer starts with the revision (e.g. Waiting for the node to pick up the update instead of rev-8 · Waiting for the node to pick up rev-9), the Cluster save message reads Saved — deploying, and the Preview Compose header no longer lists the revision. Revisions are still tracked internally and exchanged with the agents as before

0.51.9
------

- Agent self-update restart: rueckgrat-agent now restarts itself with systemctl restart --no-block after replacing the binary. Before, a blocking systemctl restart caused systemd to SIGTERM the agent and its child systemctl mid-command, so every node logged a false Self-update failed: Binary replaced but systemctl restart failed error even though the update succeeded
- Hub UI test suite: updated the stale details[data-deploy-log] selector check in test_cluster.py to match the rendered <details data-deploy-log= element, and guarded gjs syntax checks in test_hub_manager_access.py, test_local_source_deploy.py, test_node_readiness.py and test_usage_analytics.py consistently with the other Hub UI tests so the full suite passes inside the Hub container when gjs is not installed

0.51.8
------

- Cloudflare tunnel token from a pasted install command: when the Tunnel token field in Cluster Setup gets a whole Cloudflare install command instead of the token (e.g. "cloudflared.exe service install eyJ...", "sudo cloudflared service install eyJ..." or "docker run ... --token eyJ...", also quoted or with surrounding whitespace), the Hub now keeps only the token itself, found with a regex for the base64 JSON token starting with eyJ. The token is cleaned when it is saved and again when a node's stack is rendered, so a command already stored earlier is also written to the cloudflared .env as the plain token. Before, such a value made rueckgrat_cloudflared exit with "Provided Tunnel token is not valid" and restart in a loop, and a node running only cloudflared stayed Initialising. Values without an eyJ... token are kept as entered
- Real progress bar for model downloads: rueckgrat-agent now learns each model file's size from a HEAD request and from the response headers of the download itself (curl -D, following Hugging Face redirects to the CDN and reading Content-Range for resumed downloads). While models download, the deploy progress reports progress_bytes, progress_total_bytes, progress_pct and progress_speed_bps (across all model files when every size is known, otherwise for the current file), and the message reads e.g. "Downloading Qwen... (1/8): 9.0 / 24.5 GB (37%) · 18.4 MB/s · ~14m left". The Cluster and Dashboard node cards and the agent's Hub setup page show a determinate bar at that percentage instead of the sliding animation, and keep the sliding animation when no total is known (image builds, older agents). The download status now names the file being downloaded, so consecutive shards of one model can be told apart: the file name replaces the model id when it already contains it, otherwise the model id and file name are both shown, e.g. "Downloading Qwen3.8-...-00002-of-00002.gguf (2/8): ..." or "Downloading public-model weights.bin (3/3): ...". Fixed the overall progress across all model files, which left later files still to download out of the total, so the percentage could reach 100% before the last file and then drop back.

0.51.7
------

- Reconnect existing / orphaned LAN nodes from Hub Manager: the Cluster page's Add / Discovered Nodes section now has a "Search for existing nodes" button (backed by GET /api/cluster/nodes?include_existing=true) that lists already-configured worker nodes still beaconing on the LAN with their cluster name, a direct "Open agent page" link, and a "Reconnect" button calling POST /api/cluster/nodes/pair without requiring a pairing code. rueckgrat-agent now tracks when a paired worker is orphaned (configured Hub rejects heartbeats with 401/403, fails pinned TLS fingerprint verification, or stays unreachable for at least 2 minutes), allows /api/pair without a code while orphaned (still refusing with 409 while healthy), and renders a minimal recovery page on / with a "Reset to unpaired" action instead of redirecting to the dead or rejecting Hub. Also fixed a bug in cluster_page.py where the delegated card button click listener had been placed inside _STYLES instead of _SCRIPT
- Cluster Setup keeps its ticked services and chosen nodes across navigation: changing a Cluster Setup checkbox, a service's node or Auto-suggest now auto-saves the selection on the Hub (PUT /api/cluster/settings with setup_role_assignments, stored as a not-yet-applied draft) without deploying, and the Cluster page shows that selection again when reopened, e.g. after visiting Logs; Apply & Deploy or importing settings clears the draft
- Copy buttons on log views: the deploy logs on the Cluster and Dashboard pages, the Compose preview, the Logs page (copies the same text as Download), the protocol text blocks on the Debug page, and the Build log on the agent's Hub setup page each get a Copy button that also works over plain http on the LAN. The deploy log no longer disappears when a deploy finishes: it stays open while a deploy runs or failed, collapses once the node is Synced, remembers manual open/close across refreshes, and the node cards are not re-rendered while log text is selected
- Nodes without assigned services can be deployed and updated: when the Hub renders a stack with no services ("services:" followed by "{}"), rueckgrat-agent no longer runs docker compose up -d --build, which failed with "no service selected" and rolled back. Instead it stops the previous stack with docker compose down --remove-orphans (run in the stack directory before the swap, so it uses the same compose project the containers were started with), skips that when the previous stack was empty too, and reports the deploy as done. The agent's container status no longer runs docker compose ps for such an empty stack

0.51.6
------

- Linux client packaging fix: fixed a Bash dynamic-scoping bug in scripts/build_packages.sh where install_dependencies() did not declare pkg and check as local, overwriting build_linux_packages()'s pkg variable with the last dependency (pkg-config for chat, libmpv-dev for surveillance) and causing nfpm to emit .deb, .rpm, and Arch packages named pkg-config or libmpv-dev instead of rueckgrat-chat or rueckgrat-surveillance. Added pre-nfpm and post-build dpkg-deb package-name sanity checks that fail the build and remove any misnamed .deb
- Linux client Update ready dialog: added a Copy button beside the terminal install command (apt, pacman, dnf, zypper, rpm) in the shared LinuxInstaller dialog used by both Chat and Surveillance

0.51.5 Dont use this one !!!!!!!!! (it was breaking the chat installer which lead to destroying the window manager) !!!!!!!!!
------

- Hub deploy builds the sandbox image and runs SMB again: the stack the Hub Manager renders for the hub node now builds rueckgrat-sandbox:latest (a sandbox service with scale 0, so it is built with the stack but never started), which the contacts' sandbox containers, share_file and saving TTS audio need, and it runs rueckgrat_smb next to the hub when the file share is set to smb. Both were only done by the old install.sh, so since the new install method the hub logged "sandboxes not renewed ImageNotFound" and sharing files from a contact's sandbox failed, and the SMB shares were not served
- Removed the old cluster installer and what only it used: install.sh (its client packaging, --apk and --linux-packages, moved to scripts/build_packages.sh with the same flags, used by the release workflow), uninstall.sh, dev.sh, the #311 desktop config editor rueckgrat/rueckgrat/, rueckgrat/config/config_example.json, rueckgrat/compose.yml and its amd, nvidia and cameras overrides, and rueckgrat/chat/tests/test_install_sh.py. rueckgrat/agent/install.sh now installs gVisor (runsc) from gVisor's apt repository on Debian/Ubuntu and registers it with Docker with --allow-suid, skipping it when it is already registered and only warning when it cannot, so the contacts' sandboxes get gVisor again
- Hub Manager node readiness: each Paired Node card on the Dashboard (and the Cluster page node cards) shows a Stopped / Initialising / Ready pill next to its deploy status (Synced, Pending, ...), so a node that is still starting up after an update can be told apart from a node that is down. Stopped: the node is offline or its rueckgrat_node container is not running; Initialising: rueckgrat_node is running but the hub's websocket to it is not connected yet, because the node only serves once it has loaded its modules; Ready: the hub is connected to the node. Nodes without a rueckgrat_node container (e.g. a gateway) are Ready while online with their containers running. rueckgrat_node's GET /health now also reports ready
- Hub Manager Dashboard live node metrics: the Paired Nodes cards on the Dashboard now show only live data from each node's last heartbeat (CPU %, RAM used / total, HDD used / total, and per GPU the utilization % and VRAM used / total) instead of the planned RAM / VRAM / HDD role budget bars, which stay on the Cluster page where roles are configured. All live bars share one fixed-column grid so they line up, and the node status line no longer shows a doubled "rev rev-10" (on the Cluster page too)
- Longer timeout for non-streamed LLM replies: rueckgrat_node now waits 600 s (was 240 s) for llama.cpp on a non-streamed chat without its own timeout, and the hub waits 615 s (was 240 s) for the node, so long tool setup rounds on a slow node are no longer cut off after 4 minutes. Streamed chats keep 240 s, and calls that send their own timeout (agent jobs) are unchanged
- #331 Hub to node auth: the hub's downloads from a node (generated images from rueckgrat_node's /downloads/images) now send the NODE_AUTH_TOKEN Bearer token, so images reach /hub/images instead of failing with 401 and being requested again and again. Pushing a custom voice to the tts node no longer fails with "name 'self' is not defined" and sends the token too
- #331 Defensive security audit: the Hub's DEBUG logs no longer show auth tokens. The websockets library logged every websocket handshake header, including "authorization: Bearer <token>", when the log level is DEBUG; the shared logger now replaces the value of authorization, cookie and set-cookie header lines, any "Bearer <token>" and token query parameters with "***". The Hub's model downloads (Infrastructure._download_file) now send NODE_AUTH_TOKEN only to URLs on a cluster node, never to external sources such as huggingface.co. The login and WebDAV rate limiting take the client IP from Cf-Connecting-Ip / X-Forwarded-For / X-Real-IP only when the direct peer is a local proxy (loopback or a Docker network), so a client that reaches the published Hub port directly can no longer pick a new rate-limit bucket by writing those headers. The Cluster page puts node ids and discovered peer URLs into data attributes instead of inline onclick JavaScript strings, where an HTML-escaped quote would be decoded back and could break out of the string

0.51.4
------

- #331 Security hardening across Hub, Node, and Agent: removed the hardcoded HUB_SECRET_KEY fallback (auto-generating and persisting a 32-byte random secret with 0600 permissions in the Hub DB directory and in StackRenderer / StackManager::buildDefaultHubStack), guarded POST /api/bootstrap/cancel on rueckgrat-agent with 403 unless bootstrap is actively running or Hub Bearer auth is provided, added cluster-generated NODE_AUTH_TOKEN Bearer authentication on rueckgrat_node (HTTP + /ws, keeping /health open) and loopback-only binding + LLAMA_ARG_API_KEY on llama-server/instruct-server, added LoginRateLimiter sliding-window per-IP and per-username backoff (429 + Retry-After) on POST /login and WebDAV /dav, added constant-time dummy Argon2 verification on unknown usernames, added HTTP security headers (nosniff, DENY, no-referrer, CSP) on Hub Management responses, and bumped session_version on password changes to invalidate active JWTs immediately
- Hub Manager unified Updates card: replaced the separate top update notice and Paired Nodes agent status line with one prominent Updates card at the top of the Dashboard showing both Stack (Hub & Nodes) and Node Agents (rueckgrat-agent) status, accented when updates are available or checks fail, with direct Apply & Deploy / Redeploy and Update all agents actions right in place (backed by a new POST /api/cluster/updates/deploy endpoint that bumps paired nodes from the configured source without changing roles or settings)
- Hub Manager navigation: moved the Logs tab between Analytics and Debug
- Usage Analytics per-host utilization: replaced the cluster-wide Avg GPU Util card with a Per-Host Utilization table showing the average GPU, CPU and RAM usage of each host (sampled at the end of each inference, with sample counts and RAM used/total on hover); hosts without a GPU or with an older agent show a dash instead of 0%. Per-host samples are stored in a new inference_usage_hosts table (created on existing databases too), and rueckgrat-agent now reports its CPU utilization (cpu_util_pct, from /proc/stat between heartbeats) in its hardware snapshot
- Agent self-update reliability and error reporting: SelfUpdater::downloadAndApply now follows redirects hop-by-hop with a fresh client per hop, retries transient network/5xx errors up to 3 times, and preserves the exact HTTP status or transport error instead of a generic failure string; rueckgrat-agent now sends last_error in heartbeats so self-update failures surface directly in the Dashboard Updates card and node cards instead of failing silently

0.51.3
------

- #333 faster-whisper CUDA STT packaging: install nvidia-cublas-cu12 and nvidia-cudnn-cu12 in rueckgrat/node/Dockerfile for CUDA nodes with INSTALL_STT=true even when no PyTorch roles are enabled, and register pip's nvidia/*/lib directories with ldconfig so ctranslate2 finds libcublas.so.12
- #332 image generation on AMD ROCm under the new installer: rueckgrat-agent now injects numeric host HOST_AMD_VIDEO and HOST_AMD_RENDER GIDs into .env (via /dev/kfd and host group lookup) and probes amd_gfx from KFD topology, and StackRenderer and compose.yml now pass TORCH_ROCM_INDEX (rocm6.4 for RDNA4 gfx120* GPUs, rocm6.3 otherwise) so ROCm containers have GPU access and the matching PyTorch wheel
- Hub Docker socket access: rueckgrat-agent now injects numeric HOST_DOCKER_GID into .env (from /var/run/docker.sock or the docker group) and StackRenderer, buildDefaultHubStack, and compose.yml include group_add for HOST_DOCKER_GID on the hub service so hubuser can access Docker for Chat Files, SMB shares, and sandbox reaping
- Dashboard LAN HTTPS URL: added default_sni to the generated and static Caddyfiles so IP-literal HTTPS requests (such as https://<LAN-IP>) without TLS SNI serve the Hub certificate instead of failing the TLS handshake
- Usage Analytics attribution: pass conversation_id and user_id from chat, tool, agent-job, translation, transcript, and image-prompt LLM callers through Infrastructure.chat into LlmTelemetry so Per-User Usage and Heaviest Conversations attribute properly while keeping system maintenance calls under System
- Dashboard source update errors: UpdateChecker now records HTTP status / network error details on failed source archive HEAD checks and DashboardPage surfaces them with a link to Cluster settings instead of failing silently
- Surveillance smoke detection: loosened existing SmokeBackground change thresholds (PIXEL_THRESHOLD 12 -> 20, CHANGED_RATIO 0.05 -> 0.06, MEAN_DELTA 6.0 -> 8.5, FULL_FRAME_CHANGE 0.6 -> 0.75) to reduce bright wall/window false alarms
- llama-server / instruct-server healthcheck: override the upstream llama.cpp image's hardcoded port 8080 HEALTHCHECK in StackRenderer and compose.yml using the configured LLAMA_SERVER_PORT / INSTRUCT_SERVER_PORT so instruct-server on port 8081 reports healthy

0.51.2
------

- #330 improve hub management further
  - Hub Manager Dashboard agent status: the Dashboard always shows the status of the rueckgrat-agents above the Paired Nodes, not only when an agent is outdated. A green dot reads e.g. All 4 agents are up to date (latest release v0.51.1), or lists each node's version when they differ; an amber dot keeps the earlier notice when nodes run an agent older than the latest GitHub release, with a link to Cluster to update them; while the latest release has not been checked yet, the check failed, or update checks are paused while offline, a grey dot shows the agents' current versions with the reason. With no paired nodes it reads No paired agents yet. Agents with a queued self-update are listed as update queued for <node> (to vX.Y.Z), and their node card notes the queued version. For this, GET /api/dashboard adds agent_update_pending (the queued version, or empty) to each node without consuming the queued update
  - Cluster Advanced cleanup: removed the Source SHA-256 (optional) field from Cluster Settings, since the SHA of the master branch tarball keeps changing; the Cluster page no longer reads or sends it, while the Hub still accepts and keeps a stored or imported default_source_sha256, and the agent self-update keeps checking the GitHub release binary SHA-256
  - Cluster Advanced local source directory: the Local source directory (optional) field shows the generic placeholder /path/to/Rueckgrat instead of a personal path
  - Cluster Advanced Hub & Access: the fields sit in a roomier grid so labels and placeholders are no longer cut off (the Local web fetch allowlist spans two columns), and Allow Hub Management from the internet has its own full-width row below them with its note underneath; it still saves on change. The other Advanced sections use the same grid
  - Cluster Advanced sections: the combined Sandbox, Jobs, Indexing & Cameras section is split into separate Jobs, Sandbox, Project Indexing and Cameras sections, and Index max KB is now labelled Max indexed file size (KB) (HUB_INDEX_MAX_KB, larger project files are not indexed)
  - Cluster tokens: when a Hugging Face token or Cloudflare tunnel token is already stored, its empty password field shows **************** instead of Token set (leave blank to keep); leaving it blank still keeps the stored token
  - Cluster Services tree: the vertical connector line of the service tree on Cluster, Nodes no longer disappears while the mouse hovers over a service row, and no longer breaks between a service and the next one while its Advanced panel is open; the checkbox, service name, VRAM / HDD estimate and node dropdown of each service row are now vertically centred on each other, and the horizontal tick of the tree line meets them at that centre

0.51.1
------

- #330 improve hub management
  - Hub Manager default page: opening the Hub Management root (/) shows the Cluster page until the cluster is installed and all in sync, and the Dashboard once it is. The cluster counts as installed and in sync when it has nodes, no node still waits for its first Cluster Setup deploy (freshly paired or the bootstrap hub stack), no saved settings wait for Apply & Deploy, and every node is Synced (nothing pending, deploying, failed or canceled). The agent now sends its paired root page, the Discovered Hubs links and the Open Hub link after a Hub bootstrap to the Hub's / instead of /cluster, so they follow the same choice
  - Hub Manager Users: the Create invite card notes under its fields that emails are currently not used to send invites, and that an email entered there only limits the invite to people who sign up with that email address
- #326 cleanup round
  - Hub Manager internet access: a new switch Allow Hub Management from the internet in Cluster → Advanced (Hub & Access) is off by default, so the Hub Management pages (/, /dashboard, /cluster, /logs, /users in the browser, /analytics, /debug, and the logo and favicon) and their APIs (/api/dashboard, /api/cluster/...) answer 403 Hub Management is restricted to the local network. when opened from the internet, e.g. through the Cloudflare tunnel or a public address, while LAN access keeps working. A request counts as coming from the internet when it carries a Cloudflare header (CF-Connecting-IP, CF-Ray, CF-Visitor, CF-IPCountry) or when the Cloudflare client IP, any X-Forwarded-For hop, X-Real-IP or the direct peer is a public address. The switch saves immediately on change, and the Hub checks it on every request, so it counts at once without a restart or deploy. The apps' own traffic (sign-in, chat, cameras, WebSockets, the apps' user list) and the agents' heartbeat and local source downloads are never restricted. The setting is included in the Cluster settings export and import
  - Hub Manager Dashboard update checks: the Dashboard shows a compact notice when the source archive behind the Source tarball URL on GitHub changed since the last Apply & Deploy (Apply & Deploy remembers the archive's ETag, or its Last-Modified converted to UTC, or its Content-Disposition, and the Hub later compares a HEAD of the same URL, following redirects), with a link to Cluster to Apply & Deploy, and when any paired node's rueckgrat-agent is older than the latest GitHub Release (compared as version numbers), listing those nodes with their versions. A small Check for updates button runs both checks right away and shows when they last ran; otherwise the results are cached for an hour and refreshed in the background, so the Dashboard never waits on GitHub. The checks are skipped while simulated offline is on or a local directory deploy is set, and the source check stays quiet until the first Apply & Deploy after this update. The admin API behind it (POST /api/cluster/updates/check, and updates in GET /api/dashboard) is for admins only
  - Hub Manager local directory cluster deploy: in Cluster → Advanced, admins can select any paired node (hub or worker) and enter a local checkout path so Apply & Deploy packs that directory via `rueckgrat-agent` (`GET /api/source-tarball`, excluding `.git`, build/cache directories, databases, and local secret files), serves it from the Hub under a short-lived random token (`GET /api/cluster/local-source/{token}`), and deploys it to every paired node over pinned Hub TLS without needing a GitHub push or release
  - chat: when the hub shows a changed certificate, the dialog now offers "Forget the old one" and then asks to trust the new certificate directly (matching the surveillance app)
  - smoke detection: a camera's FireDetector checks each smoke box against a slow running background of that camera (`SmokeBackground`). A smoke box whose inside did not change against the background (at least 5% of its pixels by more than 12 grey levels, or 6 grey levels on average) is a static smoke-like surface, e.g. the plain bluish-grey wall on camera 2, and does not count, so it can no longer open or hold a fire event. The background starts with the first frame, so such a surface is left out from the start. While smoke is confirmed its inside is not learnt into the background, so an ongoing plume stays detected, and when at least 60% of the picture changed at once (e.g. heavy smoke filling the room) every smoke box counts. Flames are not affected
  - Hub Manager Logs: a new Logs sub-site (Dashboard, Cluster, Logs, Users) shows the logs of all paired nodes combined in one view, oldest at the top like a terminal. Filters for node, service, level (All, Error, Warn+, Info+, Debug), time range (15 minutes, 1 hour, 6 hours, 24 hours) and a text search apply immediately on change, and the agent's own journal can be included or left out. Live refreshes every 3 seconds and pauses while scrolled up, and the shown lines can be downloaded. The Hub reads the logs from each online node through the new authenticated `GET /api/logs` endpoint of `rueckgrat-agent` (only with the token the Hub got at pairing), which returns timestamped lines of the node's Docker Compose services and of the `rueckgrat-agent` journal. Nodes that are unreachable or still run an agent without this endpoint are listed in a small notice instead of failing the view
  - Hub Manager access control: only admins may open Hub Management. Users get a new is_admin flag (added automatically to existing databases); on a database without any admin the oldest user becomes the admin, so nobody is locked out, and the first-run Create admin account always creates an admin. All Hub Manager data endpoints (Dashboard, Cluster, Logs, Users, settings, export/import, agent updates) answer 403 Admin access required for a signed-in user who is not an admin (401 when not signed in), and the Hub Manager sign-in then shows Admin access required. Sign in with an admin account. instead of a broken page. The Users page has an Admin column and an Admin checkbox in Create user; the Admin checkbox saves on change like the other permissions. An admin cannot remove their own admin access, and the last admin can neither lose admin access nor be deleted. The hub management tool gets user create --admin, user modify NAME --admin on|off (the last admin keeps admin access) and an ADMIN column in user list
  - Hub Manager Invites: the Users page has a new Invites section with the hub management tool's invite commands. Create invite takes an optional email, days until expiry (default 7, 0 = never), max uses (default 1) and the NSFW, Cameras, Surveillance and Manage permissions, and shows the new invite token with a Copy button and its signup link right after creation (the token is only shown once, as only its hash is stored). The Invites table lists ID, email (Any if not bound), uses, expiry, a status badge (open, used, expired), the four permission checkboxes, which save immediately on change like the Users table, and a Remove button. The admin API behind it (GET and POST /api/cluster/invites, PUT /api/cluster/invites/{id}/permissions, DELETE /api/cluster/invites/{id}) is for admins only, like the other Hub Manager endpoints
  - Hub Manager log level: the Logs page has a new Hub & Nodes Log Level dropdown (Debug, Info, Warning, Error, Critical) above the log filters, separate from the Filter displayed lines dropdown that only filters the shown lines. It shows the stored level on sign-in (Debug when none was set) and saves immediately on change, with a short Saved — hub and nodes pick this up within seconds confirmation and no Save button. It stores the same hub setting log_level as hub management's log-level command, so the running hub and its nodes take the new level within a few seconds without a restart. The admin API behind it (GET and PUT /api/cluster/log-level) is for admins only
  - Hub Manager Debug Tools: a new Debug sub-site (Dashboard, Cluster, Logs, Users, Debug) takes over the debug commands of the old hub management tool. Offline Simulation is a switch for simulated offline (the hub acts as if there were no internet, to test the offline fallbacks; the LAN still works) that saves immediately on change with a short confirmation, and the Dashboard's Capabilities show a badge while it is on. Maintenance shows the nightly window and per job (summaries, files) what is done and what waits, and Run now starts the waiting maintenance in the background with a job, scope (one night's batch or all waiting) and user choice; the page follows the run until it ends and shows its result. A second run while one is going is refused. Protocols has Recent Protocols (the newest decision traces with kind, status, duration and line and tool call counts; clicking a row opens its plan, lines, tool calls and outputs, with a switch to show long texts in full) and Tool Stats (calls, failures, average and longest duration and last error per tool). The admin API behind it (GET and PUT /api/cluster/debug/offline-simulate, GET /api/cluster/debug/maintenance, POST /api/cluster/debug/maintenance/run, GET /api/cluster/debug/protocols, /protocols/tools and /protocols/{id}) is for admins only
  - removed the old hub management command line tool (docker exec rueckgrat_hub python -m app.hub_management): everything it did is now in the Hub Management pages (Users and Invites, Logs and the log level, Debug, NOMAD on the Cluster page). The default users of a fresh install.sh -f are still created in the hub container, now directly with the hub's database, with the same empty password and default contact as before. The README, DEVELOPMENT.md and the comments point to the Hub Management pages instead
  - live telemetry: rueckgrat-agent now reports live GPU utilization and VRAM use per GPU in its heartbeats (AMD via sysfs gpu_busy_percent and mem_info_vram_*, NVIDIA via nvidia-smi with a 3 second timeout; unknown values are null), and the Hub tracks its LLM requests in a new LlmTelemetry (queue depth and tokens per second per model over a rolling 5 minute window, for streamed and non-streamed calls; the node now asks llama-server for token counts on streams). The Hub Manager Dashboard shows live GPU utilization and VRAM headroom on each node card and a Live LLM Telemetry section with the queue depth and a per-model tokens/s table, and refreshes every 3 seconds while the tab is visible
  - Hub Manager Analytics: a new usage analytics module logs every finished LLM inference of the hub (streamed or not) in a new inference_usage table (user, conversation, model, LLM slot, streamed, prompt, completion and total tokens, latency, tokens/s, the GPU utilization sampled from the nodes at the end of the call, time), using the LlmTelemetry listener hook; the user comes from the conversation, and background calls without a conversation are logged without a user. A database error while logging is only logged and never disturbs the inference. The new Analytics sub-site (Dashboard, Cluster, Logs, Users, Analytics, Debug) has a time range (24h, 7d, 30d, All) that applies immediately, a summary (total tokens, inference calls, average latency, average tokens/s, average GPU utilization), a Model Dominance table with token share bars, a Per-User Usage table and a Heaviest Conversations table (top 50). The admin API behind it (GET /api/cluster/analytics?range=7d) is for admins only and answers 400 for another range

0.51.0
------

- #324 rethinking the installation process
  - new C++20 `rueckgrat-agent` daemon with one-line installer (`rueckgrat/agent/install.sh`) and uninstaller (`rueckgrat/agent/uninstall.sh`): downloads prebuilt `x86_64` and `aarch64` binaries from GitHub Releases with SHA-256 verification (falling back to building from source), runs as a systemd service, probes host hardware (CPU, RAM, disk, NVIDIA/AMD GPU and VRAM, CUDA version, architecture), discovers and pairs with the Hub over LAN, and reconciles local Docker Compose stacks
  - Hub web UI (Dashboard, Cluster, Users) for managing the cluster: pair and remove nodes, view live online/offline and deploy status in a 2-column Dashboard grid and a vertical Cluster node list, assign services (Chat & Assistant, Voice, Image Generation, Security, NOMAD, Cloudflare Tunnel) with Auto-suggest based on hardware and VRAM, and push changes with Apply & Deploy
  - automatic defaults and settings persistence: settings save automatically on change without Save buttons, the Hub URL and `TORCH_CUDA_INDEX` are derived automatically, the Cloudflare Tunnel node can be picked from paired nodes, and Backup & Restore export/import preserves enabled services and node assignments (preferring online nodes) and queues them for the next Apply & Deploy
  - agent self-updates from GitHub Releases: Update all agents and per-node Update agent buttons automatically resolve the matching release binary and SHA-256 and skip nodes already running that binary

0.50.0
------

- #323 improve offline search
  - offline library search uses Meilisearch when it runs on the NOMAD host: the hub finds it on its own on port 8600 (index kiwix), no extra configuration needed. Its hits come first and link to the articles in the Information Library, the kiwix-serve search adds hits when Meilisearch has fewer than asked for. Without Meilisearch, or when it fails, the search uses kiwix-serve only and tries Meilisearch again after 120 seconds. install.sh asks for the Meilisearch port on the NOMAD host after the NOMAD url, and the Rückgrat desktop application has a Meilisearch port field on the hub page (hub.meilisearch_port, default 8600, NOMAD_MEILISEARCH_PORT in .env)
  - scripts/index_zims.py indexes selected ZIM books of NOMAD's Information Library (the DevDocs books by default, --include and --exclude choose others) into Meilisearch, unchanged books are skipped. DEVELOPMENT.md describes how to improve offline websearches: adding ZIM files to NOMAD's Information Library, Meilisearch as a Custom App in NOMAD's Supply Depot, and indexing selected books
  - offline library search: the search no longer names all ~300 English books of the NOMAD library in one /search request but at most 20 books per request, and splits a request that kiwix-serve fails with "Internal Server Error" in halves and retries it. Reference books (DevDocs) the query names, by name or alias (c++, cpp, std::vector -> C++ Docs, python -> Python Docs, ...), are searched on their own first, with their title suggestions (/suggest, e.g. "std::vector" and "vector" find header/vector and std::vector) before their full text hits, so they come before Wikipedia and the Q&A sites. The full text query drops Xapian operator characters ("std::vector" -> "std vector", "C++" stays). The text of a library page keeps content tables (the member tables of DevDocs / cppreference pages), one line per row, and still drops Wikipedia infobox and navbox tables. The offline library search tries once more with the key words only when it found nothing useful, as the web search does
- #265 local web searches: the user can set a manual location override in chat Settings -> Preferences (all platforms) and on Android the app also uses the phone's location via flet-geolocator when available (reverse-geocoded to city/country on the hub). The location is only passed to websearch tool prompts and never added to chat scene context
- settings UI (chat and surveillance): each editable settings page (Account, Preferences, Network, Appearance) now has a single Save button instead of per-section save buttons, and switching tabs or leaving Settings with unsaved changes shows a warning dialog (Cancel / Discard / Save)
- #322 Windows self-update: strip inherited Flet and embedded Python runtime environment variables (in both WindowsInstaller/LinuxInstaller and the shared Inno Setup script) and set WorkingDir before relaunching the updated app so chat and surveillance show the login screen on the first restart
- #317 a long chat opens faster: the chat shows the newest 30 messages of a conversation when it is opened (was the last 100)
- #311 new Rückgrat desktop application
  - the Rückgrat desktop application has top-level tabs, the first one "Installation" holds the installation configuration editor
  - the settings of the Installation tab are laid out like the alarm settings: each key with its value on the left, all value fields, dropdowns, switches and check boxes the same width, and a grey description of the setting on the right
  - the value fields of the Installation tab are twice as wide (420 instead of 210)
  - the switches and check boxes of the Installation tab have their normal size again, they were scaled up to the width of the value fields
  - the Installation tab has a "Discovery" page that searches the LAN for machines Rückgrat can be installed on, like the LAN discovery of install.sh: machines with an open ssh port, checked with a read-only ssh key login (this machine directly). each usable machine can be added to the configuration with "Add host", the search runs in the background
  - a new configuration in the Rückgrat desktop application starts without hosts, at startup and with the New button, instead of the example host 192.168.1.100
  - the Installation tab has a "User" setting on its Discovery page: the user for the ssh login and sudo on the target machines, like install.sh -u, the user the application was started with by default. it is saved in the configuration as "sudo_user" and loaded back, and discovery logs in as this user
  - "Add host" on the Discovery page adds the discovered host and stays on the Discovery page, so several hosts can be added before editing them
  - a discovered machine that says "no ssh key login" has a "Set up SSH key" button on the Discovery page: a dialog in the app asks for the password of the configured user on that machine, installs the ssh key there with ssh-copy-id and checks the machine again. the password is not saved. a machine whose ssh host key changed shows that instead and gets no key setup
  - fix: "Set up SSH key" failed the login even with the correct password, because ssh did not pass the pipe with the password on to the askpass program. the password now goes through a named pipe that the askpass program opens by its path. if passing the password fails, the dialog says so instead of "wrong password"
- #320 fixed siren and spotlight on Reolink cameras
- #317 a long chat opens faster: the chat shows the newest 30 messages of a conversation when it is opened (was the last 100)

0.49.0
------

- #316 companion was too chatty on surveillance events
- #318 ignore quiet hours for surveillance critical events
- added setting for CPU only rendering of video streams for better compatiblity with old hardware
- #319 companion chooses the conversation
- #310 improve alarm settings
- #310 camera spotlight and siren: each camera vendor is controlled by its own class, Reolink cameras through the official Reolink HTTP API (Login token, SetWhiteLed, AudioAlarmPlay) on the HTTPS or HTTP port enabled on the camera; a category's Test switches the camera spotlight and siren on the first camera as a real alarm does, and Stop, We're safe or a real alarm switches them off
- #310 the check boxes "Camera spotlight" and "Camera siren" in the Alarms dialog are disabled for now
- #320 Reolink camera siren: stopping the siren uses alarm_mode "manul", which the cameras accept; "manu" was refused with "param error", so Stop of a test or the end of an alarm could not stop the siren
- #320 the check boxes "Camera spotlight" and "Camera siren" in the Alarms dialog are enabled again
- #320 a category's Test in the Alarms dialog neither turns the camera spotlight on nor runs the camera siren, and a note under those check boxes says so; a real alarm still switches them on as configured
- #320 the actions of each category in the Alarms dialog use the same layout as the settings above them: key as the label on the value field, value, and a grey description to the right; the descriptions of "Camera spotlight" and "Camera siren" say that they are not run during the test
- #320 added a Border colour setting (preset colours and custom colour chooser) for each alarm category's flashing border

0.48.0
------

- #294 priority-ordered alarm rules for surveillance events, in the Alarms dialog: each rule matches who (a group of the known people, only for known faces), what (the kind of event, faces split into known and unknown faces), where (a camera) and when (a time of day, also over midnight, and days of the week), and gives the events it matches an alarm category and a colour on the timeline (a palette colour, a custom #RRGGBB, the colour of the people's group or of the category). the first rule from the top that matches wins, and an event no rule matches is red. rules can be added, changed, moved up and down, disabled and deleted. the rules are kept on the hub (camera_alarm_rules, additive; GET and PUT /cameras/alarm-rules) and colour the events in the timeline's lanes, the events strip, the List mode and the dots in Filter -> Types, which lists known and unknown faces separately. the colour dropdown of each event kind is gone, and the categories of the kinds and their alarms stay
- #312 priority cameras: a layout button (in the surveillance app's top bar, in chat's cameras header) opens a menu of the cameras where any number of them can be checked as priority, with "None" to clear. when some but not all cameras are priority, they show bigger than the others in the Live and Timeline grids, like the layouts of a network video recorder: the view is a virtual grid of uniform cells with the camera's aspect ratio, a priority camera takes a square block of k_p x k_p cells and another camera a square block of k_r x k_r cells with k_r smaller than k_p (it can be bigger than one cell, but never as big as a priority camera). the priority cameras are placed first, top left, then the others fill the gaps. of all column counts and block sizes the layout takes the one that shows all cameras without scrolling, keeping a cell at least 210 wide, and among those the one whose cameras cover most of the view, then the bigger priority camera, then the bigger other camera. if none fits, the one that shows most cameras on the first screen, and the grid scrolls. this gives the classic layouts, e.g. 1 priority and 5 others: a 3x3 with the priority camera 2x2 in the top left, 1 and 7: a 4x4 with it 3x3, 2 and 8 or 3 priority cameras: a 4x4 with 2x2 blocks. the tiles are placed in one stack, centred, from the top, and are only moved and resized, so their streams do not start anew. a very narrow window stacks the cameras one per row. none or all priority keeps the plain grid. the choice is kept on this device, in the surveillance client's and chat's settings, and needs no hub change

- #294 each kind of surveillance event can get its own colour on the timeline, in the Alarms dialog: beside its category, each kind has a colour dropdown with the colours of the groups of people and "Default" (the kind's own colour). the colour is shared on the hub and shows for the kind's events in the timeline's lanes (episodes and markers), the events strip above them, the dots in Filter -> Types and the List mode. events of people keep their colours (a group's colour, red for unknown or ungrouped people)
- cameras can be disabled in their settings dialog (Enabled switch): disabled cameras are excluded from relaying and detection on the node, show a large disabled icon in Live view (while keeping single-camera edit access to re-enable them), and log camera_disabled (spanning the disabled interval) and camera_enabled events through the existing events system so Timeline view shows the disabled icon during any time a camera was disabled, and both event kinds appear in the timeline lanes, events strip, Filter -> Types menu, List view, and Alarms dialog
- #313 the surveillance app has a Map mode beside Live, Timeline and List: upload a property or floorplan image as background (stored on the hub via ImageStore; replacing or removing it cleans up the old image) and place each camera on it with its position, compass orientation (0°–359°) and field-of-view cone (10°–180°). managers can edit placements (click to place, drag to move, sliders for orientation, FOV and range, remove from map). each camera has a range: how far its FOV cone reaches on the map, as a share (3 % to 100 %) of the shorter side of the shown map image, so it stays in proportion when the window is resized. a camera without a range keeps the cone size from before. managers can replace or remove the image; all surveillance users can view the map and click a placed camera to open its single-camera stream
- #293 the surveillance app has a List mode beside Live and Timeline: the events of the timeline's range as a list only, newest first, each with when, the camera, a dot in the event's colour, what was detected and how long it went on. a click on an event opens it in the event dialog (its snapshot, clip and faces, which can be named or changed there). the range (presets, custom range) and the filters are the timeline's own, so they stay when switching between Timeline and List, and the list refreshes itself like the timeline
- #293 "Types" in the timeline's toolbar, beside "Cameras", chooses which kinds of events show, in the timeline and in the list alike: the others go from the lanes, from previous / next event, the Events mode and the pictures at the playhead, and from the list
- #305 the timeline shows one lane for each camera, stacked, with the camera's name on its left: the camera's episodes as the lane's background and its events on its lower edge, one playhead down through all lanes, the times of the range above and below over the lanes. "Cameras" in the timeline's toolbar chooses which cameras show: the others' lanes go, and previous / next event, the Events mode and the pictures at the playhead leave their events out. at most 4 lanes show at first, the others by scrolling, and the divider under the timeline, dragged down or up, shows more or fewer lanes (1 to 12)
- #308 a face of a surveillance event that was named wrong can be corrected: a face with a name has "Change" next to it in the event's details (only for users who may change the surveillance), which opens "Who is this?" again. there it can be named as another known person or a new one, or made unknown again with "Not this person". the features the face gave the person it was named as before go from that person (for a naming from before, one with the same features), so the wrong name is not learned further, and the event says its faces' names now. naming the same face again as the same person keeps one sample of it (before: one more each time)
- #308 the name in "Who is this?" is a dropdown that can be typed in: one of the people known already can be picked from the list (filtered while typing), or a new name typed. a known person picked shows their group, so it stays theirs unless changed, and a face named already starts with its name and group
- #309 a camera with an optical zoom (e.g. a Reolink P437) can be zoomed in the surveillance app and chat's cameras tool: the camera on its own has a zoom slider from wide to tele in its bar, shown only when the camera has a zoom, and releasing it moves the zoom there. the hub asks the camera relay node, which moves the zoom over ONVIF (PTZ) with the camera's login (GET and POST /cameras/{id}/zoom, for everyone who may use the cameras, like listening and talking). a camera that can move its zoom to a position gets it directly, a camera that can only zoom in or out continuously (a Reolink P437, which does not tell where its zoom is) zooms for a share of the time from wide to tele, from where the camera relay node left it. the ends are reached by zooming there long enough from anywhere, and a position while that place is not known yet (e.g. after the node started) first zooms all the way wide
- a camera that got another address from the router is found again on its own: every scan also notes the camera's hardware address (MAC) from the camera relay node's ARP table (not the router's, so a camera behind a router gets none). when a camera's feed is interrupted, or its stream or snapshot fails, the hub scans again (at most once in 5 minutes) and a known camera found at a new address, by its ONVIF id or else by its MAC, is moved there with its ONVIF and stream urls, keeping its name, login, settings, ignore zones and events, and is relayed again. a scan by the user does the same. before, a camera without an ONVIF id (e.g. a Tapo) showed up a second time at its new address, and a camera with one kept its old stream urls and stayed black until its streams were looked up again

0.47.1
------

- the installer's info block (also ./install.sh --info) shows the mainboard, the RAM and every GPU with its VRAM
  - mainboard: board vendor and board name (e.g. ASRock Z590 Extreme WiFi 6E), the vendor only once when the board name starts with it. firmware placeholders like "To Be Filled By O.E.M." or "Default string" are left out, ARM boards without them show the device tree model, else --
  - RAM: the memory the kernel has (MemTotal) in GiB (e.g. 125.7 GiB). lsmem is not used, its online memory can be more than the installed memory (130 GiB on a 128 GiB machine)
  - GPUs: one GPU line per GPU instead of all names in one line, each with its VRAM when it is known (e.g. (24 GB VRAM)): from the driver's mem_info_vram_total, for NVIDIA otherwise from nvidia-smi. no GPU still shows None detected
  - kept for later in MAINBOARD_INFO, RAM_KB (MemTotal), RAM_GIB and RAM_INFO, and the arrays GPUS, GPU_VRAM_BYTES and GPU_VRAM_GB (one entry per GPU, empty VRAM when unknown). GPU_INFO stays the GPU names in one line
- a surveillance event longer than about 2 minutes records its whole clip and sound, not only the first 2 minutes: the node records the clip in chunks of about 2 minutes (the same length limit as before, in frames or sound), the hub fetches each chunk as soon as it is full while the event goes on, so the node keeps only a few chunks in memory
  - the hub puts the chunks' frames one after the other into the event's clip (a frame it has already is left out) and joins their sound into the event's one sound file (a gap silent), the clip plays through all of it with its sound
  - the sound is transcribed once, when the event's last chunk is stored, the companions still wait for that transcript
  - an event its people's group or its camera keeps without pictures gets no chunk of its clip back later
  - the timeline and the clip controls of the camera on its own load the frames and the sound again when the clip grew, a clip playing goes on into the new frames
  - a hub from before fetches the first chunk once the event ended (as before), a node from before is fetched from as before
- jumping to a surveillance event that was detected after its clip stopped at the clip's length limit (a long event) shows the event's stored snapshot, the frame its boxes were detected on, with the boxes at full opacity, instead of the clip's last frame with faded boxes. the same when the camera on its own follows the playhead there, and stepping, playing and jump to beginning of its clip go on from the snapshot
- the boxes of unknown faces over a surveillance event's picture show the face's number, the same as "unknown person N" in the details under the picture (e.g. unknown 2 and unknown 3), before they only said unknown
- the clip controls of a surveillance event have a jump to beginning button (before previous frame): it stops the clip and its sound and shows the first frame again, so the clip can be played again
- #304 fewer false cats and dogs: the people and animals are found by D-FINE-S (trained on COCO, Apache-2.0) instead of YOLOX-S, on the cpu with onnxruntime, which the node has already for the sound detection
  - its model is part of the registry model camera-detection, downloaded from onnx-community/dfine_s_coco-ONNX the next time a camera looks at a moving frame and checked by its sha256. the old YOLOX-S file stays unused in cameras/detection
  - an animal counts from 70 % certainty (was 50 %), people still from 50 %
  - an animal whose box lies mostly (half or more) inside a person's box is left out, so a person under a blanket is no dog
  - an animal counts only when it was seen in two analyses in a row in about the same place, people and faces count at once as before
  - elephant, zebra and giraffe are not reported as animals any more
- #306 better sound detection: the cameras' microphones are listened to by CED-Mini (trained on AudioSet, Apache-2.0) instead of YAMNet, on the cpu with onnxruntime
  - its model is the registry model camera-audio, downloaded from mispeech/ced-mini the next time a camera is listened to and checked by its sha256. the old YAMNet file stays unused in cameras/audio
- #299 notifications on Linux and Windows
  - Linux: gdbus took the notification's timeout (-1) for an option and only printed its usage, nothing was shown
  - Windows: a toast through Windows PowerShell (no new dependency), before it was only logged, also the #287 alarms
- a fire or a sound that goes on longer than 2 minutes is one event now (one alarm, one companion message), not cut into several, its clip keeps the first 2 minutes like a long movement
- #297 the default contact starts as a companion when its character file says so (profile.companion_settings.companion), for users created by the installer or hub management and for users who sign up
- #295 the translator remembers the languages last chosen for both halves (translate_languages in the chat's settings file)
- #298 flags on Windows: the full Noto Color Emoji font comes with the apps now (chat and surveillance, in the shared rueckgrat_client), the language flags of the translator and the transcription use it, so they show on Windows too. other emoji keep the system's emoji font
- #291 the Windows update asks before it closes the window and starts the app again (Restart now or Later, later tries again at the next look)
- #296 fire and smoke detection by a trained model instead of the colour and haze rules: YOLOv8n fine-tuned on the D-Fire dataset (AGPL-3.0), on the cpu with OpenCV
  - the old smoke rule took a grey, noisy night or IR picture for smoke (boxes over almost the whole picture), the model does not
  - flames and smoke still have to be seen in 3 of the last 5 frames in about the same place, the fire's ignore zones still count, flames from 50 %, smoke from the camera's smoke threshold (60 % by default)
  - its model is a registry model (camera-fire), downloaded the first time a camera looks for fire and checked by its sha256: the ONNX export of the original weights from tanzfisch/fire-smoke-yolov8n-onnx, so the node needs no torch or Ultralytics for it
- #302 the clip controls under a camera in the timeline: previous and next start from the frame shown (the playhead's), before both jumped to the clip's first frame
  - a frame stepped or played to stays, before the timeline's refresh every few seconds put the playhead's frame back. moving the playhead shows its frame again
  - recordings have 5 frames a second instead of one: the node takes 5 frames a second from the camera (was 2), a clip keeps one every 0.2 s, up to 652 frames (was 132) for the same length
  - people, faces and fire are still looked for at most once a second, the fire's 3 of 5 frames confirmation still spans about 5 s. motion starts after 4 moving frames in a row (was 2) and its background learns slower per frame, so both keep about the timing they had at 2 frames a second
  - the clip controls play a clip in real time by the times of its frames and say how many frames a second it has, so older recordings of one frame a second play as before
  - each camera has its recording fps (1 to 15, 5 by default) and how often it looks for people and fire (every 0.2 to 10 s, 1 s by default), in the camera's settings under Detection
  - the node takes as many frames a second as the clips or the detection need, whichever is more, and the clips keep the recording fps. a changed rate starts the camera's ffmpeg again without ending its open events
  - motion starts once frames moved for about 0.5 s in a row, whatever the frame rate, and its background learns by the time between frames
  - "Who is this?" under a camera on its own in the timeline no longer fails with "Control must be added to the page first"
  - detection boxes over a clip in the timeline are drawn as before on the event's snapshot, the frame the detection was made on, and at 40 % opacity (outline and label) on the clip's other frames
  - jumping to an event in the timeline (previous / next event, a marker, the Events mode) puts the playhead on the frame its boxes were detected on, where they are drawn at full opacity. the node keeps when that frame was taken with the event (for a face the sub stream's frame, also when the snapshot is the sharp main stream's), the hub stores it, and the boxes are faded to 40 % on the clip's other frames by their time. events stored before land on their start and keep the comparison with the snapshot
  - an event that is still going on is drawn on the timeline up to now, and an event's marker in the lower row is at the frame its boxes were detected on (its start for an event stored before the detection time was kept)
- #301 the clips of the surveillance events have the camera's sound: the node records it from 5 s before an event to 5 s after its end (16 kHz mono, as the sound detection hears it) while the camera's sound is listened to (its settings: Listen for sounds, record them with the clips, on by default)
  - the hub stores it with the clip (a WAV beside the frames, gone with them when the event is deleted, pruned or kept as text only) and serves it (GET /cameras/events/{id}/audio, the event's audio_at says when it begins)
  - the surveillance app plays it along when a clip is played and is silent while stepping or moving the playhead. cameras without a microphone and clips recorded before have no sound
  - what was said in a clip's sound is written down with the event (faster-whisper on the speech to text node, only the speech: a clip without speech gets nothing) and shown as Said with the event's details
  - the companions hear of a camera event once what was said in its clip is known, and their prompt says it (SAID: ...). they hear at once when the clip has no sound, the camera's sound is off, no speech to text node is there or the transcription failed, and after 5 minutes at most when the transcript never comes. the alerts (alarms, notifications of the apps) go out at once as before

0.47.0
------

- #286 surveillance settings like chat (account, preferences, network, appearance, credits, licenses), shared with chat in client_common
  - the settings sections, the settings layout, the theme and the message box, copy button and section buttons moved to the shared rueckgrat_client, chat uses them from there and works as before
  - the surveillance app's log out button is now a settings button, log out is in Settings, Account
  - Updates switch in the surveillance settings (auto_update in its settings file), dark mode and text size stored there too
- #287 surveillance alarms: each kind of event has a category (critical, important, normal, not important), set in the surveillance app's Alarms
  - defaults: fire and smoke and alarms critical, breaking glass, a baby crying, people, faces and a camera down important, movement and a feed interrupted normal, animals and barking not important
  - the companion hears the category of an event (CATEGORY) and reacts to it
  - per category a Notify switch (on for critical): a notification on chat and the surveillance app of every surveillance user, once per event, even while the app is in front
- installer touch ups
  - installs its own dependencies on a blank Debian (jq, curl, pciutils, gnupg, python3-venv); ssh, rsync and sudo are still expected to be set up
  - the python3-venv check creates a test venv, so a missing package is no longer missed on Debian 12/13 (python3-venv instead of python3.13-venv)
  - the caddy certificate no longer has IP 192.168.2.39 hardcoded, it gets rueckgrat.hub, localhost, 127.0.0.1 and the hub address
  - a failed host ends with an error and exit code 1 instead of "All done!"
  - warns early when the SMB port is already taken on a host and lets you change the share or port
  - all key/value lines go through one function, long values wrap with a hanging indent
  - removed the service name field (services are identified by type only) and the leftover node modules line
- improved ui scale
- #279 users created with hub management (user create, also the installer's default users) get the same default contact as users who sign up in the app
- #288 less surveillance event noise
  - a movement that goes on longer than 2 minutes is one event now, not cut into several (fire and sound events are still cut at 2 minutes, their clips stay bounded)
  - a plain motion (nothing found in it) shorter than 2 seconds is not published any more, one with a person, animal or face in it still is
- fixed endless loop during installation because forced sequential task queue

0.46.0
------

- #285 the chat and surveillance apps update themselves from GitHub releases (Android, Windows, Linux), no app store needed
  - every build gets a build number (the git commit count) in assets/build.json, the APK gets it as versionCode
  - the apps look for the GitHub release of the hub's version (tag v0.46.0 or 0.46.0) at start, every 4 hours, when the hub's version changes and right away when the hub blocks them for an old API; no internet or no release does nothing
  - each release carries rueckgrat-<app>-update-<platform>.json with the build number, file names, sizes and sha256 of its builds; the apps check the download against it
  - Android installs with the system package installer: one "install unknown apps" grant and, after the first update, silent on Android 12+; a notification says the app was updated
  - Windows runs the setup silently and starts the app again, no admin needed
  - Linux AppImage and tar.gz swap themselves and restart, deb, rpm and Arch packages show a one line install command
  - Updates switch in the chat settings (on by default), auto_update in the surveillance settings file; source checkouts never update themselves
  - CI signs the APK with the release keystore from the repository secrets and fails without it, so every release can update the one before
  - existing phones need one manual install of the first APK signed with the release key

0.45.0
------

- fixed ui spacing for camera tool in chat app
- fixed file type for camera_dialog and cameras_page so they get picked up by windows installer
- #274 refactor common part
- #282 debounce buttons that fired multiple times on fast clicks (login, send, image gen)
- #281 a chat user can no longer set the log level of the whole system (removed the hub's /log-level route)
  - hub management sets the log level of the running hub and its nodes (hub_management log-level)
- #283 placeholder profile picture for contacts and users without an image (none made yet or no image gen installed)
- #269 the Rückgrat logo as the Android app icon and as the small icon of the Android notifications
- #278 pimping the installer with gum

0.44.0
------

- #277 surveillance package installer
- fixed issue with images in price finder

0.43.0
------

- #272 reuse image gen parameters
- #273 survailance tool
  - the installer asks for the camera relay (a node service, default no): it sets INSTALL_CAMERAS, puts the node on the host network with compose.cameras.yml and stops with an explanation when Docker Compose is older than 2.24
  - the installer asks for the native surveillance client (default no): independent of chat: it asks for the hub, writes its own settings file, installs libmpv and GStreamer for the distro and its own venv, run it with rueckgrat/surveillance/run.sh
  - who may use it is set per user, like NSFW: cameras (watch, listen and talk in chat's cameras tool and the surveillance app) and surveillance (the surveillance app: scan, names and logins, the timeline with its clips, known people; includes the cameras). both are off for everybody until set, with hub_management user create / modify (--cameras, --surveillance, the first takes effect at once on the hub) and invite create / modify. the hub refuses the others (403), chat hides the tool and the surveillance app does not let them in. cameras, events and known people are shared by all users who may use them
  - known people belong to groups (family, friends, any): "Who is this?" picks one, none or makes a new one; the surveillance app's People renames groups, changes what their people's events keep and their colour, moves, renames and forgets people. a group keeps images (snapshot and clip), text (only what was seen) or none (the event is forgotten for good). anybody unknown or in no group keeps everything, an event with several faces keeps what the most detailed asks for. a change counts for the next events only
  - the timeline shows anybody unknown or in no group in red, people of a group in its colour
  - every event has an importance from 0.0 to 1.0 (movement 0.1, a person 0.5, anybody unknown or in no group 0.95, else their group's)
  - a camera whose feed is interrupted is an event too (feed_interrupted): the stream stopped sending, or the picture is black or one flat colour (an error screen) for 10 seconds, logged like movement. it has no snapshot while the stream is gone and shows in magenta on the timeline. once it lasted the camera's grace time (default 5 minutes), going on or ended, it becomes a camera down event (camera_down, dark purple on the timeline) and the companions hear of it once, although the camera never came back. per camera, in its edit dialog of the surveillance app: whether to look for it, after how many minutes it becomes camera down and how dark black is (0: only the stream)
  - a companion can hear of the camera events (Surveillance events in its companion settings, only for users of the surveillance tool): when an event ended, and once more when its faces became known, it gets the camera, who with their group and the importance and decides itself whether to tell you, with the snapshot when the event kept it and photos are allowed. its quiet hours count

0.42.0
------

- #263 large projects: every project folder gets an index, a map the agent job's worker reads instead of the whole project
  - .rueckgrat/index.md is the top layer the worker reads first: what the project is, its main folders, entry points, how it builds and tests, where its conventions are
  - .rueckgrat/index.db (sqlite) holds every file with a summary, the symbols (classes, functions, methods ... with their lines, signatures and doc lines) and the references (calls, class uses, imports and where they are)
  - symbols and references come from tree-sitter (tree-sitter-language-pack) for every language with a tags query, Python too; the hub image comes with the common grammars
  - the hub brings the index up to date at the start of every job and after its check passed, by content hash: only new and changed files are parsed again, files over HUB_INDEX_MAX_KB (256 KB) are skipped, no limit on how many files
  - the model writes the summaries bottom up (files, folders, the project), by the general llm
  - an index that can't be made is logged and never fails the job
  - the worker's new project tool: overview, folder, file, find (where a name is defined), uses (where it is called or imported), read
  - spawn_job takes a public git repository (repo) on any host: the job clones it into a project folder named after it, adds .rueckgrat/ to .git/info/exclude, turns off git's fileMode (the contacts' files are also an SMB share, which cannot keep executable bits), indexes it, distills its conventions from its docs and configs into .rueckgrat/conventions.md and then works on it
  - a message that names a git repository (a GitHub, GitLab or Codeberg owner/repo URL, git@host:path.git, or a path ending in .git) starts a job, not a page fetch: spawn_job outranks fetch_url
  - agent jobs: a worker may now use the whole job, HUB_JOB_WORKER_MINUTES 480 (was 30, the controller has 8 h) and HUB_JOB_WORKER_CALLS 1000 (was 100), now that one worker does all the work
- #270 agent refinement
  - the worker keeps as many whole turns as fit in its prompt (75% of the LLM slot with the first message and the earlier lines counted, at least 4; was a fixed 4), and its shortened lines say which lines of which file it read
  - a result tells the worker when it makes a read it made before with no file written since, and once after 40 calls in a row without a written file
  - the worker's note of every turn is in the job's trace
  - the prompts: the plan has one item for each thing the goal asks (also what has to be removed), the facts the worker learns go into its notes, finish names what was checked and what of the goal is not done, a syntax check alone is no proof, and spawn_job keeps "it is like this now and should not be" as an instruction to change it
  - the project tool's uses also lists what a function calls itself, and the worker is told to ask for the callers of a name before it changes related code
  - finish makes the worker trace the default path, what runs when the user does nothing special, through the code as it is now, and compare it with the goal: every mismatch is a part of the goal that is not done
  - the conventions of a project are distilled again: the call was refused with 400 by the instruct llm, whose slot is 8192 tokens, because the sources were up to 30000 chars (about 14000 tokens). The sources are now cut to 5000 estimated tokens, each source gets a share
  - conventions.md is made for every cloned project, not only for one with docs: five short sections (how to check a change, how the parts talk to each other, code style, where things go, housekeeping), only what an agent could get wrong, a line saying not found for a section the sources don't cover, and always that the agent never commits. The call now also sees CI workflows and test configs (Makefile, package.json, pytest.ini, noxfile.py, .gitlab-ci.yml, Jenkinsfile), CONVENTIONS.md, and a small code sample from the index (folders, test files, the signatures of the files whose classes most other files use), the project's own rules (CONVENTIONS, AGENTS, CONTRIBUTING, CLAUDE ...) get twice the share, all within the 5000 estimated tokens and with the reply cut to 60 lines
  - the project's index (the summaries and conventions.md) is written by the general llm, not the small instruct llm, for full precision: the HUB_INDEX_SUMMARY_LLM option is gone. The budgets of these calls (CONVENTIONS_TOKENS 5000, summary batches of 25 items or 9000 chars) stay as they were
- #267 added prompt enhance button for image generation
- #271 image gen tool rework
  - the image page has a second text field for a negative prompt (the default of the hub, low quality, artifacts, ...), the enhance button fills both fields, and the hub uses the negative prompt of the request (empty: its default)
  - the image page takes the same keys as the chat (enter or ctrl+enter sends, the chat setting), has the chat's input layout (fields on top, buttons below) and a retry button that generates the last prompt again


0.41.0
------

- the desktop chat remembers its window position and size and restores them on the next start; a position that is off the current screens uses the default instead
- #260 agent jobs are sessions: one agent loop per job in one project folder, and a follow-up continues it
  - a job is one worker that calls tools, sees the results and decides the next step until it is done; the up-front plan of steps (the planner call, roles, one worker per step) is gone, the worker keeps its plan as a todo list itself
  - every job keeps its folder with it (jobs.folder, also for a running, failed or cancelled job; the hub's schema is now 13, so an existing database is wiped on the next start), and a new job in the same conversation continues the last job's folder by default instead of guessing: no more colour_app_2 next to colour_app for "make it blue instead of green"
  - spawn_job takes an optional project (an existing project continues, a new name starts one) and continue_job (the id of an earlier job of the conversation); its prompt lists the conversation's newest jobs with their ids and folders, its result and the report name the folder
  - the folder is chosen in code, no llm guess: a project path the job names is no longer overridden by the planner's "new", the conversation's bash folder counts for every job (not only ones that name files), a project named in words ("the colour app") is found, and nothing falls back to the conversation's workdir
  - the agent's own files live in the project's hidden .rueckgrat/ folder: PROJECT.md (first line: what the project is, then how to run and test it, decisions, open items) and todo.md; a continuing job reads them first and updates them before it finishes. a PROJECT.md at the top of an older project is still read and moved by the next job
  - the agent builds and tests while it works and names its own check in finish; the check in a clean shell stays the final gate (with the files the job names), a failed job is retried once in the same folder
  - the user's messages reach the running agent's next turn, not only a later step
  - .rueckgrat/ is never delivered with a job's report
  - a find_tools detection also sees the contact's files, so a follow-up that names an earlier project can still offer spawn_job
  - a conversation that already has a job with a folder always offers spawn_job on later turns, scores aside, and the chat is told that changes to that project go through it
  - a job report that would attach more than one file attaches one zip of them named like the folder instead, not each file plus a zip; a single file stays a file
  - the job's final check uses the sandbox HOME (so ~/projects/... works) and PYTHONNOUSERSITE=1, not an empty temporary HOME
- #261 restore chat window size at restart
- #252 a companion pass can offer files from the contact's sandbox with share_file; they are attached to the message it sends. Relative paths are resolved in that contact's files, not in a conversation workdir.

0.40.0
------

- #258 windows installer for chat
  - .\install.ps1 -Installer (in rueckgrat\chat) builds the chat for Windows and packs it as an Inno Setup installer (rueckgrat-chat-<version>-x64-setup.exe: per user, no admin rights, Start menu entry, optional desktop icon, uninstaller, an update replaces the installed version) and a zip (rueckgrat-chat-<version>-x64.zip) in dist\; without the switch it still only sets up the venv
  - the Windows app is rueckgrat-chat.exe with the Rückgrat logo as its icon and Rückgrat as its name and window title, not the default Flet icon and "chat"; the dependencies are listed in [tool.flet.windows] of the pyproject.toml, without the Android extensions
  - a GitHub release also builds the Windows installer and the zip and attaches them to the release; the Release workflow can be run by hand for any tag, branch or commit and with "upload" unticked it keeps the files as artifacts of the run instead of attaching them to a release

0.39.1
------

- #259 the packaged Linux chat writes downloaded images and its other cache files to the app's cache folder (FLET_APP_STORAGE_CACHE, next to the config in ~/.local/share/com.flet.chat), not next to the app in /opt or the unpack directory, which is not writable
  - log lines of the packaged Linux chat each end with a newline again when it is run from a terminal (flet's dart_bridge had replaced stderr and the Flutter runner printed that capture without the newlines)

0.39.0
------

- #228 linux installer for chat app
  - ./install.sh --linux-packages builds the chat for Linux and packs it as .deb (Debian, Ubuntu), .rpm (Fedora, RHEL, openSUSE), .pkg.tar.zst (Arch), .tar.gz and .AppImage in dist/, the way --apk builds the APK; the app is installed in /opt/rueckgrat-chat with the launcher rueckgrat-chat and a menu entry
  - the Linux packages use the Rückgrat logo as the app icon (menu, window and AppImage), not the default Flet icon
  - a GitHub release builds the Linux packages (x86_64 and aarch64) and the Android APK and attaches them to the release
- the chat checks that it fits the hub: the hub reports its API number (API_VERSION in rueckgrat/chat/app/common/utils.py, bumped when a route is removed or renamed or a request or websocket shape changes in a way an old chat can't speak) and its release in /health (hub rebuild needed, compose.yml mounts changelog.md into the hub)
  - a hub whose API is outside what the chat speaks (API_MIN to API_VERSION) shows an "Incompatible hub" error once with both API numbers and releases, and login and the websocket stay blocked until the chat or the hub is updated to the same release
  - an older hub that reports no API only gets a one-time hint and a log line, nothing is blocked

0.38.0
------

- #256 installer: the node can also install an optional instruct LLM (text_to_instruct, a small llama-server on its own port, Qwen3-4B-Instruct by default) to improve tool detection; the hub does not use it yet
  - installer: the llama-server models (main and instruct) are downloaded through the node after it started and before the llama-servers start, and an optional Hugging Face token (HF_TOKEN, asked hidden, saved in the node's config and .env) lets the node download gated models
  - hub and node can use the instruct LLM: the node serves it as text_to_instruct (when installed) through the same chat routes, the hub has the capability instruct_llm and chat(llm="instruct_llm"), which falls back to the general LLM when the instruct LLM is not available; nothing calls it yet (node and hub rebuild needed)
  - tool detection groups: every tool has a detection group (Tool.detection): "laya" (default, Laya alone), "both" (Laya and the LLM classifier: the classifier leads: no is no, recommended is recommended, mandatory stays mandatory only when Laya at least recommends, else recommended) or "llm" (the classifier alone, no Laya questions); one classifier call per tool on the instruct LLM (the general one when it is not there), all at the same time, in parallel with Laya, only when a tool is in those groups; when Laya is down the classifier judges every tool again; every tool starts on "laya" (hub rebuild needed)
  - Tool.question_llm: the LLM classifier's own criteria per tool, Laya never asks them; empty, it gets the tool's Laya questions (question)
- #255 Laya tuning to improve tool detection

0.37.0
------

- #254 tool detection rewritten to the Laya question guidelines (hub rebuild needed)
  - every tool's Laya questions were rewritten and measured against the tuning set (540 rows, 18 new ones from real false positives: roleplay actions like a slap, a hug, a cake, a scream or a song, and requests to list, move or cancel alarms, read text aloud or work out a sine); the thresholds were tuned again
  - a tool question can now also be a yes/no question with criteria, or a two-option choice that is asked in every option order
  - a described action or a roleplay scene no longer offers text to speech; the task tool has a "remind me" question again
  - Laya alone decides: from a tool's recommended score the model is offered the tool, from its mandatory score it must call it. the LLM classifier for unclear scores and for follow-ups, the chat/scene/work gate, the guard questions and the task tool's word check are gone, so tool detection makes one Laya call and no LLM call
  - share_file is always offered and no longer scored: the model decides whether to attach a file, the same way as take_photo or remember
  - the follow-up question is gone: it is no longer asked, scored or shown in the trace
  - a tool can add question_and groups and question_not questions: it scores as the better of its main questions and the weakest and-group, then is capped when a question_not holds
- #253 dynamic characters
  - a contact can have circumstances: situations it is in with the user (e.g. training, competition day), each with when it applies and what changes in it (secondary objectives, tone, engagement, quirks, body language, style); what a circumstance leaves empty stays as in the rest of the profile, the primary objective, identity, appearance, background, relationship and sfw always do
  - after each reply the context update also picks the circumstance that fits the conversation now, in the same llm call; it stays until another one fits, and the next replies are written in it. only the hub log shows which one is active
  - the context update also notes what the user and the contact feel (emotion, free text)
  - a new contact is generated with 2 or 3 circumstances that fit it; the profile page edits, adds and deletes them
  - contacts without circumstances work as before (hub rebuild needed)
  - a new contact's texts are written to the contact itself ("You were their trainer ...", "You sound calm ..."), not to the user, so its character sheet reads as one "You are ..." text; existing contacts keep their texts
  - each of the built-in characters in the characters folder now has 5 circumstances that fit it; new users get them with the default contact, existing contacts keep the profile they already have until they are imported again
- #244 issues with displaying agent progress
  - a background job's progress bar shows only in the conversation that started it, the bars of jobs in other conversations or of other contacts no longer pile up under the status of the open one, and switching conversations drops the old ones
  - opening a conversation again asks the hub for the current progress of its running jobs, the bar is back at once instead of with the job's next update
  - a conversation opened again shows its last status message while the hub still works on it (e.g. "searching the web" with its spinner), and follows the new ones from there; another conversation's status never shows in it, and a status ends with the answer, also when the turn failed
  - the end of a background job stops only the spinner of its own conversation (hub rebuild needed)
  - a new conversation is named after the first sentence of its first message as soon as the reply starts, instead of "..." until the first reply is done; a sentence longer than 60 characters is cut at a whole word with "…", and the topic the contact gives it after the reply replaces it as before (hub rebuild needed)
  - the conversation list and the chat's conversation menu show a new title at once, no reload
- #251 trust on first use of the hub's certificate
  - a hub on the local network (caddy's own certificate) is trusted on first use: the chat shows the SHA-256 fingerprint of the certificate the hub presents, and once the user trusts it only that certificate is accepted for this host and port
  - a hub that presents a different certificate later is refused with an error that shows both fingerprints, nothing connects until the old certificate is forgotten under Settings, Network (Hub certificate, Forget certificate), then the chat asks again
  - each hub (host and port) keeps its own certificate, so another hub in the network settings and back again needs no new trust
  - the certificate install.sh copies next to the chat is pinned without asking when the hub presents it, existing installs keep working
  - a certificate that does not fit the name the chat connects with, or has expired, is reported instead of offered
  - through the Cloudflare tunnel (a publicly trusted certificate) nothing changes, the public CAs verify it and nothing is pinned
  - Android: reopening the app after the first setup no longer starts on the network settings again, while Android kept the app's process alive the chat did not notice the settings were saved
  - the host and port saved in the network settings before logging in are kept after a restart, the login wrote the settings the chat had read at its start over them (same for theme, font size and enter sends changed before a token refresh)
  - another host or port saved in the network settings is used right away, no restart: the session of the old hub is logged out, the login page of the new one opens and its certificate is checked (trusted on first use on the LAN), the certificates trusted for other hubs stay. the same host and port again changes nothing

0.36.0
------

- #243 improve Laya questions
  - bash asks whether the message wants a command like ls, rm, cp, mv, mkdir, df, du, wc, find, chmod, unzip or git run; convert asks whether an amount is wanted in another unit of measure or currency; websearch asks for a country's capital or population, who won an election, and the opening hours of any named place
  - laya_tune: the intentional typo copies are dropped from dataset.jsonl, and the rephrased shopping and phone price rows carry the labels of the rows they rephrase
- #247 PDF tool and mermaid diagrams
  - make_pdf makes a PDF from markdown written into the call or from markdown files in the contact's files (headings, lists, tables, code, quotes), and attaches it like write_file; ```mermaid blocks are drawn as flow charts and other charts (sequence, pie, xychart bar and line, gantt, mindmap, ...), a diagram mermaid can not read stays code and its error goes to the reply
  - the chat draws ```mermaid blocks in its bubbles as diagrams (the hub draws them, POST /diagrams), a tap enlarges one
  - the preview of a .md file shows it block by block like a chat bubble, its ```mermaid blocks drawn as diagrams
  - diagrams in the chat and the .md preview follow the light/dark theme, drawn on the colour they sit on (user bubble, assistant bubble, preview); PDFs stay a light printed page (hub rebuild needed, an older hub draws them light)
  - a PDF in the file explorer or attached to a message opens in the system's default PDF viewer (desktop; the web and android save it)
  - the hub image gets markdown-it-py and mermaid.js (rebuild needed)
- light theme: user bubbles and chrome use a bluish grey family instead of mint (user bubble, icon buttons, input bar, quote bands, slider handle)
- #249 wide view mode
  - a very wide window (from 1200, the files dock still docks from 840) shows the parent's list on the left of the page: the contacts beside a contact's conversations, a contact's conversations beside the chat, the tools as a vertical list beside the characters, translate, image generation, the gallery, transcribe and the Backroom (their tools button hides meanwhile); below 1200, on a phone and in the default window the pages stay as they were
  - the open contact, conversation or tool is framed in that list, a tap opens another like on its own page, back still goes up one page
  - in the contacts menu the contact's image is smaller and on the right, the name and role beside it and the persona under both; the contacts page keeps the larger image on the left
  - the menu on the left has a header: the logo as the R of Rückgrat
  - the conversation, the conversations list and the contacts list are at most 1200 wide and centred on the window (pushed aside only as far as the menu or a docked panel needs), their header still goes all the way across
  - the menu on the left and the panel on the right grow a little with the window (a tenth of the extra width, at most 480)
  - from a window width of 2150 the panel on the right opens by itself (the contact's files beside the chat and the conversations, the image details on the image page and the gallery) and closes again below it if it opened so; a panel the user opened or closed stays that way
  - a reply in another conversation or of another contact shows a number on it in the conversations and contacts lists while they are shown (not kept: it starts at nothing on every page)
  - the image page and the gallery show the details of an image on the right (prompt, negative prompt, model, resolution, seed, steps, cfg, face reference; the gallery also its contact, date and conversation): the last generated image or the one whose info button was pressed (that button is on each listed image and also opens the details; a tap still only opens the image full screen; the header info button opens or closes the details), docked on a wide window and opened with the page, over the images on a narrow one; the gallery picker has none
  - the image details ask the hub with the same image ownership as the gallery, so image-tool and conversation images get their generation info too (hub restart needed)

0.35.0
------

- #238 display markdown files properly
- #240 attempt to improve tool detection
  - the tuner (tune.sh) searches the thresholds by cost under a classifier call budget and prints the classifier share, stack mode records the classifier's verdicts and reasons
  - bash thresholds raised to (0.75, 0.95) after the stack tune (fewer false positives on code a follow-up asks to run)
  - tool detection trusts only very strong Laya scores (the thresholds are raised, only spawn_job's recommended one is lowered to 0.7 because the classifier now judges its wide band); a score between a tool's thresholds, a failed Laya and a follow-up go to one LLM classifier that judges each tool from its full description and Laya questions with the chat's history window (mandatory, recommended or none, with a reason)

0.34.1
------

- #239 improved remember prompt

0.34.0
------

- #234 play button for audio attachments and in the file explorer
- #231 display images with show button as attachment and in file explorer
- share_file is a detection candidate (Laya questions and the follow-up pick), and is still offered with bash
- tighter share_file and follow-up Laya questions (attach or send an existing file; continuing, changing or stopping an earlier turn)
- CopyButton does not update after it was removed from the page (a streamed block re-rendered during the copy check)
- bash gets a recommended text score when the message asks to write or create a script or program and also to run it; find_tools is to be called when the user asks for work no offered tool can do, instead of claiming the work will be done
- generate_image's logo/poster question is for a designed graphic (an app icon, a poster, a logo), and a bash write-and-run text score keeps generate_image recommended at most

0.33.0
------

- #232 cleaning round
  - create_rueckgrat_user.sh replaced by the README section "Creating a Rückgrat user"
  - uninstall: a (all machines) ends the selection, no need to confirm with an empty answer
  - the hub checks a contact's json with Pydantic models (PATCH /contacts/{id}, the default character, the contact generator): unknown keys are dropped, an imported character file's companion switch too, wrong values are refused
  - the new contact wizard's persistent switch is the companion switch ("companion" in the generate request), no persistent key in the profile any more
  - a contact's age is gone (profile page, contact generator): it was never stored
  - the translator and transcriber offer all 100 whisper languages, each with its native name (shown in the picker) and a flag; the node's chatterbox languages come from the same list
  - one list of image styles in app.common (IMAGE_STYLES: the chat's description and the hub's prompt parts per style)
  - text_chunks.py split into TextChunker (sentence chunks) and SpeechText (what of a text is spoken)
  - transcript_commands.py is TranscriptCommand (parse returns the command, not a tuple)
  - a tool is only mandatory when Laya is quite sure: the tuner's mandatory (and the tools' current ones) is 1.2 times the derived value, at most 1.0, recommended is unchanged
  - a chat/scene/work Laya choice gate skips the per-tool questions when the message is confidently casual talk or a scene; a text_score that already reaches recommended (a link: fetch_url) still runs, and the node's chunk merge keeps the highest P(work) so a work request in any part is not skipped
  - a reply that shows nothing (only a remember call, or a cut off one) is answered once more with another seed, silently; still nothing: the message is dropped and an error is logged, the user is not told
  - a worker no longer runs tool detection: each kind has one fixed list of the tools it may need (an agent job, a companion pass, a task), of the ones the registry can use now; a companion still drops the tools the user's settings exclude
  - a worker that gets no reply no longer loops until its time limit: a turn without a call counts as one of its calls, 3 in a row end it with an error, it waits 2 s after a chat the node did not answer and does not ask again without the grammar then (Infrastructure.chat names the reason in info["error"]); the older turns in its prompt are capped to a tenth of the LLM slot's context (the oldest left out, the same turns in a row as one entry) and its turn messages, results header, errors and budget line are shorter
  - a Laya follow-up question (does the latest message refer back to earlier in the conversation) runs in the same batch as the chat/scene/work gate, so a short follow-up is not lost when the gate would skip; at 0.65 the LLM pick decides with the same conversation history a reply sees, between 0.4 and 0.65 the pick is added as recommended on top of Laya's bands (a priority tool still becomes mandatory, as without Laya)
  - tool detection no longer skips messages of fewer than 4 words: they go through the chat/scene/work gate and the follow-up question like any other message
  - laya_tune: poll (0.65, 0.84), text_to_speech (0.55, 0.72), spawn_job (0.6, 0.78), wikipedia (0.45, 0.6) and write_file (0.4, 0.6) from the latest run; the tuner always scores the per-tool questions, also on a follow-up row
  - websearch takes over wikipedia: when a top hit is a Wikipedia article, its summary is added (from the web, or from the offline library without internet); websearch is recommended at 0.2 and never forced (mandatory 1.0); the wikipedia labels in laya_tune were moved to websearch
  - laya_tune --stack measures the whole tool stack: MetaTask's detection and the setup rounds, with a mock conversation and recorded tool calls (no web, sandbox or jobs); Laya and the LLM stay the live nodes
  - laya_tune logs progress to stderr: each phase, one line per row with the rate and ETA, and when the lever advisor starts and finishes
  - join_files is offered on a chat turn (it is no longer in CHAT_EXCLUDED_TOOLS); read_file and edit_file stay workers-only
  - laya_tune --stack always has a text_to_speech node (TTS_NODE or the laya node) so the tool is scored and can be offered
  - a recommended tool call is kept when its arguments are derived from the message (01 and 1, mem and memory); a prompt-example call that shares nothing is still dropped
  - the follow-up question treats a self-contained new task (a project, API, app or script) as not a follow-up; stack mode's neutral history is a short hello, not an offer to help
  - laya_tune applied bash (0.6, 0.75), calculate (0.8, 0.95), convert (0.65, 0.8), current_time (0.5, 0.75), task (0.65, 0.8), spawn_job (0.85, 0.9), MANDATORY_FACTOR 1.0 and JOB_COMPLEXITY 0.35; websearch stays (0.2, 1.0), GATE stays 0.8
  - the lever advisor skips per-tool and gate levers on a file with no tool labels, and reports MANUAL_THRESHOLDS (websearch) as fixed
  - on a follow-up, the LLM pick is told whether the contact's files already hold a project (no hint when they were not checked); a larger program or project should lean to background work rather than a single file change

0.32.1
------

- added missing files

0.32.0
------

- #230 rethinking agents
  - redesigned the agent job worker loop, tasks and companion passes use the same worker framework as agent jobs
  - removed the run_code tool, code runs through spawn_job and bash
  - simple job loop: goal, check and folder decided at the start, one worker per step, only the step's check decides (run in a clean shell in the job's folder), a failed check gets one retry told what failed, then the job fails
  - own sandbox layer instead of llm-sandbox (removed, docker SDK added as hub dependency)
  - one long-lived sandbox container per contact on python:3.11-trixie, with passwordless sudo: sudo apt-get install works and stays while the container lives
  - sandboxes run in gVisor (runsc, HUB_SANDBOX_RUNTIME), the installer installs and registers it with Docker, without it the hub falls back to runc with a warning
  - gVisor is registered with --allow-suid so sudo works in the sandboxes, the installer adds it to an existing runsc registration, the hub warns when it is missing
  - packages installed with sudo apt are recorded and installed again when a container is made for a new image
  - the contact's files are backed up before every agent job worker that changes files, size limit HUB_SANDBOX_BACKUP_MAX_MB (default no limit)
  - new reset_sandbox tool: a fresh container from the clean image with the files kept, on request the files back to the last backup
  - idle sandbox containers are stopped after 24 hours (HUB_SANDBOX_IDLE_MINUTES), the next command starts them again
  - limits of 2 CPUs, 2 GB memory and 256 processes, the uninstall script removes sandboxes and backups
  - the task tool only takes over from spawn_job when the message says when to act (in 2 hours, every day, tomorrow, at 7pm), a build request with "tell me when it works" starts a job
  - task passes see the real state of the contact's background jobs and do not start a job just to check one
  - laya dataset: build requests from a sandbox test that must start a job
  - job workers get 40 calls (HUB_JOB_WORKER_CALLS) and end on finish or when their calls or time are used up, the check decides the rest
  - one folder per job, chosen at the start: a new project, a listed project the job names, for work on files the conversation's project, else the conversation's workdir, workers start in it
  - the job delivers the files (those it names, else the changed files without build output), a failed job sends what it made, reports never claim files that are not attached
  - a failed job's report says which step failed and why (the check and its output) and never promises to retry
  - workers know how long a reply can be (from the llm's context), short worker, plan and report prompts, no review, merge or retry llm calls
  - job workers always get the shell and file tools, the user's messages during a job go to its next step


0.31.0
------

- #193 webdav for colaborative access to the files an AI is working on
- #225 SMB for colaborative access to the files an AI is working on
- #226 allow companions to share files
- #227 fixing error handling in agent jobs

0.30.0
------

- #215 unify protocols for jobs, tasks and companions
- #220 added uninstall script
- #167 companion greeting handling
- #222 offline websearch, wikipedia and maps with an optional Project NOMAD in the LAN
  - installer asks for the NOMAD url, hub manager offline nomad changes or clears it later, no restart
  - wikipedia and websearch fall back to NOMAD's kiwix library without internet, websearch searches all books of the language
  - book list is read live from kiwix, the hub keeps no copy
  - show_map draws offline tiles in the hub from NOMAD's pmtiles, places are found by their wikipedia coordinates, a tap opens NOMAD's map
  - fetch_url is always available, without internet it still reads pages in the LAN, NOMAD and kiwix are allowed automatically
  - convert works offline, currency rates are saved once a day and fetched on the first hub start
  - hub manager offline simulate on|off acts as if there were no internet, offline status shows NOMAD, its library and map
  - new capabilities library and offline_map, shown in the chat's status
  - added pmtiles, mapbox-vector-tile and Pillow hub dependencies
- fixed offline library links with special characters in their path (encoded twice)
- websearch always searches NOMAD's library next to the web, the best answers of both make the result
- copy buttons on every text block of a bubble (text, code, quotes, tables tab separated) and in the text preview
- a copy button for the whole reply under the assistant's bubble, also without sources
- block copy buttons are small and sit in the top right corner, one line messages keep their height
- fixed quote blocks breaking the rendering of their bubble
- the yellow connection bar is semi transparent and lets clicks through
- show_map is picked for questions where a place is, e.g. "where is the pyramid of giza?" or "Where's Wellington"
- offline map labels use the English name, else the local one in the Noto font of its script (Cyrillic, Greek, Arabic, Hebrew, Thai, Devanagari, CJK), nothing drawn as boxes
- offline map tiles drawn by the last hub are cleared on hub start
- added Noto fonts (~135 MB) to the hub image and the fonttools hub dependency

0.29.0
------

- #170 added task tool which creates repeating or one of tasks in the background 
- #197 added tts tool which turns text in to speech for the user to donwload
- #212 added join_files tool which joins text or audio files into one file, for jobs and tasks only
- #209 improved writing files to the sandbox
  - write_file and text_to_speech take a full path, e.g. a project folder
  - write_file only writes text, audio, image and archive files are refused
  - an existing file is only replaced with the overwrite flag
  - text_to_speech writes mp3, ogg or wav
  - job steps pass the paths of their saved files on to the next steps
  - websearch answers are part of the tool results
  - a bash ls of the work folder counts as grounded
  - tools mark themselves as fixable instead of the FIX_TOOLS list, problems keep their tool's name
  - a worker fails when its file tools still fail after the fix rounds
  - tools don't name other tools, the planner and tool setup explain how they work together
  - planner talks about works made of parts instead of audiobooks
  - agent jobs run up to 8 h, tasks and companion passes up to 90 min, job llm calls up to 30 min
  - tts timeout by priority: 4 min for chat, background requests wait as long as their job
  - tts node queues speech requests: chat first, requests of gone clients are skipped, a full queue answers busy and background requests retry
  - improved text_to_speech laya question, mandatory threshold 0.75
  - docs: communication.md describes how chat, hub and nodes talk, CONTRIBUTING.md renamed to DEVELOPMENT.md
- #216 added default backstory to character creation
- #211 explorer button in conversations list
- #213 copy path button on files in file explorer
- #210 play button for audio files in contact fs
- #218 added option to override voice for ai tools
- #217 improved tts quality by using longer chungs for agent jobs and caching voice samples

0.28.1
------

- #208 fixing round
  - replies go to the chat session that asked for them, status messages only show in their conversation
  - fixed laya tune.sh
  - fixed old tool results leaking into later replies: a new seed per reply
  - device timezone is the default when the user has none set
  - downloads and tts voices are limited to their owner
  - empty transcripts are removed
  - fixed typos
  - tasks expose their route through getters only
  - removed db compatibility code for old versions
  - new users land on the profile wizard again after their first login
  - a failed tool call no longer stops the following tool rounds
  - current_time and date_calc use the user's time zone when none or "local" is given
  - the profile wizard only saves a time zone the user changed, settings can switch back to the device time zone
  - contact conversations of other users return 404
  - generated images are stored with their real file size
  - improved laya tool questions and thresholds, more laya training data

0.28.0
------

- #192 reduce user profile to minimum
- #207 add user id to logs in hub
- #191 prevent android disconnect when in backgrond
- #206 settled bash vs write_file conflict by introducing share_file and let write file only write to agent fs
- #205 added profile picture for user
- #198 added transcribe app
- #194 improve handling of missing services

0.27.0
------

- #176 ordering tool calls: laya-detected tools one at a time, then one optional request for the rest
  - fetch_url is selected by a url in the message, not by laya
- maps don't try to simulate dark mode anymore. it was too ugly
- #175 the assistant can attach text files: one file as itself, several files of one message as a single zip
- #109 cleanup round after too heavy AI use
- #181 start audio playback while still streaming text answer
- #177 removed scenario cration for faster response to first message
- #162 agents are allowed to use the image generation
- #180 refactored prompts
- #183 expose more companion settings to the ui
- #184 bash tool
- #186 file browser for conversation files
- agents have access to their own sandbox file system to work on projects
- #187 added price finder tool
- preview of text files in chat without downloading
- added tools to tune laya tool detection
- #189 AI can ask actively for tools to use

0.26.0
------

- #156 added code execution tool using llm-sandbox
- #172 auto code fencing
- #173 added copy button to code blocks in chat
- #174 agent protocols for better insight of the work of agents

0.25.0
------

- #125 added polling tool
- #158 refactored companion code to run now as AgentJob
- #165 added persistent companion option to wizzard
- #160 fixed issue with voice id exporting contacts
- #168 save / load compation flag for ocntacts
- #166 ask user for settings after first login
- #159 display maps of addresses in chat when the AI thinks it helps the context

0.24.0
------

- #151 shut off thinking step for thinking models
- #152 introducing agents
- #153 added credits and licenses to chat app
- #154 added wallpaper to login screen
- #7 light and dark mode switch

0.23.0
------

- #146 patching security issues
  - installer: no sudo password handling (ssh keys or ssh/sudo prompt themselves), -p removed, host keys pinned (accept-new)
  - installer: asks for each machine's sudo password once at the start, temporary sudoers rule removed on exit
  - revocable refresh tokens (hashed, rotated, logout and password change revoke), log in once after the update
  - web fetches pinned to the checked address, redirects checked, HUB_FETCH_ALLOW for local pages
  - client config file only readable by its owner
  - create_rueckgrat_user.sh sets up a separate install user (ssh key, passwordless sudo) on all machines, use with install.sh -u
  - README explains which users, sudo rights and ssh keys the installer needs
- #121 fixed display of source URLs. now part of the chat bubble
- #147 nightly maintenance: conversation summaries with vectors to find old conversations by meaning
- #149 improve conversations: supressing made-up facts, sources or shared memories, lasting user facts kept in the context, fewer *actions* and questions
- #150 stability pass
  - image downloads: failed single attempts only logged at debug, one error once all retries gave up
  - image downloads: two downloads of the same file no longer share one .part file (FileNotFoundError on rename)
  - edit profile from the settings goes back to the settings (was the contact list), also after save
  - translate page follows the "Enter sends" setting like the chat (Enter always made a new line)
  - gallery dates shown in local time (were UTC, images from the morning showed the day before)
  - chat mic: if the mic can't start (no audio device) the button goes back to off instead of an unhandled traceback
  - chat input has the keyboard focus on opening a conversation also with "Enter sends" on (flet's focus() missed shift_enter fields)
  - no more flet deprecation warnings: text field and dropdown borders use border=OutlineInputBorder (field_border in theme.py), NoInputBorder instead of InputBorder.NONE
- #18 page navigation with a back stack: back (header, Android, browser) returns to the page you came from, login and contacts start the stack anew
- #148 installer installs all hosts at the same time (copies first, then one log per host in logs/install-<host>.log)

0.22.0
------

- #139 faster replies by optimizing meta job
  - using Laya to detect tool usage where possible
  - improved websearch now using headless browser
  - cach tts data for faster replay
  - improved conversation context now focuses on open questions and decisions
- #140 fixed text bubble selection color
- #136 user can delete individual memories
- #124 added galllery containing all pictures of the user account
- #142 fixed slow load of chat page
- #143 uploading images for profile images
- #111 stay logged in on android until user explicitly loggs out
- #37 persistent companion: plans its own day every night (private calendar), writes first now and then

0.21.1
------

- #137 audio recording unpause after speech playback

0.21.0
------

- #129 adding default assistant and more image styles
- #12 save and search memories per contact using fastembed
- #135 bruished up tool definitions
- #122 added notifications for incomming messages and images

0.20.0
------

- #53 contact images use the contact's current profile image as face reference (IP-Adapter FaceID PlusV2, sdxl)
- #108 added voice samples
- #100 allow user to change email and password
- #110 cleanup chat ui
- #113 ability to talk over ai and interrupt it's processing
- tts now in chunks to improve latency
- #112 buffer stt in chat client to manage disconnects mid speach
- #115 added translator tool
- #116 added save and share buttons to image widget
- #117 added image tool
- #119 fixed apk build version
- #126 fixed mic not recording during locked screen on android
- #128 improved integration of nsfw image gen

0.19.0
------

- #72 added option to build chat apk using the install.sh script
- #103 fixed cert issue
- #102 seperating user name (login) from user character name
- #104 using multilingual chatterbox now by default
- #106 hardenig image generation. trying to prevent double generation
- #105 async image gen
- #38 deleting a conversation or contact removes related images from the hub and the client cache

0.18.0
------

- #84 auto install of models on demand for stt, tts and image gen
- #15 added conversion tool
- #59 tool index as first step to nested tooling
  - new tools: calculator, current time, date calc, wikipedia, weather, url fetcher
- install.sh and dev.sh improvements
- fixed issue with hw detection durign install
- added missing image style in character edit form
- diffuser dependency was missing on tts only nodes
- fixed truncated prompt issue during image generation
- #94 improved hub management
- #95 added cloudflare tunnel option to installer
- #96 hide users from other users in invite mode
- #98 added default users selection during install

0.17.0
------

- #90 fixed character images not showing in web mode (flet run --web)
- #91 added invite based signup
- #33 ports are now configureable for hub, node and llama.cpp
- #92 adding more default voices
- #93 auto regen missing images

0.16.0
------

- #75 moving faster whisper from hub to node
- #87 using android back button
- #66 storing image gen prompt when generating images for later use
- #46 added mute button to chat
- #89 fixed issue with websearch
- #88 animate mute button when generating tts
- #69 improve robustness of chat stream

0.15.0
------

- #11 text to speech moved from client side piper to chatterbox running as a node service
- #81 animation in ui when speaking user detected
- #82 fixed speech playback on android, wav is played in app with flet-audio instead of aplay
  - speech runs in page.run_thread so the player connects to the page, player released after playback, added flet-audio 1.0.4 dependency
- #80 allow user to upload voice samples for characters
- #62 simplified character generation ui and backend
- #83 improved character editing

0.14.1
------

- #68 fixed colored emojies

0.14.0
------

- #76 configurable models path (during installation)
- #44 made log level configurable for client
  - allows to change log level across the whole system at runtime see /log-level/{level}
- #78 more flexible llama config per model in registry.json
  - faster reinstalls
- #73 hub and nodes can start in any order and reconnect automatically after a connection loss

0.13.0
------

- #70 loading faster whisper from disk instead of downloading it each start of hub
- #64 removed chat via docker support
- #74 made hub able to install models without being a node

0.12.0
------

- #55 switchoing from PySide to flutter for better mobile support

0.11.4
------

- #60 moved model download out of ui process to prevent hang

0.11.3
------

- #61 fixed crash in TTS

0.11.2
------

- #58 fixed health check timout issue

0.11.1
------

- #57 fixed wrong path when calling TTS and added missing piper model

0.11.0
------

- #52 cleanup model registry
- #10 added speech to text using silero_vad and faster_whisper

0.10.0
------

- #36 replaced ComfyUI with directly using diffusers (see ImageGen)
- #49 fixed issues when running on different hardware. generally amd and nvidia are supported. Intel is not since I don't have intel GPUs
- #50 replaced .env.example with code writing .env directly
- #54 fixed issue where we run out of vram during image generation

0.9.1
-----

- #42 fixed speech playback in standalone chat

0.9.0
-----

- #40 improving installer
  - cleaned up issue with Removing previous Rueckgrat installation during installation
- #25 streaming for finalized answer

0.8.0
-----

- #32 largely rewritten the installer. now allows multi host installation
- #31 fixed audio

0.7.1
-----

- fixed some issues with the installer

0.7.0
-----

- #73 improving installer
- #5 improving installer some more
- #75 docker for chat
  - known issues: autostart fails, no audio output
- #72 fixed bug where file open dialog oppened twice

0.6.1
-----

- #26 improving installation

0.6.0
-----

- #57 added sync download for DownloadQueue
- #56 improved model download
- #49 replace llama.cpp service with docker model runner
- #62 rethinking tools, skills and jobs
- #6  added websearch tool
- fixed issue with loading animation in Image class
- #42 added status/progress updates to ui
- #65 prompt user for server config on first startup
- made chat client run on windows

0.5.0
-----

- #43 introducing user profile data
- #48 added simple progress page after contact gen
- #31 refactored endpoints
- #55 fixed download logic after endpoints change
- #58 auto remove formatting when pasting text
- added handling of thinking responses

0.4.1
-----

- #25 fixed misshanling of incomming messages

0.4.0
-----

- #38 generate new context for each new conversation
- #32 improved resource handling
- removed DEV_MODE again
- #17 working on discovery and decided to stick with simple config file
- #22 added image overlay
- #41 improve context update for better consistency, each new conversation begins with a randomized context
- #24 added character creation wizzard
- #39 refactor download handling and added image cache clean up worker

0.3.0
-----

- #35 added DEV_MODE. Set to mockup for easier development
- #36 added RueckgratConfig for certralized config handling
- #37 added code workspace
- #5  added settings menu for client
- #28 improved some of the existing contact templates
- added script to deploy docker image to remote location
- some refactor across the board
- some improvements to image generation prompts

0.2.0
-----

- #3 image generation embedded in conversation
- #13 added common module to share code amongst applications
- #8 introduction of nested jobs processing user requests
- improved context generation to reduce size (- #1)
- #19 reduced complexity in text classification
- improved promts for image, text and and context generation
- improved handling of image downloads
- improved bubbles layout for different aspect ratios of images
- added seed to llama.cpp interface
