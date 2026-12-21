"""#278 install.sh's gum screens and the helpers both setups share. install.sh is sourced (main does not run),
nothing is installed, no terminal: gum is never started, its download is faked with a curl on PATH"""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "rueckgrat" / "node" / "data" / "registry.json"


def _bash(script: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """runs script after sourcing install.sh, like main would after its option parsing"""
    prelude = f'source ./install.sh\nREGISTRY_JSON="{REGISTRY}"\nCONFIG_FILE="" YES=false PLAIN=false GUM="" LAN_ADDRS=() LAN_NAMES=()\n'
    return subprocess.run(["bash", "-c", prelude + script], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL)


def _fake_curl(tmp_path: Path, body: str) -> dict:
    """a curl on PATH that runs body instead of downloading"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text("#!/bin/bash\n" + body + "\n")
    curl.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}", "XDG_CACHE_HOME": str(tmp_path / "cache")}


@pytest.mark.parametrize("cpu, arch", [("x86_64", "x86_64"), ("amd64", "x86_64"), ("aarch64", "arm64"), ("arm64", "arm64")])
def test_gum_asset_is_the_pinned_release_of_the_cpu(cpu, arch):
    result = _bash(f'gum_asset {cpu}; echo "$GUM_VERSION"; echo "$GUM_SHA256_X86_64 $GUM_SHA256_ARM64"')
    lines = result.stdout.split("\n")
    asset, sha = lines[0].split()
    version, shas = lines[1], lines[2].split()
    assert asset == f"gum_{version}_Linux_{arch}.tar.gz"
    assert len(sha) == 64 and sha in shas


def test_gum_asset_fails_for_a_cpu_without_a_release():
    assert _bash("gum_asset riscv64").returncode == 1


def test_gum_fetch_uses_the_cached_copy_without_downloading(tmp_path):
    env = _fake_curl(tmp_path, "exit 7")
    result = _bash('d="$XDG_CACHE_HOME/rueckgrat/gum-$GUM_VERSION"; mkdir -p "$d"; printf "#!/bin/sh\\n" > "$d/gum"; chmod +x "$d/gum"\n'
                   'gum_fetch', env)
    assert result.returncode == 0
    assert result.stdout.strip().endswith("/gum") and "cache/rueckgrat/gum-" in result.stdout


def test_gum_fetch_offline_fails_and_leaves_nothing(tmp_path):
    env = _fake_curl(tmp_path, "exit 6")    # curl: could not resolve host
    result = _bash('out=$(gum_fetch) || echo "failed [$out]"', env)     # like ui_init calls it
    assert result.stdout == "failed []\n"
    assert not any((tmp_path / "cache").rglob("gum*"))


def test_gum_fetch_refuses_a_download_with_the_wrong_checksum(tmp_path):
    # writes something else to the -o file, like a tampered or truncated download
    env = _fake_curl(tmp_path, 'while [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && echo bad > "$2"; shift; done')
    result = _bash('out=$(gum_fetch) || echo "failed [$out]"', env)
    assert result.stdout == "failed []\n"
    assert not any((tmp_path / "cache").rglob("gum*"))


GUM = str(Path.home() / ".cache" / "rueckgrat" / "gum-2.0.2" / "gum")


def test_ui_init_styles_with_gum_in_every_mode_but_uses_the_screens_only_on_a_terminal():
    # stdout is a pipe here: gum for the style, no gum screens, also with -y and -c
    for setting in ["YES=true", "CONFIG_FILE=my.json", ":"]:
        result = _bash(f'{setting}\ngum_fetch() {{ echo "$HOME/.cache/rueckgrat/gum-2.0.2/gum"; }}\nui_init\necho "gum=[$GUM] ui=[$GUM_UI]"')
        assert f"gum=[{GUM}] ui=[false]" in result.stdout, result.stderr
    plain = _bash('PLAIN=true\ngum_fetch() { echo FETCHED; }\nui_init\necho "gum=[$GUM] ui=[$GUM_UI]"')
    assert "FETCHED" not in plain.stdout and "gum=[] ui=[false]" in plain.stdout


def test_echo_is_styled_with_gum_only_on_the_installers_own_stdout():
    gum = "export CLICOLOR_FORCE=1\nGUM=" + str(Path.home() / ".cache" / "rueckgrat" / "gum-2.0.2" / "gum") + '\n'
    result = _bash(gum + 'echo "✅ done"\nx=$(echo "✅ captured")\necho "[$x]"\necho "✅ piped" | cat')
    lines = result.stdout.split("\n")
    assert lines[0].strip() == "✅ done", result.stdout
    assert lines[1] == "  [✅ captured]" and lines[2] == "✅ piped"
    plain = _bash('echo "✅ done"')
    assert plain.stdout == "✅ done\n"


def test_a_host_goes_through_the_shared_config_writer_unchanged():
    host = {
        "addr": "192.168.2.39", "models_dir": "/data/models",
        "node": {"port": 7400, "services": [
            {"type": "text_to_text", "port": 8090, "model": "Qwen3-4B-Instruct-2507-Q4_K_M",
             "max_context": 8192, "gpu_layers": 20, "flash_attn": "off", "temp": 0.5, "n_parallel": 3, "extra_args": "--foo"},
            {"type": "text_to_instruct", "port": 8081, "model": "Qwen3-4B-Instruct-2507-Q4_K_M",
             "max_context": 16384, "gpu_layers": -1, "flash_attn": "on", "temp": 0, "n_parallel": 2, "extra_args": "-x"},
            {"type": "text_to_image"},
            {"type": "text_to_speech", "model": "chatterbox"},
            {"type": "speech_to_text", "workers": 2},
            {"type": "text_to_embedding"},
            {"type": "text_to_decision"},
            {"type": "camera_relay"}]},
        "hub": {"port": 14300, "signup_mode": "open",
                "maintenance": {"start": "01:00", "end": "04:00", "batch": 5, "interval": 0, "small_batch": 1},
                "tasks": {"max": 3, "min_interval": 30},
                "file_share": {"kind": "smb", "exclude": ".venv,node_modules", "port": 1445},
                "secret_key": "k" * 40, "nomad_url": "http://192.168.2.5:8080"},
        "chat": {},
        "surveillance": {"hub_host": "rueckgrat.hub", "hub_port": 443},
    }
    result = _bash(f"parse_host_config '{json.dumps(host)}'\nhost_json_from_selection 192.168.2.39")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == host


def test_a_new_host_starts_with_nothing_selected():
    show = 'echo "$INSTALL_HUB $INSTALL_NODE $INSTALL_CHAT $INSTALL_SURVEILLANCE $INSTALL_LLAMA $INSTALL_INSTRUCT $INSTALL_CAMERAS"'
    first = _bash(f"UI_PLAN_JSON='[]'\nui_load_host 10.0.0.1\n{show}")
    assert first.stdout.split() == ["false", "false", "false", "false", "false", "false", "false"], first.stderr
    # back to a host of the plan: its answers
    again = _bash(f"""UI_PLAN_JSON='[{{"addr":"10.0.0.1","hub":{{"port":1}}}}]'\nui_load_host 10.0.0.1\n{show}""")
    assert again.stdout.split()[:3] == ["true", "false", "false"]


def test_the_hugging_face_token_is_saved_top_level_next_to_cloudflare_and_users(tmp_path):
    (tmp_path / "rueckgrat" / "config").mkdir(parents=True)
    hosts = '[{"addr":"10.0.0.1","node":{"port":1,"services":[]}}]'
    write = f'WORKING_DIR="{tmp_path}" HOSTS_JSON=\'{hosts}\' CLOUDFLARE_JSON=\'{{"enabled": false}}\' USERS_JSON=\'[]\' CHAT_APK=false GUM=x\n'
    config = tmp_path / "rueckgrat" / "config" / "infrastructure.json"
    result = _bash(write + 'HF_TOKEN=hf_abc\nwrite_plan_config')
    assert result.returncode == 0, result.stderr
    saved = json.loads(config.read_text())
    assert list(saved) == ["hosts", "cloudflare", "users", "hf_token", "chat_apk"]
    assert saved["hf_token"] == "hf_abc" and "hf_token" not in saved["hosts"][0]["node"]
    _bash(write + 'HF_TOKEN=""\nwrite_plan_config')
    assert "hf_token" not in json.loads(config.read_text())


def test_the_hugging_face_token_is_read_top_level_or_from_an_old_config():
    top = '{"hosts":[{"node":{"hf_token":"hf_old"}}],"hf_token":"hf_new"}'
    old = '{"hosts":[{"node":{}},{"node":{"hf_token":"hf_old"}}]}'
    result = _bash(f"config_hf_token '{top}'\nconfig_hf_token '{old}'\nconfig_hf_token '{{\"hosts\":[]}}'\n"
                   "config_hf_token '{\"node\":{\"hf_token\":\"hf_host\"}}'")
    assert result.stdout.split() == ["hf_new", "hf_old", "hf_host"], result.stderr


def test_the_plain_setup_asks_for_the_hugging_face_token_once_after_the_hosts():
    llm = '[{"addr":"10.0.0.1","node":{"services":[{"type":"text_to_text"}]}},{"addr":"10.0.0.2","node":{"services":[{"type":"text_to_text"}]}}]'
    ask = 'read_tty_s() { echo asked; REPLY=hf_xyz; }\n'
    result = _bash(f"HOSTS_JSON='{llm}'\n{ask}select_hf_token\necho \"[$HF_TOKEN]\"")
    assert result.stdout.count("asked") == 1 and result.stdout.strip().endswith("[hf_xyz]"), result.stderr
    none = _bash(f'HOSTS_JSON=\'[{{"addr":"10.0.0.1","node":{{"services":[]}}}}]\'\n{ask}select_hf_token\necho "[$HF_TOKEN]"')
    assert "asked" not in none.stdout and none.stdout.strip() == "[]", none.stderr


def test_ui_fill_defaults_fills_only_the_empty_settings():
    result = _bash('HUB_PORT=1 NODE_PORT="" HUB_SECRET_KEY=""\nui_fill_defaults\necho "$HUB_PORT $NODE_PORT §{#HUB_SECRET_KEY}"'.replace("§", "$"))
    assert result.stdout.split() == ["1", "7346", "64"]


def test_cloudflare_needs_a_hub_an_address_and_a_token():
    hosts = json.dumps([{"addr": "10.0.0.1"}, {"addr": "10.0.0.2", "hub": {"port": 14300}}])
    on = json.loads(_bash(f"cloudflare_json '{hosts}' 10.0.0.9 tok").stdout)
    assert on == {"enabled": True, "addr": "10.0.0.9", "hub_addr": "10.0.0.2", "hub_port": 14300, "token": "tok"}
    assert json.loads(_bash(f"cloudflare_json '{hosts}' 10.0.0.9 ''").stdout) == {"enabled": False}
    assert json.loads(_bash("cloudflare_json '[{\"addr\":\"10.0.0.1\"}]' 10.0.0.9 tok").stdout) == {"enabled": False}


def test_typed_answers_are_cleaned_the_same_way_in_both_setups():
    result = _bash("nomad_base_url ' 192.168.2.5:8080/home '; nomad_base_url ''; names_list ' .venv , node_modules ,'\n"
                   "users_add '[]' martin ''")
    lines = result.stdout.split("\n")
    assert lines[0] == "http://192.168.2.5:8080"
    assert lines[1] == ".venv,node_modules"
    assert json.loads(lines[2]) == [{"name": "martin", "email": None}]


def test_the_confirm_of_a_plan_from_a_config_offers_install_or_cancel():
    stub = 'GUM="$HOME/.cache/rueckgrat/gum-2.0.2/gum"\nui_summary() { :; }\nui_gum() { echo "choices: ${*:4}" >&2; return 1; }\n'    # esc
    from_config = _bash(stub + 'CONFIG_ARG=sample.json\nui_confirm')
    assert "choices: Install Cancel" in from_config.stderr and "Aborted by user" in from_config.stdout
    screens = _bash(stub + 'CONFIG_ARG=\nui_gum() { echo "choices: ${*:4}" >&2; echo Cancel; }\nui_confirm')
    assert "choices: Install Back Cancel" in screens.stderr


def test_the_plain_confirm_with_yes_does_not_ask(tmp_path):
    config = tmp_path / "sample.json"
    config.write_text(json.dumps({"hosts": [{"addr": "10.0.0.1", "chat": {}}], "cloudflare": {"enabled": False}, "users": []}))
    result = _bash(f'CONFIG_FILE="{config}" YES=true\nconfirm_install_configuration')    # read_tty reads /dev/tty, so asking would fail here
    assert result.returncode == 0 and "Installation plan:" in result.stdout, result.stderr


# the SMB port check: the LAN scan records the listening ports, the setup asks when the hub's smb port is held
SMB_STUB = '''
LAN_ADDRS=(10.0.0.5) LAN_LISTEN=("22:,445:smbd")
SETUP_HOST=10.0.0.5
answers=()
next_answer() { REPLY="${answers[0]}"; answers=("${answers[@]:1}"); }
read_tty() { next_answer; echo "[asked] $1-> $REPLY"; }
read_setting() { next_answer; REPLY="${REPLY:-$2}"; echo "[asked] $1 [$2]-> $REPLY"; }
service_hint() { :; }
'''


def _share(answers: list[str], yes: bool = False) -> subprocess.CompletedProcess:
    given = " ".join(f'"{a}"' for a in answers)
    return _bash(SMB_STUB + f'YES={str(yes).lower()}\nanswers=({given})\nselect_file_share\n'
                 'echo "result: $HUB_FILE_SHARE ${HUB_SMB_PORT}"')


def test_the_scan_label_names_what_holds_port_445_unless_it_is_rueckgrats_own_smb():
    labels = _bash('LAN_ADDRS=(10.0.0.5 10.0.0.6 10.0.0.7) LAN_NAMES=(a b c) LAN_SUDO=(yes yes yes) LAN_INSTALLED=(no no no)\n'
                   'LAN_LISTEN=("22:,445:" "22:,445:rueckgrat_smb" "22:,445:smbd")\n'
                   'lan_host_label 0; lan_host_label 1; lan_host_label 2')
    first, own, smbd = labels.stdout.splitlines()
    assert "⚠️ port 445 in use by another program" in first
    assert "445" not in own
    assert "⚠️ port 445 in use by smbd" in smbd


def test_the_plain_share_question_stops_by_default_when_the_smb_port_is_held():
    result = _share(["smb", "", "445", ""])
    assert "SMB port 445 on 10.0.0.5 is already used by smbd" in result.stdout
    assert "installation stopped" in result.stdout and "result:" not in result.stdout


def test_the_plain_share_question_lets_another_port_or_continuing_anyway():
    other = _share(["smb", "", "445", "c", "smb", "", "1445"])
    assert other.stdout.rstrip().endswith("result: smb 1445"), other.stdout
    anyway = _share(["smb", "", "445", "y"])
    assert anyway.stdout.rstrip().endswith("result: smb 445"), anyway.stdout


def test_the_plain_share_question_with_yes_stops_when_the_smb_port_is_held():
    result = _share(["smb", "", "445"], yes=True)
    assert result.returncode == 1 and "-y does not continue" in result.stdout


def test_a_config_plan_is_checked_before_deploy_unless_the_setup_continued_anyway(tmp_path):
    config = tmp_path / "plan.json"
    config.write_text(json.dumps({"hosts": [{"addr": "10.0.0.5", "hub": {"file_share": {"kind": "smb"}}}]}))
    stopped = _bash(SMB_STUB + f'CONFIG_FILE="{config}" YES=true\ncheck_smb_conflicts\necho deployed')
    assert stopped.returncode == 1 and "deployed" not in stopped.stdout and "used by smbd" in stopped.stdout
    accepted = _bash(SMB_STUB + f'CONFIG_FILE="{config}" YES=true\nSMB_CONFLICT_OK[10.0.0.5:445]=1\ncheck_smb_conflicts\necho deployed')
    assert accepted.returncode == 0 and "deployed" in accepted.stdout
    own = _bash(SMB_STUB + f'CONFIG_FILE="{config}" YES=true\nLAN_LISTEN=("22:,445:rueckgrat_smb")\ncheck_smb_conflicts\necho deployed')
    assert own.returncode == 0 and "deployed" in own.stdout

def test_info_line_wraps_a_long_value_under_the_value_column():
    gpu = "Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XT/7900 XTX/7900 GRE/7900M] (rev c8)"
    narrow = _bash(f'COLUMNS=80\ninfo_line "GPU            {gpu}"\ninfo_line GPU "{gpu}"', {"COLUMNS": "80"})
    lines = narrow.stdout.splitlines()
    assert lines == ["GPU            Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900",
                     "               XT/7900 XTX/7900 GRE/7900M] (rev c8)"] * 2, narrow.stdout
    wide = _bash(f'COLUMNS=140\ninfo_line "GPU            {gpu}"', {"COLUMNS": "140"})
    assert wide.stdout == f"GPU            {gpu}\n", wide.stdout
    short = _bash('info_line "Host           devbox"\ninfo_line "   compose     -f compose.yml"')
    assert short.stdout == "Host           devbox\n   compose     -f compose.yml\n", short.stdout


@pytest.mark.parametrize("plan, local_config, expected", [
    ({"hosts": [{"addr": "10.0.0.5", "node": {}}, {"addr": "10.0.0.7", "hub": {}}]}, "", "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1,IP:10.0.0.7"),
    ({"hosts": [{"addr": "hub.example", "hub": {}}]}, "", "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1,DNS:hub.example"),
    ({"hosts": [{"addr": "127.0.0.1", "hub": {}}]}, "", "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1"),
    ({"hosts": [{"addr": "10.0.0.5", "node": {}}]}, "", "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1"),
    (None, '{"addr": "10.0.0.9", "hub": {}}', "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1,IP:10.0.0.9"),
])
def test_the_caddy_certificate_names_the_hub_of_the_plan(tmp_path, plan, local_config, expected):
    config = tmp_path / "plan.json"
    if plan is not None:
        config.write_text(json.dumps(plan))
    result = _bash(f'CONFIG_FILE="{config}" LOCAL_CONFIG=\'{local_config}\' HOST_CONFIG=""\ncaddy_cert_san')
    assert result.stdout.strip() == expected, result.stderr
    assert "192.168.2.39" not in result.stdout


def _main_with_stubs(failed: bool) -> str:
    """main's flow after the option parsing, every step that installs or asks replaced by a stub"""
    rc = 1 if failed else 0
    stubs = " ".join(f"{name}() {{ :; }};" for name in [
        "get_info", "ui_init", "get_sudo_user", "setup_repository", "setup", "confirm_install_configuration",
        "gen_caddy_cert", "sudo_prepare_hosts", "check_smb_conflicts", "deploy_cloudflare_node", "build_chat_apk",
        "print_header", "print_section", "ui_banner"])
    return (stubs + f" deploy_on_hosts() {{ return {rc}; }}; jq() {{ :; }}; "
            "command() { [[ \"$2\" == jq ]] || builtin command \"$@\"; }; main --plain")


def test_the_install_ends_with_an_error_when_a_host_failed():
    failed = _bash(_main_with_stubs(True))
    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "not every host was installed" in failed.stdout and "All done" not in failed.stdout


def test_the_install_says_all_done_when_every_host_was_installed():
    ok = _bash(_main_with_stubs(False))
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "All done" in ok.stdout


# ---- the info block's mainboard, RAM and GPUs with their VRAM ----

def _fake_bin(tmp_path: Path, tools: dict[str, str]) -> dict:
    """tools on PATH that print the given output instead of asking the hardware"""
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in tools.items():
        tool = bin_dir / name
        tool.write_text("#!/bin/bash\n" + body + "\n")
        tool.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _dmi(tmp_path: Path, vendor: str | None, name: str | None) -> Path:
    dmi = tmp_path / "dmi"
    dmi.mkdir(exist_ok=True)
    if vendor is not None:
        (dmi / "board_vendor").write_text(vendor + "\n")
    if name is not None:
        (dmi / "board_name").write_text(name + "\n")
    return dmi


@pytest.mark.parametrize("vendor, name, expected", [
    ("ASRock", "Z590 Extreme WiFi 6E", "ASRock Z590 Extreme WiFi 6E"),
    ("ASUSTeK COMPUTER INC.", "ASUSTeK COMPUTER INC. PRIME B650", "ASUSTeK COMPUTER INC. PRIME B650"),
    ("Gigabyte Technology Co., Ltd.", "Default string", "Gigabyte Technology Co., Ltd."),
    ("To be filled by O.E.M.", "To Be Filled By O.E.M.", "--"),
    (None, None, "--"),
    ("", "X570", "X570"),
])
def test_the_mainboard_is_vendor_and_board_name_without_placeholders(tmp_path, vendor, name, expected):
    dmi = _dmi(tmp_path, vendor, name)
    result = _bash(f'DMI_ID_DIR="{dmi}"\ndetect_mainboard\necho "[$MAINBOARD_INFO]"')
    assert result.stdout == f"[{expected}]\n", result.stdout + result.stderr


@pytest.mark.parametrize("kb, expected", [
    (131776188, "125.7"),    # .39: lsmem says 130 GiB online, MemTotal is 125.7 GiB
    (16305432, "15.6"),
    (16777216, "16"),
])
def test_the_ram_is_memtotal_in_gib(tmp_path, kb, expected):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(f"MemTotal:       {kb} kB\nMemFree: 1 kB\n")
    # lsmem's online memory is not used, even when it is there
    env = _fake_bin(tmp_path, {"lsmem": "echo 'Total online memory:                139586437120'"})
    result = _bash(f'MEMINFO="{meminfo}"\ndetect_ram\necho "$RAM_KB|$RAM_GIB|$RAM_INFO"', env)
    assert result.stdout == f"{kb}|{expected}|{expected} GiB\n", result.stdout + result.stderr


def test_the_ram_is_unknown_without_meminfo(tmp_path):
    missing = _bash(f'MEMINFO="{tmp_path}/none"\ndetect_ram\necho "$RAM_KB|$RAM_GIB|$RAM_INFO"')
    assert missing.stdout == "||--\n", missing.stdout + missing.stderr


LSPCI_TWO_GPUS = """cat <<'EOF'
0000:01:00.0 VGA compatible controller: NVIDIA Corporation GA102 [GeForce RTX 3090] (rev a1)
0000:03:00.0 VGA compatible controller: Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XTX] (rev c8)
0000:00:1f.3 Audio device: Intel Corporation something
EOF"""


def _pci_vram(tmp_path: Path, addr: str, size: int) -> Path:
    devices = tmp_path / "pci"
    (devices / addr).mkdir(parents=True, exist_ok=True)
    (devices / addr / "mem_info_vram_total").write_text(f"{size}\n")
    return devices


def test_every_gpu_is_listed_with_its_own_vram(tmp_path):
    devices = _pci_vram(tmp_path, "0000:03:00.0", 25753026560)
    env = _fake_bin(tmp_path, {
        "lspci": LSPCI_TWO_GPUS,
        "nvidia-smi": "echo '00000000:01:00.0, 24576'",
    })
    result = _bash(f'PCI_DEVICES_DIR="{devices}"\ndetect_gpus\ndeclare -p GPUS GPU_VRAM_BYTES GPU_VRAM_GB GPU_INFO', env)
    assert 'GPUS=([0]="NVIDIA Corporation GA102 [GeForce RTX 3090] (rev a1)" [1]="Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XTX] (rev c8)")' in result.stdout, result.stdout + result.stderr
    assert 'GPU_VRAM_BYTES=([0]="25769803776" [1]="25753026560")' in result.stdout, result.stdout
    assert 'GPU_VRAM_GB=([0]="24" [1]="24")' in result.stdout, result.stdout
    assert 'GPU_INFO="NVIDIA Corporation GA102 [GeForce RTX 3090] (rev a1) Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XTX] (rev c8)"' in result.stdout


def test_a_gpu_without_known_vram_is_listed_without_it(tmp_path):
    env = _fake_bin(tmp_path, {
        "lspci": "echo '0000:00:02.0 VGA compatible controller: Intel Corporation UHD Graphics 630'",
        "nvidia-smi": "exit 1",
    })
    result = _bash(f'PCI_DEVICES_DIR="{tmp_path}/pci"\ndetect_gpus\ndeclare -p GPUS GPU_VRAM_GB\nget_info\nprint_info_block', env)
    assert 'GPU_VRAM_GB=([0]="")' in result.stdout, result.stdout + result.stderr
    assert "GPU            Intel Corporation UHD Graphics 630\n" in result.stdout, result.stdout


def test_no_gpu_is_still_none_detected(tmp_path):
    env = _fake_bin(tmp_path, {"lspci": "exit 1"})
    result = _bash("detect_gpus\necho \"$GPU_INFO ${#GPUS[@]}\"\nget_info\nprint_info_block", env)
    assert result.stdout.startswith("None detected 0\n"), result.stdout + result.stderr
    assert "GPU            None detected\n" in result.stdout


def test_the_info_block_shows_mainboard_ram_and_each_gpu_with_its_vram(tmp_path):
    devices = _pci_vram(tmp_path, "0000:03:00.0", 25753026560)
    env = _fake_bin(tmp_path, {"lspci": LSPCI_TWO_GPUS, "nvidia-smi": "echo '00000000:01:00.0, 24576'"})
    result = _bash(f'PCI_DEVICES_DIR="{devices}"\nCOLUMNS=200\nget_info\ndetect_gpus\nprint_info_block', {**env, "COLUMNS": "200"})
    lines = result.stdout.splitlines()
    assert "Mainboard      ASRock Z590 Extreme WiFi 6E" in lines, result.stdout + result.stderr
    assert any(line.startswith("RAM            ") and line.endswith(" GiB") for line in lines), result.stdout
    gpus = [line for line in lines if line.startswith("GPU            ")]
    assert gpus == ["GPU            NVIDIA Corporation GA102 [GeForce RTX 3090] (rev a1) (24 GB VRAM)",
                    "GPU            Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XTX] (rev c8) (24 GB VRAM)"], result.stdout
    assert lines.index(next(l for l in lines if l.startswith("Mainboard"))) < lines.index(next(l for l in lines if l.startswith("CPU")))



def _hub_round_trip(hub: dict) -> dict:
    host = {"addr": "192.168.2.39", "hub": hub}
    result = _bash(f"parse_host_config '{json.dumps(host)}'\nhost_json_from_selection 192.168.2.39")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["hub"]


def test_meilisearch_port_on_the_nomad_host_is_optional_and_kept():
    base = {"port": 14300, "signup_mode": "open",
            "maintenance": {"start": "02:00", "end": "05:00", "batch": 10, "interval": 60, "small_batch": 2},
            "tasks": {"max": 5, "min_interval": 15}, "file_share": {"kind": "none"},
            "nomad_url": "http://192.168.2.158:8080"}
    # an existing config without the port stays as it is (the hub uses 8600)
    assert "meilisearch_port" not in _hub_round_trip(base)
    assert "meilisearch_port" not in _hub_round_trip({**base, "meilisearch_port": 8600})
    assert _hub_round_trip({**base, "meilisearch_port": 8700})["meilisearch_port"] == 8700
    # without NOMAD the port is not saved
    no_nomad = {k: v for k, v in base.items() if k != "nomad_url"}
    assert "meilisearch_port" not in _hub_round_trip({**no_nomad, "meilisearch_port": 8700})
