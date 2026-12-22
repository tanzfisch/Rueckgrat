# rueckgrat-agent

Standalone **C++20** per-host daemon for installing and managing Rückgrat nodes without SSH push.

## Architecture

Each class lives in its own `.h` / `.cpp` file pair under `src/`:

- `AgentState` — thread-safe persistent JSON state (`state.json`, atomic write + `0600` permissions)
- `NodeIdentity` — first-boot ECDSA P-256 keypair + self-signed X.509 certificate (`node.key` `0600`, `node.crt`) and SHA-256 fingerprint (`node_id`)
- `CommandRunner` — `fork`/`execvp` process runner (no shell invocation), injectable for unit tests
- `HardwareProbe` — CPU cores, `/proc/meminfo` RAM, `statvfs` disk, `nvidia-smi` GPU/VRAM and driver CUDA version probe, and AMD GPUs from `/sys/class/drm`
- `LanDiscovery` — UDP multicast (`239.255.77.88:47788`) beacon broadcaster and peer table with TTL expiry
- `PairingManager` — 6-digit pairing code generation, constant-time verification, Hub/Worker state transitions
- `StackManager` — atomic `compose.yml` / `.env` / config staging, `stack.prev/` backup, `docker compose up -d --build --remove-orphans` (images are always built locally, nothing is pulled), and automatic rollback on failure. A stack can name its Rückgrat source via `sourceUrl`: an `http(s)` `.tar.gz` URL (downloaded, optionally checked against `sourceSha256`, extracted with `tar --strip-components=1` into `<data_dir>/src/<revision>/`) or a local checkout path. Either way `RUECKGRAT_SRC_DIR` is written to the stack's `.env`, and the compose file points its `build.context` and source mounts at `${RUECKGRAT_SRC_DIR}`. When `docker compose up -d --build` fails, the error includes the last ~2000 characters of its output.
- `SelfUpdater` — OpenSSL SHA-256 verification, atomic binary swap with `.bak` backup, and `systemd` restart
- `HubClient` — outbound HTTPS heartbeat client with pinned TLS certificate fingerprint verification; parses optional `source_url` / `source_sha256` in `desired_stack`
- `HttpServer` — embedded HTTPS server serving the minimal unpaired bootstrap page (`/`), `/api/info`, `/api/peers`, `/api/bootstrap/hub`, `/api/pair`, and `302` redirect to the Hub once paired
- `Agent` — top-level daemon lifecycle and heartbeat loop

## Dependencies

- C++20 compiler (GCC 14+ or Clang 18+)
- CMake 3.20+
- OpenSSL (`libssl-dev`)
- `nlohmann/json` v3.11.3 and `cpp-httplib` v0.18.3 (uses system packages if installed, otherwise fetched automatically via CMake `FetchContent`)

## Build & Test

```bash
cd rueckgrat/agent
cmake -S . -B build -G Ninja
cmake --build build
ctest --test-dir build --output-on-failure
```

## Usage

```bash
./build/rueckgrat-agent --data-dir /tmp/rg-agent --port 8443
```

To install as a `systemd` service on a host, install the prebuilt agent from the latest [GitHub release](https://github.com/tanzfisch/Rueckgrat/releases):

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/install.sh | sudo bash
```

The installer downloads the prebuilt `rueckgrat-agent-linux-<arch>` binary for the machine's CPU (`x86_64` or `aarch64`) and its `.sha256` file from the latest release, checks the checksum and installs the binary to `/usr/local/bin/rueckgrat-agent`.

`install.sh` chooses the binary in this order:

1. `RUECKGRAT_AGENT_URL=<url>`: download from that address, checked against `RUECKGRAT_AGENT_SHA256=<hash>` when given.
2. A local `build/rueckgrat-agent` next to `install.sh` (when run from a checkout, e.g. `sudo ./install.sh` after building from source).
3. Otherwise the GitHub release: the latest one, or the tag in `RUECKGRAT_AGENT_TAG=<tag>` (e.g. `v0.51.0`), from the repository `RUECKGRAT_REPO=<owner>/<repo>` (default `tanzfisch/Rueckgrat`).

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/install.sh | sudo RUECKGRAT_AGENT_TAG=v0.51.0 bash
```

`RUECKGRAT_AGENT_PORT=<port>` changes the port the agent serves HTTPS on (default `8443`).

## Starting a Hub

Rückgrat keeps one `node` container per host and builds its images locally from a Rückgrat source tree; there are no prebuilt Hub/Node images.

While the node is `unpaired`, open `https://<host>:8443` and use **Start a new Hub here**:

- **Cluster name**: e.g. `production`.
- **Source**: pre-filled with `https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz`. A GitHub tarball URL or a local checkout path such as `/home/<user>/dev/Rueckgrat` both work.

The agent prepares the source, writes a local-build Hub `compose.yml` (build context `${RUECKGRAT_SRC_DIR}/rueckgrat/hub`, with the `characters`, `changelog.md` and `client_common` mounts from `rueckgrat/compose.yml`) plus a minimal `config/infrastructure.json` into `<data_dir>/stack/`, and runs `docker compose up -d --build --remove-orphans`. If it fails, the page shows the error and the compose output.

The bootstrap stack also starts Caddy in front of the Hub: the Hub serves plain HTTP on port 14223, Caddy serves HTTPS on port 443 (HTTP on port 80) with a self-signed certificate. `SIGNUP_MODE` is `invite`; while the Hub has no users, its Hub Management sign-in screen creates the first admin account.

Other machines join from their own bootstrap page: it shows a 6-digit pairing code and the Hubs found on the LAN. On the Hub's Cluster page (`/cluster`) the machine shows up under **Add / Discovered Nodes** (or add it with **Probe host**); enter the code and click **Approve & Pair**. Services and models are chosen in **Cluster Setup** and deployed with **Apply & Deploy**. For NVIDIA nodes the Hub picks the PyTorch CUDA build (`TORCH_CUDA_INDEX`) from the driver CUDA version the agent reports, `cu128` when unknown.

## Uninstall

Remove the agent and the Rückgrat containers it deployed:

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/uninstall.sh | sudo bash
```

By default this keeps the data volumes (Hub DB, Caddy certs, files, contact backups) and the downloaded models (`/var/lib/Rueckgrat/models`, or the models directory set in **Cluster Setup**), so a later install can reuse them. Docker itself stays installed.

To also delete them, set `RUECKGRAT_PURGE_VOLUMES=true` (data volumes, locally built images and contact backups), `RUECKGRAT_PURGE_MODELS=true` (downloaded models) or `RUECKGRAT_PURGE_ALL=true` (both):

```bash
curl -fsSL https://raw.githubusercontent.com/tanzfisch/Rueckgrat/master/rueckgrat/agent/uninstall.sh | sudo RUECKGRAT_PURGE_ALL=true bash
```

From a checkout, run `sudo ./uninstall.sh` in `rueckgrat/agent` with the flags `--purge-volumes`, `--purge-models` or `--purge-all`; the piped script takes the same flags with `| sudo bash -s -- --purge-all`. `--dry-run` (or `RUECKGRAT_DRY_RUN=true`) only shows what would be removed and can run without root.
