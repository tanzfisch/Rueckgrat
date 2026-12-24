#!/usr/bin/env bash
# Uninstalls rueckgrat-agent and the Rückgrat stack it deployed on this machine.
# Data volumes (Hub DB, Caddy certs, files, contact backups) and downloaded models are kept
# unless --purge-volumes / --purge-models / --purge-all is given.
set -euo pipefail

rg_normalize_lang() {
    local raw="${1:-}"
    raw="${raw%%.*}"; raw="${raw%%@*}"; raw="${raw//-/_}"; raw="${raw%%_*}"; raw="${raw,,}"
    case "${raw}" in
        en|de|vi|pl|zh|hi|es|fr|bn|pt|ru) echo "${raw}" ;;
        *) echo "" ;;
    esac
}

rg_detect_lang() {
    local c=""
    if [[ -n "${RUECKGRAT_LANG:-}" ]]; then
        c="$(rg_normalize_lang "${RUECKGRAT_LANG}")"
        [[ -n "${c}" ]] && { echo "${c}"; return; }
    fi
    local v part
    for v in "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}" "${LANGUAGE:-}"; do
        [[ -z "${v}" ]] && continue
        IFS=":" read -ra parts <<< "${v}"
        for part in "${parts[@]}"; do
            c="$(rg_normalize_lang "${part}")"
            [[ -n "${c}" ]] && { echo "${c}"; return; }
        done
    done
    echo "en"
}

RG_LANG="$(rg_detect_lang)"

msg() {
    local key="$1"; shift
    local fmt=""
    case "${RG_LANG}:${key}" in
        en:usage) fmt='Usage: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <code>] [-h|--help]
Removes rueckgrat-agent, its binary (%s), its data directory (%s), and deployed Rückgrat containers.
By default, data volumes and downloaded models are kept. Override language with --lang or RUECKGRAT_LANG.' ;;
        de:usage) fmt='Verwendung: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <Code>] [-h|--help]
Entfernt rueckgrat-agent, das Binary (%s), das Datenverzeichnis (%s) und die Rückgrat-Container.
Standardmäßig bleiben Datenvolumes und Modelle erhalten. Sprache per --lang oder RUECKGRAT_LANG.' ;;
        vi:usage) fmt='Cách dùng: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <mã>] [-h|--help]
Gỡ bỏ rueckgrat-agent, tệp nhị phân (%s), thư mục dữ liệu (%s) và các container Rückgrat.
Mặc định giữ lại volume dữ liệu và mô hình. Chọn ngôn ngữ qua --lang hoặc RUECKGRAT_LANG.' ;;
        pl:usage) fmt='Użycie: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <kod>] [-h|--help]
Usuwa rueckgrat-agent, binarkę (%s), katalog danych (%s) i kontenery Rückgrat.
Domyślnie wolumeny danych i modele są zachowane. Język: --lang lub RUECKGRAT_LANG.' ;;
        zh:usage) fmt='用法: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <代码>] [-h|--help]
卸载 rueckgrat-agent、其二进制 (%s)、数据目录 (%s) 及部署的 Rückgrat 容器。
默认保留数据卷与已下载模型。可通过 --lang 或 RUECKGRAT_LANG 指定语言。' ;;
        hi:usage) fmt='उपयोग: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <कोड>] [-h|--help]
rueckgrat-agent, इसकी बाइनरी (%s), डेटा निर्देशिका (%s) और Rückgrat कंटेनर हटाता है।
डिफ़ॉल्ट रूप से डेटा वॉल्यूम और मॉडल सुरक्षित रहते हैं। भाषा: --lang या RUECKGRAT_LANG।' ;;
        es:usage) fmt='Uso: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <código>] [-h|--help]
Elimina rueckgrat-agent, su binario (%s), su directorio de datos (%s) y los contenedores de Rückgrat.
Por defecto se conservan volúmenes y modelos. Idioma: --lang o RUECKGRAT_LANG.' ;;
        fr:usage) fmt='Utilisation : uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <code>] [-h|--help]
Supprime rueckgrat-agent, son binaire (%s), son dossier de données (%s) et les conteneurs Rückgrat.
Par défaut, volumes et modèles sont conservés. Langue : --lang ou RUECKGRAT_LANG.' ;;
        bn:usage) fmt='ব্যবহার: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <কোড>] [-h|--help]
rueckgrat-agent, বাইনারি (%s), ডেটা ডিরেক্টরি (%s) এবং Rückgrat কন্টেইনার সরিয়ে দেয়।
ডিফল্টভাবে ডেটা ভলিউম ও মডেল রাখা হয়। ভাষা: --lang বা RUECKGRAT_LANG।' ;;
        pt:usage) fmt='Utilização: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <código>] [-h|--help]
Remove rueckgrat-agent, o binário (%s), a pasta de dados (%s) e os contentores Rückgrat.
Por predefinição, volumes e modelos são mantidos. Idioma: --lang ou RUECKGRAT_LANG.' ;;
        ru:usage) fmt='Использование: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [--lang <код>] [-h|--help]
Удаляет rueckgrat-agent, бинарник (%s), каталог данных (%s) и контейнеры Rückgrat.
По умолчанию тома данных и модели сохраняются. Язык: --lang или RUECKGRAT_LANG.' ;;
        en:unknown_opt) fmt='Unknown option: %s' ;;
        de:unknown_opt) fmt='Unbekannte Option: %s' ;;
        vi:unknown_opt) fmt='Tùy chọn không hợp lệ: %s' ;;
        pl:unknown_opt) fmt='Nieznana opcja: %s' ;;
        zh:unknown_opt) fmt='未知选项：%s' ;;
        hi:unknown_opt) fmt='अज्ञात विकल्प: %s' ;;
        es:unknown_opt) fmt='Opción desconocida: %s' ;;
        fr:unknown_opt) fmt='Option inconnue : %s' ;;
        bn:unknown_opt) fmt='অজানা অপশন: %s' ;;
        pt:unknown_opt) fmt='Opção desconhecida: %s' ;;
        ru:unknown_opt) fmt='Неизвестный параметр: %s' ;;
        en:need_root) fmt='Please run as root (e.g. sudo ./uninstall.sh)' ;;
        de:need_root) fmt='Bitte als Root ausführen (z. B. sudo ./uninstall.sh)' ;;
        vi:need_root) fmt='Vui lòng chạy với quyền root (vd. sudo ./uninstall.sh)' ;;
        pl:need_root) fmt='Uruchom jako root (np. sudo ./uninstall.sh)' ;;
        zh:need_root) fmt='请以 root 身份运行（例如 sudo ./uninstall.sh）' ;;
        hi:need_root) fmt='कृपया root के रूप में चलाएँ (उदा. sudo ./uninstall.sh)' ;;
        es:need_root) fmt='Ejecútalo como root (p. ej. sudo ./uninstall.sh)' ;;
        fr:need_root) fmt='Veuillez exécuter en tant que root (ex. sudo ./uninstall.sh)' ;;
        bn:need_root) fmt='অনুগ্রহ করে root হিসেবে চালান (যেমন sudo ./uninstall.sh)' ;;
        pt:need_root) fmt='Execute como root (ex. sudo ./uninstall.sh)' ;;
        ru:need_root) fmt='Запустите с правами root (например, sudo ./uninstall.sh)' ;;
        en:dry_run_notice) fmt='==> Dry run: nothing will be changed.' ;;
        de:dry_run_notice) fmt='==> Probelauf: Es wird nichts geändert.' ;;
        vi:dry_run_notice) fmt='==> Chạy thử: không có gì bị thay đổi.' ;;
        pl:dry_run_notice) fmt='==> Próbne uruchomienie: nic nie zostanie zmienione.' ;;
        zh:dry_run_notice) fmt='==> 演练模式：不会进行任何更改。' ;;
        hi:dry_run_notice) fmt='==> ड्राई रन: कुछ भी बदला नहीं जाएगा।' ;;
        es:dry_run_notice) fmt='==> Simulacro: no se modificará nada.' ;;
        fr:dry_run_notice) fmt='==> Simulation : rien ne sera modifié.' ;;
        bn:dry_run_notice) fmt='==> ড্রাই রান: কোনো পরিবর্তন করা হবে না।' ;;
        pt:dry_run_notice) fmt='==> Simulação: nada será alterado.' ;;
        ru:dry_run_notice) fmt='==> Пробный запуск: изменения не вносятся.' ;;
        en:stopping_service) fmt='==> Stopping and disabling %s...' ;;
        de:stopping_service) fmt='==> Stoppe und deaktiviere %s...' ;;
        vi:stopping_service) fmt='==> Đang dừng và vô hiệu hóa %s...' ;;
        pl:stopping_service) fmt='==> Zatrzymywanie i wyłączanie %s...' ;;
        zh:stopping_service) fmt='==> 正在停止并禁用 %s...' ;;
        hi:stopping_service) fmt='==> %s को रोका और अक्षम किया जा रहा है...' ;;
        es:stopping_service) fmt='==> Deteniendo y deshabilitando %s...' ;;
        fr:stopping_service) fmt='==> Arrêt et désactivation de %s...' ;;
        bn:stopping_service) fmt='==> %s বন্ধ ও নিষ্ক্রিয় করা হচ্ছে...' ;;
        pt:stopping_service) fmt='==> A parar e desativar %s...' ;;
        ru:stopping_service) fmt='==> Остановка и отключение %s...' ;;
        en:service_missing) fmt='==> systemd service %s not found, skipping.' ;;
        de:service_missing) fmt='==> systemd-Dienst %s nicht gefunden, übersprungen.' ;;
        vi:service_missing) fmt='==> Không tìm thấy dịch vụ systemd %s, bỏ qua.' ;;
        pl:service_missing) fmt='==> Nie znaleziono usługi systemd %s, pomijanie.' ;;
        zh:service_missing) fmt='==> 未找到 systemd 服务 %s，已跳过。' ;;
        hi:service_missing) fmt='==> systemd सेवा %s नहीं मिली, छोड़ा जा रहा है।' ;;
        es:service_missing) fmt='==> Servicio systemd %s no encontrado, omitiendo.' ;;
        fr:service_missing) fmt='==> Service systemd %s introuvable, ignoré.' ;;
        bn:service_missing) fmt='==> systemd পরিষেবা %s পাওয়া যায়নি, বাদ দেওয়া হচ্ছে।' ;;
        pt:service_missing) fmt='==> Serviço systemd %s não encontrado, a ignorar.' ;;
        ru:service_missing) fmt='==> Служба systemd %s не найдена, пропуск.' ;;
        en:stopping_stack) fmt='==> Stopping and removing the Rückgrat stack...' ;;
        de:stopping_stack) fmt='==> Stoppe und entferne den Rückgrat-Stack...' ;;
        vi:stopping_stack) fmt='==> Đang dừng và gỡ bỏ stack Rückgrat...' ;;
        pl:stopping_stack) fmt='==> Zatrzymywanie i usuwanie stosu Rückgrat...' ;;
        zh:stopping_stack) fmt='==> 正在停止并移除 Rückgrat 服务栈...' ;;
        hi:stopping_stack) fmt='==> Rückgrat स्टैक को रोका और हटाया जा रहा है...' ;;
        es:stopping_stack) fmt='==> Deteniendo y eliminando la pila de Rückgrat...' ;;
        fr:stopping_stack) fmt='==> Arrêt et suppression de la pile Rückgrat...' ;;
        bn:stopping_stack) fmt='==> Rückgrat স্ট্যাক বন্ধ ও অপসারণ করা হচ্ছে...' ;;
        pt:stopping_stack) fmt='==> A parar e remover a pilha Rückgrat...' ;;
        ru:stopping_stack) fmt='==> Остановка и удаление стека Rückgrat...' ;;
        en:removing_path) fmt='==> Removing %s...' ;;
        de:removing_path) fmt='==> Entferne %s...' ;;
        vi:removing_path) fmt='==> Đang xóa %s...' ;;
        pl:removing_path) fmt='==> Usuwanie %s...' ;;
        zh:removing_path) fmt='==> 正在删除 %s...' ;;
        hi:removing_path) fmt='==> %s हटाया जा रहा है...' ;;
        es:removing_path) fmt='==> Eliminando %s...' ;;
        fr:removing_path) fmt='==> Suppression de %s...' ;;
        bn:removing_path) fmt='==> %s অপসারণ হচ্ছে...' ;;
        pt:removing_path) fmt='==> A remover %s...' ;;
        ru:removing_path) fmt='==> Удаление %s...' ;;
        en:done_dry_run) fmt='Dry run finished. Would remove:' ;;
        de:done_dry_run) fmt='Probelauf abgeschlossen. Würde entfernen:' ;;
        vi:done_dry_run) fmt='Chạy thử hoàn tất. Sẽ xóa:' ;;
        pl:done_dry_run) fmt='Próbne uruchomienie zakończone. Zostałoby usunięte:' ;;
        zh:done_dry_run) fmt='演练完成。将删除以下内容：' ;;
        hi:done_dry_run) fmt='ड्राई रन समाप्त। इन्हें हटाया जाएगा:' ;;
        es:done_dry_run) fmt='Simulacro finalizado. Se eliminaría:' ;;
        fr:done_dry_run) fmt='Simulation terminée. Serait supprimé :' ;;
        bn:done_dry_run) fmt='ড্রাই রান সম্পন্ন। যা অপসারিত হতো:' ;;
        pt:done_dry_run) fmt='Simulação concluída. Seria removido:' ;;
        ru:done_dry_run) fmt='Пробный запуск завершён. Будет удалено:' ;;
        en:done_removed) fmt='Uninstall finished. Removed:' ;;
        de:done_removed) fmt='Deinstallation abgeschlossen. Entfernt:' ;;
        vi:done_removed) fmt='Gỡ cài đặt hoàn tất. Đã xóa:' ;;
        pl:done_removed) fmt='Deinstalacja zakończona. Usunięto:' ;;
        zh:done_removed) fmt='卸载完成。已删除：' ;;
        hi:done_removed) fmt='अनइंस्टॉल समाप्त। हटाया गया:' ;;
        es:done_removed) fmt='Desinstalación finalizada. Eliminado:' ;;
        fr:done_removed) fmt='Désinstallation terminée. Supprimé :' ;;
        bn:done_removed) fmt='আনইনস্টল সম্পন্ন। অপসারিত হয়েছে:' ;;
        pt:done_removed) fmt='Desinstalação concluída. Removido:' ;;
        ru:done_removed) fmt='Удаление завершено. Удалено:' ;;
        en:nothing_removed) fmt='  - nothing (rueckgrat-agent was not installed here)' ;;
        de:nothing_removed) fmt='  - nichts (rueckgrat-agent war hier nicht installiert)' ;;
        vi:nothing_removed) fmt='  - không có gì (rueckgrat-agent chưa được cài ở đây)' ;;
        pl:nothing_removed) fmt='  - nic (rueckgrat-agent nie był tu zainstalowany)' ;;
        zh:nothing_removed) fmt='  - 无（此处未安装 rueckgrat-agent）' ;;
        hi:nothing_removed) fmt='  - कुछ नहीं (rueckgrat-agent यहाँ इंस्टॉल नहीं था)' ;;
        es:nothing_removed) fmt='  - nada (rueckgrat-agent no estaba instalado aquí)' ;;
        fr:nothing_removed) fmt='  - rien (rueckgrat-agent n'\''était pas installé ici)' ;;
        bn:nothing_removed) fmt='  - কিছু নয় (rueckgrat-agent এখানে ইনস্টল ছিল না)' ;;
        pt:nothing_removed) fmt='  - nada (rueckgrat-agent não estava instalado aqui)' ;;
        ru:nothing_removed) fmt='  - ничего (rueckgrat-agent не был установлен)' ;;
        en:kept_header) fmt='Kept:' ;;
        de:kept_header) fmt='Beibehalten:' ;;
        vi:kept_header) fmt='Giữ lại:' ;;
        pl:kept_header) fmt='Zachowano:' ;;
        zh:kept_header) fmt='已保留：' ;;
        hi:kept_header) fmt='रखा गया:' ;;
        es:kept_header) fmt='Conservado:' ;;
        fr:kept_header) fmt='Conservé :' ;;
        bn:kept_header) fmt='রাখা হয়েছে:' ;;
        pt:kept_header) fmt='Mantido:' ;;
        ru:kept_header) fmt='Сохранено:' ;;
        *) fmt="${key}" ;;
    esac
    # shellcheck disable=SC2059
    printf "${fmt}\n" "$@"
}

AGENT_BIN="/usr/local/bin/rueckgrat-agent"
SERVICE_NAME="rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
DATA_DIR="${RUECKGRAT_AGENT_DATA_DIR:-/var/lib/rueckgrat-agent}"
DEFAULT_MODELS_DIR="/var/lib/Rueckgrat/models"
SANDBOX_LABEL="rueckgrat.contact_files"
SANDBOX_IMAGE="rueckgrat-sandbox:latest"

is_true() {
    case "${1,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

PURGE_VOLUMES=false
PURGE_MODELS=false
DRY_RUN=false
is_true "${RUECKGRAT_PURGE_VOLUMES:-}" && PURGE_VOLUMES=true
is_true "${RUECKGRAT_PURGE_MODELS:-}" && PURGE_MODELS=true
is_true "${RUECKGRAT_DRY_RUN:-}" && DRY_RUN=true
if is_true "${RUECKGRAT_PURGE_ALL:-}"; then
    PURGE_VOLUMES=true
    PURGE_MODELS=true
fi

usage() {
    msg usage "${AGENT_BIN}" "${DATA_DIR}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --purge-volumes) PURGE_VOLUMES=true; shift ;;
        --purge-models) PURGE_MODELS=true; shift ;;
        --purge-all) PURGE_VOLUMES=true; PURGE_MODELS=true; shift ;;
        --dry-run) DRY_RUN=true; shift ;;
        --lang)
            [[ $# -ge 2 ]] || { msg unknown_opt "$1" >&2; usage >&2; exit 1; }
            _l="$(rg_normalize_lang "$2")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift 2
            ;;
        --lang=*)
            _l="$(rg_normalize_lang "${1#--lang=}")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift
            ;;
        -h|--help) usage; exit 0 ;;
        *)
            msg unknown_opt "$1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "${DRY_RUN}" != true && "$(id -u)" -ne 0 ]]; then
    msg need_root >&2
    exit 1
fi

[[ "${DATA_DIR}" != / ]] && DATA_DIR="${DATA_DIR%/}"
STACK_DIR="${DATA_DIR}/stack"

REMOVED=()
KEPT=()
WARNINGS=()

run() {
    if [[ "${DRY_RUN}" == true ]]; then
        echo "   [dry-run] $*"
    else
        "$@"
    fi
}

# ---------------------------------------------------------------- models dir
MODELS_DIR="${DEFAULT_MODELS_DIR}"
if [[ -r "${STACK_DIR}/.env" ]]; then
    env_models="$(sed -n 's/^HOST_MODELS_DIR=//p' "${STACK_DIR}/.env" | tail -n1)"
    env_models="${env_models%\"}"; env_models="${env_models#\"}"
    env_models="${env_models%\'}"; env_models="${env_models#\'}"
    [[ -n "${env_models}" ]] && MODELS_DIR="${env_models}"
elif [[ -e "${STACK_DIR}/.env" ]]; then
    WARNINGS+=("Could not read ${STACK_DIR}/.env (run as root to read it); assuming models in ${DEFAULT_MODELS_DIR}.")
fi
[[ "${MODELS_DIR}" != / ]] && MODELS_DIR="${MODELS_DIR%/}"

# prints why a models directory must not be deleted, or nothing when it is safe
models_dir_refusal() {
    local dir="$1" d resolved
    if [[ "${dir}" != /* ]]; then
        echo "it is not an absolute path"; return 0
    fi
    if [[ "/${dir}/" == *"/../"* || "/${dir}/" == *"/./"* ]]; then
        echo "it contains . or .."; return 0
    fi
    resolved="$(realpath -m -- "${dir}" 2>/dev/null || echo "${dir}")"
    for d in "${dir}" "${resolved}"; do
        d="${d%/}"
        case "${d}" in
            ""|/|/home|/root|/var|/var/lib|/opt)
                echo "'${dir}' is a system or home folder"; return 0 ;;
            /home/*)
                [[ "${d#/home/}" != */* ]] && { echo "'${d}' is a home folder"; return 0; } ;;
            /usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
                echo "'${d}' is inside a system folder"; return 0 ;;
        esac
        if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
            echo "'${d}' is too close to /"; return 0
        fi
    done
    return 1
}

# the data dir is removed as a whole: never a system folder, and at least two segments deep
data_dir_refusal() {
    local d="${DATA_DIR}"
    if [[ "${d}" != /* || "/${d}/" == *"/../"* || "/${d}/" == *"/./"* ]]; then
        echo "it must be an absolute path without . or .."; return 0
    fi
    d="$(realpath -m -- "${d}" 2>/dev/null || echo "${d}")"
    case "${d}" in
        /|/home|/root|/var|/var/lib|/opt|/usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
            echo "'${d}' is a system folder"; return 0 ;;
    esac
    if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
        echo "'${d}' is too close to /"; return 0
    fi
    return 1
}

if refusal="$(data_dir_refusal)"; [[ -n "${refusal}" ]]; then
    echo "Refusing to use the agent data directory '${DATA_DIR}': ${refusal}. Nothing was changed." >&2
    exit 1
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    refusal="$(models_dir_refusal "${MODELS_DIR}" || true)"
    if [[ -n "${refusal}" ]]; then
        echo "Refusing to delete the models directory '${MODELS_DIR}': ${refusal}. Nothing was changed." >&2
        exit 1
    fi
fi

[[ "${DRY_RUN}" == true ]] && msg dry_run_notice

# ---------------------------------------------------------------- systemd
service_present=false
if [[ -e "${SERVICE_FILE}" ]]; then
    service_present=true
elif command -v systemctl >/dev/null 2>&1 && systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    service_present=true
fi
if [[ "${service_present}" == true ]]; then
    msg stopping_service "${SERVICE_NAME}"
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl stop "${SERVICE_NAME}" || true
        run systemctl disable "${SERVICE_NAME}" || true
    fi
    if [[ -e "${SERVICE_FILE}" ]]; then
        run rm -f "${SERVICE_FILE}"
    fi
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl daemon-reload || true
    fi
    REMOVED+=("systemd service ${SERVICE_NAME}")
else
    msg service_missing "${SERVICE_NAME}"
fi

# ---------------------------------------------------------------- docker
HAVE_DOCKER=false
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    HAVE_DOCKER=true
fi

if [[ "${HAVE_DOCKER}" == true ]] && docker compose version >/dev/null 2>&1; then
    COMPOSE_FILE=""
    for dir in "${STACK_DIR}"; do
        if [[ -f "${dir}/compose.yml" ]]; then COMPOSE_FILE="${dir}/compose.yml"; break; fi
    done
    if [[ -n "${COMPOSE_FILE}" ]]; then
        msg stopping_stack
        down_args=(docker compose -f "${COMPOSE_FILE}" down --remove-orphans)
        if [[ "${PURGE_VOLUMES}" == true ]]; then
            down_args+=(-v --rmi local)
        fi
        run "${down_args[@]}" || WARNINGS+=("docker compose down reported an error.")
        REMOVED+=("Rückgrat stack containers")
        [[ "${PURGE_VOLUMES}" == true ]] && REMOVED+=("stack Docker volumes and locally built images")
    else
        # no compose file: find the containers by the compose working dir label
        leftovers="$(docker ps -aq --filter "label=com.docker.compose.project.working_dir=${STACK_DIR}")"
        if [[ -n "${leftovers}" ]]; then
            echo "==> Removing leftover Rückgrat stack containers..."
            # shellcheck disable=SC2086
            run docker rm -f ${leftovers} || WARNINGS+=("Could not remove all stack containers.")
            REMOVED+=("leftover Rückgrat stack containers")
        fi
        if [[ "${PURGE_VOLUMES}" == true ]]; then
            project="$(basename "${STACK_DIR}")"
            vols="$(docker volume ls -q --filter "label=com.docker.compose.project=${project}")"
            if [[ -n "${vols}" ]]; then
                # shellcheck disable=SC2086
                run docker volume rm ${vols} || WARNINGS+=("Could not remove all stack volumes.")
                REMOVED+=("stack Docker volumes")
            fi
        fi
    fi
fi

if [[ "${HAVE_DOCKER}" == true ]]; then
    sandboxes="$(docker ps -aq --filter "label=${SANDBOX_LABEL}")"
    if [[ -n "${sandboxes}" ]]; then
        echo "==> Removing contact file sandbox containers..."
        # shellcheck disable=SC2086
        run docker rm -f ${sandboxes} || WARNINGS+=("Could not remove all sandbox containers.")
        REMOVED+=("contact file sandbox containers")
    fi
    if [[ "${PURGE_VOLUMES}" == true ]]; then
        backups="$(docker volume ls -q --filter "label=${SANDBOX_LABEL}=backup")"
        if [[ -n "${backups}" ]]; then
            # shellcheck disable=SC2086
            run docker volume rm ${backups} || WARNINGS+=("Could not remove all contact backup volumes.")
            REMOVED+=("contact backup volumes")
        fi
        if docker image inspect "${SANDBOX_IMAGE}" >/dev/null 2>&1; then
            run docker rmi "${SANDBOX_IMAGE}" || WARNINGS+=("Image ${SANDBOX_IMAGE} is still in use, it stays.")
            REMOVED+=("image ${SANDBOX_IMAGE}")
        fi
    fi
elif command -v docker >/dev/null 2>&1; then
    WARNINGS+=("Docker is installed but not reachable; Rückgrat containers and volumes were not touched.")
else
    echo "==> Docker not installed, skipping containers."
fi

# ---------------------------------------------------------------- files
if [[ -e "${AGENT_BIN}" || -L "${AGENT_BIN}" ]]; then
    msg removing_path "${AGENT_BIN}"
    run rm -f "${AGENT_BIN}" "${AGENT_BIN}.bak"
    REMOVED+=("${AGENT_BIN}")
fi
if [[ -d "${DATA_DIR}" ]]; then
    msg removing_path "${DATA_DIR}"
    run rm -rf -- "${DATA_DIR}"
    REMOVED+=("${DATA_DIR}")
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    if [[ -d "${MODELS_DIR}" ]]; then
        echo "==> Removing models in ${MODELS_DIR}..."
        run rm -rf -- "${MODELS_DIR}"
        REMOVED+=("models in ${MODELS_DIR}")
    else
        echo "==> Models directory ${MODELS_DIR} not found, skipping."
    fi
else
    KEPT+=("downloaded models in ${MODELS_DIR}")
fi

if [[ "${PURGE_VOLUMES}" != true ]]; then
    KEPT+=("Docker volumes of the stack (Hub DB, Caddy certs, files, ...) and contact backup volumes")
    KEPT+=("Docker images built for the stack")
fi
KEPT+=("Docker itself")

echo ""
if [[ "${DRY_RUN}" == true ]]; then
    msg done_dry_run
else
    msg done_removed
fi
if [[ ${#REMOVED[@]} -eq 0 ]]; then
    msg nothing_removed
else
    for item in "${REMOVED[@]}"; do echo "  - ${item}"; done
fi
msg kept_header
for item in "${KEPT[@]}"; do echo "  - ${item}"; done
if [[ ${#WARNINGS[@]} -gt 0 ]]; then
    for item in "${WARNINGS[@]}"; do echo "Warning: ${item}"; done
fi
exit 0
