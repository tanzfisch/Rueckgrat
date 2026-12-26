#!/usr/bin/env bash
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
        en:usage) fmt='Usage: install.sh [--lang <code>] [-h|--help]
Installs rueckgrat-agent on this Linux machine (requires root).
Override language with --lang <code> or RUECKGRAT_LANG=<code> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        de:usage) fmt='Verwendung: install.sh [--lang <Code>] [-h|--help]
Installiert rueckgrat-agent auf diesem Linux-Rechner (erfordert Root).
Sprache wählbar per --lang <Code> oder RUECKGRAT_LANG=<Code> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        vi:usage) fmt='Cách dùng: install.sh [--lang <mã>] [-h|--help]
Cài đặt rueckgrat-agent trên máy Linux này (cần quyền root).
Chọn ngôn ngữ bằng --lang <mã> hoặc RUECKGRAT_LANG=<mã> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        pl:usage) fmt='Użycie: install.sh [--lang <kod>] [-h|--help]
Instaluje rueckgrat-agent na tej maszynie Linux (wymaga uprawnień root).
Wybierz język przez --lang <kod> lub RUECKGRAT_LANG=<kod> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        zh:usage) fmt='用法: install.sh [--lang <语言代码>] [-h|--help]
在此 Linux 机器上安装 rueckgrat-agent（需要 root 权限）。
可通过 --lang <代码> 或 RUECKGRAT_LANG=<代码> 指定语言 (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru)。' ;;
        hi:usage) fmt='उपयोग: install.sh [--lang <कोड>] [-h|--help]
इस Linux मशीन पर rueckgrat-agent इंस्टॉल करता है (root आवश्यक)।
--lang <कोड> या RUECKGRAT_LANG=<कोड> से भाषा चुनें (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru)।' ;;
        es:usage) fmt='Uso: install.sh [--lang <código>] [-h|--help]
Instala rueckgrat-agent en esta máquina Linux (requiere root).
Elige idioma con --lang <código> o RUECKGRAT_LANG=<código> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        fr:usage) fmt='Utilisation : install.sh [--lang <code>] [-h|--help]
Installe rueckgrat-agent sur cette machine Linux (droits root requis).
Choisissez la langue avec --lang <code> ou RUECKGRAT_LANG=<code> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        bn:usage) fmt='ব্যবহার: install.sh [--lang <কোড>] [-h|--help]
এই Linux মেশিনে rueckgrat-agent ইনস্টল করে (root প্রয়োজন)।
--lang <কোড> বা RUECKGRAT_LANG=<কোড> দিয়ে ভাষা নির্ধারণ করুন (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru)।' ;;
        pt:usage) fmt='Utilização: install.sh [--lang <código>] [-h|--help]
Instala rueckgrat-agent nesta máquina Linux (requer root).
Defina o idioma com --lang <código> ou RUECKGRAT_LANG=<código> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
        ru:usage) fmt='Использование: install.sh [--lang <код>] [-h|--help]
Устанавливает rueckgrat-agent на эту Linux-машину (требуются права root).
Язык можно задать через --lang <код> или RUECKGRAT_LANG=<код> (en, de, vi, pl, zh, hi, es, fr, bn, pt, ru).' ;;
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
        en:need_root) fmt='Please run as root (e.g. sudo ./install.sh)' ;;
        de:need_root) fmt='Bitte als Root ausführen (z. B. sudo ./install.sh)' ;;
        vi:need_root) fmt='Vui lòng chạy với quyền root (vd. sudo ./install.sh)' ;;
        pl:need_root) fmt='Uruchom jako root (np. sudo ./install.sh)' ;;
        zh:need_root) fmt='请以 root 身份运行（例如 sudo ./install.sh）' ;;
        hi:need_root) fmt='कृपया root के रूप में चलाएँ (उदा. sudo ./install.sh)' ;;
        es:need_root) fmt='Ejecútalo como root (p. ej. sudo ./install.sh)' ;;
        fr:need_root) fmt='Veuillez exécuter en tant que root (ex. sudo ./install.sh)' ;;
        bn:need_root) fmt='অনুগ্রহ করে root হিসেবে চালান (যেমন sudo ./install.sh)' ;;
        pt:need_root) fmt='Execute como root (ex. sudo ./install.sh)' ;;
        ru:need_root) fmt='Запустите с правами root (например, sudo ./install.sh)' ;;
        en:need_tool) fmt='%s is required to download rueckgrat-agent. Install it and run this installer again.' ;;
        de:need_tool) fmt='%s wird zum Herunterladen von rueckgrat-agent benötigt. Bitte installieren und erneut ausführen.' ;;
        vi:need_tool) fmt='Cần có %s để tải rueckgrat-agent. Hãy cài đặt rồi chạy lại trình cài đặt.' ;;
        pl:need_tool) fmt='%s jest wymagane do pobrania rueckgrat-agent. Zainstaluj je i uruchom instalator ponownie.' ;;
        zh:need_tool) fmt='下载 rueckgrat-agent 需要 %s。请先安装后重新运行此安装程序。' ;;
        hi:need_tool) fmt='rueckgrat-agent डाउनलोड करने के लिए %s आवश्यक है। इसे इंस्टॉल करें और इंस्टॉलर फिर से चलाएँ।' ;;
        es:need_tool) fmt='Se requiere %s para descargar rueckgrat-agent. Instálalo y vuelve a ejecutar el instalador.' ;;
        fr:need_tool) fmt='%s est requis pour télécharger rueckgrat-agent. Installez-le puis relancez l'\''installateur.' ;;
        bn:need_tool) fmt='rueckgrat-agent ডাউনলোড করতে %s প্রয়োজন। এটি ইনস্টল করে আবার চালান।' ;;
        pt:need_tool) fmt='%s é necessário para transferir rueckgrat-agent. Instale-o e execute o instalador novamente.' ;;
        ru:need_tool) fmt='Для загрузки rueckgrat-agent требуется %s. Установите его и запустите установщик снова.' ;;
        en:downloading) fmt='==> Downloading %s from %s...' ;;
        de:downloading) fmt='==> Lade %s von %s herunter...' ;;
        vi:downloading) fmt='==> Đang tải %s từ %s...' ;;
        pl:downloading) fmt='==> Pobieranie %s z %s...' ;;
        zh:downloading) fmt='==> 正在从 %2$s 下载 %1$s...' ;;
        hi:downloading) fmt='==> %2$s से %1$s डाउनलोड हो रहा है...' ;;
        es:downloading) fmt='==> Descargando %s desde %s...' ;;
        fr:downloading) fmt='==> Téléchargement de %s depuis %s...' ;;
        bn:downloading) fmt='==> %2$s থেকে %1$s ডাউনলোড হচ্ছে...' ;;
        pt:downloading) fmt='==> A transferir %s de %s...' ;;
        ru:downloading) fmt='==> Загрузка %s из %s...' ;;
        en:download_failed) fmt='Could not download %s from %s' ;;
        de:download_failed) fmt='Konnte %s nicht von %s herunterladen' ;;
        vi:download_failed) fmt='Không thể tải %s từ %s' ;;
        pl:download_failed) fmt='Nie udało się pobrać %s z %s' ;;
        zh:download_failed) fmt='无法从 %2$s 下载 %1$s' ;;
        hi:download_failed) fmt='%2$s से %1$s डाउनलोड नहीं हो सका' ;;
        es:download_failed) fmt='No se pudo descargar %s desde %s' ;;
        fr:download_failed) fmt='Impossible de télécharger %s depuis %s' ;;
        bn:download_failed) fmt='%2$s থেকে %1$s ডাউনলোড করা যায়নি' ;;
        pt:download_failed) fmt='Não foi possível transferir %s de %s' ;;
        ru:download_failed) fmt='Не удалось загрузить %s из %s' ;;
        en:checking_sha) fmt='==> Checking SHA-256...' ;;
        de:checking_sha) fmt='==> Prüfe SHA-256...' ;;
        vi:checking_sha) fmt='==> Đang kiểm tra SHA-256...' ;;
        pl:checking_sha) fmt='==> Sprawdzanie SHA-256...' ;;
        zh:checking_sha) fmt='==> 正在校验 SHA-256...' ;;
        hi:checking_sha) fmt='==> SHA-256 जांच हो रही है...' ;;
        es:checking_sha) fmt='==> Comprobando SHA-256...' ;;
        fr:checking_sha) fmt='==> Vérification SHA-256...' ;;
        bn:checking_sha) fmt='==> SHA-256 যাচাই হচ্ছে...' ;;
        pt:checking_sha) fmt='==> A verificar SHA-256...' ;;
        ru:checking_sha) fmt='==> Проверка SHA-256...' ;;
        en:sha_failed) fmt='SHA-256 check failed for %s; not installing.' ;;
        de:sha_failed) fmt='SHA-256-Prüfung für %s fehlgeschlagen; Installation abgebrochen.' ;;
        vi:sha_failed) fmt='Kiểm tra SHA-256 thất bại cho %s; hủy cài đặt.' ;;
        pl:sha_failed) fmt='Weryfikacja SHA-256 dla %s nie powiodła się; instalacja przerwana.' ;;
        zh:sha_failed) fmt='%s 的 SHA-256 校验失败；取消安装。' ;;
        hi:sha_failed) fmt='%s के लिए SHA-256 जांच विफल रही; इंस्टॉल नहीं किया जा रहा।' ;;
        es:sha_failed) fmt='La comprobación SHA-256 falló para %s; no se instala.' ;;
        fr:sha_failed) fmt='Échec de la vérification SHA-256 pour %s ; installation annulée.' ;;
        bn:sha_failed) fmt='%s-এর SHA-256 যাচাই ব্যর্থ; ইনস্টল করা হচ্ছে না।' ;;
        pt:sha_failed) fmt='Verificação SHA-256 falhou para %s; a cancelar instalação.' ;;
        ru:sha_failed) fmt='Проверка SHA-256 для %s не пройдена; установка отменена.' ;;
        en:unsupported_arch) fmt='Unsupported CPU architecture '\''%s'\''. Prebuilt rueckgrat-agent binaries exist for x86_64 and aarch64; build from source instead.' ;;
        de:unsupported_arch) fmt='Nicht unterstützte CPU-Architektur '\''%s'\''. Vorgefertigte rueckgrat-agent-Binaries gibt es für x86_64 und aarch64; bitte aus dem Quellcode bauen.' ;;
        vi:unsupported_arch) fmt='Kiến trúc CPU '\''%s'\'' không được hỗ trợ. Chỉ có bản dựng sẵn cho x86_64 và aarch64; vui lòng biên dịch từ mã nguồn.' ;;
        pl:unsupported_arch) fmt='Nieobsługiwana architektura CPU '\''%s'\''. Gotowe binaria istnieją dla x86_64 i aarch64; zbuduj ze źródeł.' ;;
        zh:unsupported_arch) fmt='不支持的 CPU 架构 '\''%s'\''。预编译的 rueckgrat-agent 仅支持 x86_64 和 aarch64；请从源码编译。' ;;
        hi:unsupported_arch) fmt='असमर्थित CPU आर्किटेक्चर '\''%s'\''। पूर्व-निर्मित बाइनरी केवल x86_64 और aarch64 के लिए उपलब्ध हैं; स्रोत से बिल्ड करें।' ;;
        es:unsupported_arch) fmt='Arquitectura de CPU no compatible '\''%s'\''. Solo hay binarios para x86_64 y aarch64; compila desde el código fuente.' ;;
        fr:unsupported_arch) fmt='Architecture CPU non prise en charge '\''%s'\''. Les binaires existent pour x86_64 et aarch64 ; compilez depuis les sources.' ;;
        bn:unsupported_arch) fmt='অসমর্থিত CPU আর্কিটেকচার '\''%s'\''। কেবল x86_64 ও aarch64-এর বাইনারি আছে; সোর্স থেকে বিল্ড করুন।' ;;
        pt:unsupported_arch) fmt='Arquitetura de CPU não suportada '\''%s'\''. Existem binários para x86_64 e aarch64; compile a partir do código-fonte.' ;;
        ru:unsupported_arch) fmt='Неподдерживаемая архитектура CPU '\''%s'\''. Готовые сборки доступны для x86_64 и aarch64; соберите из исходников.' ;;
        en:checksum_dl_failed) fmt='Could not download the checksum %s' ;;
        de:checksum_dl_failed) fmt='Konnte Prüfsumme %s nicht herunterladen' ;;
        vi:checksum_dl_failed) fmt='Không thể tải tệp kiểm tra tổng %s' ;;
        pl:checksum_dl_failed) fmt='Nie można pobrać sumy kontrolnej %s' ;;
        zh:checksum_dl_failed) fmt='无法下载校验文件 %s' ;;
        hi:checksum_dl_failed) fmt='चेकसम %s डाउनलोड नहीं हो सका' ;;
        es:checksum_dl_failed) fmt='No se pudo descargar la suma de comprobación %s' ;;
        fr:checksum_dl_failed) fmt='Impossible de télécharger la somme de contrôle %s' ;;
        bn:checksum_dl_failed) fmt='চেকসাম %s ডাউনলোড করা যায়নি' ;;
        pt:checksum_dl_failed) fmt='Não foi possível transferir a soma de verificação %s' ;;
        ru:checksum_dl_failed) fmt='Не удалось загрузить контрольную сумму %s' ;;
        en:checksum_invalid) fmt='The checksum file %s does not contain a SHA-256 hash.' ;;
        de:checksum_invalid) fmt='Die Prüfsummendatei %s enthält keinen gültigen SHA-256-Hash.' ;;
        vi:checksum_invalid) fmt='Tệp kiểm tra tổng %s không chứa mã băm SHA-256 hợp lệ.' ;;
        pl:checksum_invalid) fmt='Plik sumy kontrolnej %s nie zawiera poprawnego skrótu SHA-256.' ;;
        zh:checksum_invalid) fmt='校验文件 %s 不包含有效的 SHA-256 哈希。' ;;
        hi:checksum_invalid) fmt='चेकसम फ़ाइल %s में मान्य SHA-256 हैश नहीं है।' ;;
        es:checksum_invalid) fmt='El archivo %s no contiene un hash SHA-256 válido.' ;;
        fr:checksum_invalid) fmt='Le fichier %s ne contient pas de hachage SHA-256 valide.' ;;
        bn:checksum_invalid) fmt='চেকসাম ফাইল %s-এ বৈধ SHA-256 হ্যাশ নেই।' ;;
        pt:checksum_invalid) fmt='O ficheiro %s não contém um hash SHA-256 válido.' ;;
        ru:checksum_invalid) fmt='Файл контрольной суммы %s не содержит корректный SHA-256 хэш.' ;;
        en:checking_docker) fmt='==> Checking Docker...' ;;
        de:checking_docker) fmt='==> Prüfe Docker...' ;;
        vi:checking_docker) fmt='==> Đang kiểm tra Docker...' ;;
        pl:checking_docker) fmt='==> Sprawdzanie Dockera...' ;;
        zh:checking_docker) fmt='==> 正在检查 Docker...' ;;
        hi:checking_docker) fmt='==> Docker की जांच हो रही है...' ;;
        es:checking_docker) fmt='==> Comprobando Docker...' ;;
        fr:checking_docker) fmt='==> Vérification de Docker...' ;;
        bn:checking_docker) fmt='==> Docker পরীক্ষা হচ্ছে...' ;;
        pt:checking_docker) fmt='==> A verificar o Docker...' ;;
        ru:checking_docker) fmt='==> Проверка Docker...' ;;
        en:installing_docker) fmt='Installing Docker...' ;;
        de:installing_docker) fmt='Installiere Docker...' ;;
        vi:installing_docker) fmt='Đang cài đặt Docker...' ;;
        pl:installing_docker) fmt='Instalowanie Dockera...' ;;
        zh:installing_docker) fmt='正在安装 Docker...' ;;
        hi:installing_docker) fmt='Docker इंस्टॉल हो रहा है...' ;;
        es:installing_docker) fmt='Instalando Docker...' ;;
        fr:installing_docker) fmt='Installation de Docker...' ;;
        bn:installing_docker) fmt='Docker ইনস্টল হচ্ছে...' ;;
        pt:installing_docker) fmt='A instalar o Docker...' ;;
        ru:installing_docker) fmt='Установка Docker...' ;;
        en:need_curl_docker) fmt='curl is required to install Docker. Install curl and run this installer again.' ;;
        de:need_curl_docker) fmt='curl wird benötigt, um Docker zu installieren. Bitte curl installieren und erneut ausführen.' ;;
        vi:need_curl_docker) fmt='Cần có curl để cài đặt Docker. Hãy cài curl và chạy lại trình cài đặt.' ;;
        pl:need_curl_docker) fmt='curl jest wymagany do instalacji Dockera. Zainstaluj curl i uruchom ponownie.' ;;
        zh:need_curl_docker) fmt='安装 Docker 需要 curl。请先安装 curl 后重新运行安装程序。' ;;
        hi:need_curl_docker) fmt='Docker इंस्टॉल करने के लिए curl आवश्यक है। curl इंस्टॉल करें और फिर से चलाएँ।' ;;
        es:need_curl_docker) fmt='Se requiere curl para instalar Docker. Instala curl y vuelve a ejecutar.' ;;
        fr:need_curl_docker) fmt='curl est requis pour installer Docker. Installez curl puis relancez.' ;;
        bn:need_curl_docker) fmt='Docker ইনস্টল করতে curl প্রয়োজন। curl ইনস্টল করে আবার চালান।' ;;
        pt:need_curl_docker) fmt='curl é necessário para instalar o Docker. Instale o curl e execute novamente.' ;;
        ru:need_curl_docker) fmt='Для установки Docker требуется curl. Установите curl и запустите установщик снова.' ;;
        en:checking_nvidia) fmt='==> NVIDIA GPU detected; checking NVIDIA Container Toolkit...' ;;
        de:checking_nvidia) fmt='==> NVIDIA-GPU erkannt; prüfe NVIDIA Container Toolkit...' ;;
        vi:checking_nvidia) fmt='==> Phát hiện GPU NVIDIA; đang kiểm tra NVIDIA Container Toolkit...' ;;
        pl:checking_nvidia) fmt='==> Wykryto GPU NVIDIA; sprawdzanie NVIDIA Container Toolkit...' ;;
        zh:checking_nvidia) fmt='==> 检测到 NVIDIA GPU；正在检查 NVIDIA Container Toolkit...' ;;
        hi:checking_nvidia) fmt='==> NVIDIA GPU मिला; NVIDIA Container Toolkit की जांच हो रही है...' ;;
        es:checking_nvidia) fmt='==> GPU NVIDIA detectada; comprobando NVIDIA Container Toolkit...' ;;
        fr:checking_nvidia) fmt='==> GPU NVIDIA détecté ; vérification de NVIDIA Container Toolkit...' ;;
        bn:checking_nvidia) fmt='==> NVIDIA GPU শনাক্ত হয়েছে; NVIDIA Container Toolkit পরীক্ষা হচ্ছে...' ;;
        pt:checking_nvidia) fmt='==> GPU NVIDIA detetada; a verificar NVIDIA Container Toolkit...' ;;
        ru:checking_nvidia) fmt='==> Обнаружен GPU NVIDIA; проверка NVIDIA Container Toolkit...' ;;
        en:warn_nvidia_ctk) fmt='Warning: nvidia-ctk not found. Install nvidia-container-toolkit for GPU container support.' ;;
        de:warn_nvidia_ctk) fmt='Warnung: nvidia-ctk nicht gefunden. Installiere nvidia-container-toolkit für GPU-Unterstützung in Containern.' ;;
        vi:warn_nvidia_ctk) fmt='Cảnh báo: không tìm thấy nvidia-ctk. Hãy cài nvidia-container-toolkit để hỗ trợ GPU trong container.' ;;
        pl:warn_nvidia_ctk) fmt='Ostrzeżenie: nie znaleziono nvidia-ctk. Zainstaluj nvidia-container-toolkit dla obsługi GPU w kontenerach.' ;;
        zh:warn_nvidia_ctk) fmt='警告：未找到 nvidia-ctk。请安装 nvidia-container-toolkit 以启用容器 GPU 支持。' ;;
        hi:warn_nvidia_ctk) fmt='चेतावनी: nvidia-ctk नहीं मिला। GPU कंटेनर समर्थन के लिए nvidia-container-toolkit इंस्टॉल करें।' ;;
        es:warn_nvidia_ctk) fmt='Aviso: no se encontró nvidia-ctk. Instala nvidia-container-toolkit para soporte GPU en contenedores.' ;;
        fr:warn_nvidia_ctk) fmt='Avertissement : nvidia-ctk introuvable. Installez nvidia-container-toolkit pour le support GPU.' ;;
        bn:warn_nvidia_ctk) fmt='সতর্কতা: nvidia-ctk পাওয়া যায়নি। GPU কন্টেইনার সহায়তার জন্য nvidia-container-toolkit ইনস্টল করুন।' ;;
        pt:warn_nvidia_ctk) fmt='Aviso: nvidia-ctk não encontrado. Instale nvidia-container-toolkit para suporte GPU em contentores.' ;;
        ru:warn_nvidia_ctk) fmt='Предупреждение: nvidia-ctk не найден. Установите nvidia-container-toolkit для поддержки GPU в контейнерах.' ;;
        en:checking_gvisor) fmt='==> Checking gVisor (runsc) for the contacts'\'' sandboxes...' ;;
        de:checking_gvisor) fmt='==> Prüfe gVisor (runsc) für die Kontakt-Sandboxen...' ;;
        vi:checking_gvisor) fmt='==> Đang kiểm tra gVisor (runsc) cho hộp cát liên hệ...' ;;
        pl:checking_gvisor) fmt='==> Sprawdzanie gVisor (runsc) dla piaskownic kontaktów...' ;;
        zh:checking_gvisor) fmt='==> 正在检查联系人沙箱所需的 gVisor (runsc)...' ;;
        hi:checking_gvisor) fmt='==> संपर्कों के सैंडबॉक्स के लिए gVisor (runsc) की जांच हो रही है...' ;;
        es:checking_gvisor) fmt='==> Comprobando gVisor (runsc) para los entornos aislados...' ;;
        fr:checking_gvisor) fmt='==> Vérification de gVisor (runsc) pour les bacs à sable...' ;;
        bn:checking_gvisor) fmt='==> স্যান্ডবক্সের জন্য gVisor (runsc) পরীক্ষা হচ্ছে...' ;;
        pt:checking_gvisor) fmt='==> A verificar gVisor (runsc) para as sandboxes...' ;;
        ru:checking_gvisor) fmt='==> Проверка gVisor (runsc) для песочниц контактов...' ;;
        en:gvisor_ok) fmt='gVisor (runsc) is registered with Docker.' ;;
        de:gvisor_ok) fmt='gVisor (runsc) ist bei Docker registriert.' ;;
        vi:gvisor_ok) fmt='gVisor (runsc) đã được đăng ký với Docker.' ;;
        pl:gvisor_ok) fmt='gVisor (runsc) jest zarejestrowany w Dockerze.' ;;
        zh:gvisor_ok) fmt='gVisor (runsc) 已在 Docker 中注册。' ;;
        hi:gvisor_ok) fmt='gVisor (runsc) Docker के साथ पंजीकृत है।' ;;
        es:gvisor_ok) fmt='gVisor (runsc) está registrado en Docker.' ;;
        fr:gvisor_ok) fmt='gVisor (runsc) est enregistré auprès de Docker.' ;;
        bn:gvisor_ok) fmt='gVisor (runsc) Docker-এ নিবন্ধিত আছে।' ;;
        pt:gvisor_ok) fmt='gVisor (runsc) está registado no Docker.' ;;
        ru:gvisor_ok) fmt='gVisor (runsc) зарегистрирован в Docker.' ;;
        en:gvisor_installing) fmt='Installing gVisor (runsc)...' ;;
        de:gvisor_installing) fmt='Installiere gVisor (runsc)...' ;;
        vi:gvisor_installing) fmt='Đang cài đặt gVisor (runsc)...' ;;
        pl:gvisor_installing) fmt='Instalowanie gVisor (runsc)...' ;;
        zh:gvisor_installing) fmt='正在安装 gVisor (runsc)...' ;;
        hi:gvisor_installing) fmt='gVisor (runsc) इंस्टॉल हो रहा है...' ;;
        es:gvisor_installing) fmt='Instalando gVisor (runsc)...' ;;
        fr:gvisor_installing) fmt='Installation de gVisor (runsc)...' ;;
        bn:gvisor_installing) fmt='gVisor (runsc) ইনস্টল হচ্ছে...' ;;
        pt:gvisor_installing) fmt='A instalar gVisor (runsc)...' ;;
        ru:gvisor_installing) fmt='Установка gVisor (runsc)...' ;;
        en:gvisor_registering) fmt='Registering gVisor (runsc %s) with Docker...' ;;
        de:gvisor_registering) fmt='Registriere gVisor (runsc %s) bei Docker...' ;;
        vi:gvisor_registering) fmt='Đang đăng ký gVisor (runsc %s) với Docker...' ;;
        pl:gvisor_registering) fmt='Rejestrowanie gVisor (runsc %s) w Dockerze...' ;;
        zh:gvisor_registering) fmt='正在向 Docker 注册 gVisor (runsc %s)...' ;;
        hi:gvisor_registering) fmt='Docker के साथ gVisor (runsc %s) पंजीकृत किया जा रहा है...' ;;
        es:gvisor_registering) fmt='Registrando gVisor (runsc %s) en Docker...' ;;
        fr:gvisor_registering) fmt='Enregistrement de gVisor (runsc %s) auprès de Docker...' ;;
        bn:gvisor_registering) fmt='Docker-এ gVisor (runsc %s) নিবন্ধিত হচ্ছে...' ;;
        pt:gvisor_registering) fmt='A registar gVisor (runsc %s) no Docker...' ;;
        ru:gvisor_registering) fmt='Регистрация gVisor (runsc %s) в Docker...' ;;
        en:gvisor_fallback_warn) fmt='Warning: gVisor setup skipped or incomplete. The sandboxes run with runc.' ;;
        de:gvisor_fallback_warn) fmt='Warnung: gVisor-Einrichtung übersprungen oder unvollständig. Die Sandboxen laufen mit runc.' ;;
        vi:gvisor_fallback_warn) fmt='Cảnh báo: thiết lập gVisor bị bỏ qua hoặc chưa hoàn tất. Hộp cát sẽ chạy bằng runc.' ;;
        pl:gvisor_fallback_warn) fmt='Ostrzeżenie: konfiguracja gVisor pominięta lub niepełna. Piaskownice będą działać na runc.' ;;
        zh:gvisor_fallback_warn) fmt='警告：gVisor 配置已跳过或未完成。沙箱将使用 runc 运行。' ;;
        hi:gvisor_fallback_warn) fmt='चेतावनी: gVisor सेटअप छोड़ा गया या अधूरा रहा। सैंडबॉक्स runc के साथ चलेंगे।' ;;
        es:gvisor_fallback_warn) fmt='Aviso: configuración de gVisor omitida o incompleta. Los entornos aislados usarán runc.' ;;
        fr:gvisor_fallback_warn) fmt='Avertissement : configuration de gVisor ignorée ou incomplète. Les bacs à sable utiliseront runc.' ;;
        bn:gvisor_fallback_warn) fmt='সতর্কতা: gVisor সেটআপ বাদ পড়েছে বা অসম্পূর্ণ। স্যান্ডবক্স runc দিয়ে চলবে।' ;;
        pt:gvisor_fallback_warn) fmt='Aviso: configuração do gVisor ignorada ou incompleta. As sandboxes usarão runc.' ;;
        ru:gvisor_fallback_warn) fmt='Предупреждение: настройка gVisor пропущена или не завершена. Песочницы будут работать на runc.' ;;
        en:installing_local) fmt='==> Installing locally built rueckgrat-agent...' ;;
        de:installing_local) fmt='==> Installiere lokal gebauten rueckgrat-agent...' ;;
        vi:installing_local) fmt='==> Đang cài đặt rueckgrat-agent biên dịch cục bộ...' ;;
        pl:installing_local) fmt='==> Instalowanie lokalnie zbudowanego rueckgrat-agent...' ;;
        zh:installing_local) fmt='==> 正在安装本地构建的 rueckgrat-agent...' ;;
        hi:installing_local) fmt='==> स्थानीय रूप से निर्मित rueckgrat-agent इंस्टॉल हो रहा है...' ;;
        es:installing_local) fmt='==> Instalando rueckgrat-agent compilado localmente...' ;;
        fr:installing_local) fmt='==> Installation du rueckgrat-agent compilé localement...' ;;
        bn:installing_local) fmt='==> স্থানীয়ভাবে নির্মিত rueckgrat-agent ইনস্টল হচ্ছে...' ;;
        pt:installing_local) fmt='==> A instalar rueckgrat-agent compilado localmente...' ;;
        ru:installing_local) fmt='==> Установка локально собранного rueckgrat-agent...' ;;
        en:installing_systemd) fmt='==> Installing systemd unit...' ;;
        de:installing_systemd) fmt='==> Installiere systemd-Unit...' ;;
        vi:installing_systemd) fmt='==> Đang cài đặt dịch vụ systemd...' ;;
        pl:installing_systemd) fmt='==> Instalowanie usługi systemd...' ;;
        zh:installing_systemd) fmt='==> 正在安装 systemd 服务单元...' ;;
        hi:installing_systemd) fmt='==> systemd यूनिट इंस्टॉल हो रही है...' ;;
        es:installing_systemd) fmt='==> Instalando unidad systemd...' ;;
        fr:installing_systemd) fmt='==> Installation de l'\''unité systemd...' ;;
        bn:installing_systemd) fmt='==> systemd ইউনিট ইনস্টল হচ্ছে...' ;;
        pt:installing_systemd) fmt='==> A instalar unidade systemd...' ;;
        ru:installing_systemd) fmt='==> Установка службы systemd...' ;;
        en:ready) fmt='Ready — open https://%s:%s in your browser.' ;;
        de:ready) fmt='Fertig — öffne https://%s:%s im Browser.' ;;
        vi:ready) fmt='Sẵn sàng — mở https://%s:%s trong trình duyệt của bạn.' ;;
        pl:ready) fmt='Gotowe — otwórz https://%s:%s w przeglądarce.' ;;
        zh:ready) fmt='就绪 — 请在浏览器中打开 https://%s:%s。' ;;
        hi:ready) fmt='तैयार — अपने ब्राउज़र में https://%s:%s खोलें।' ;;
        es:ready) fmt='Listo — abre https://%s:%s en tu navegador.' ;;
        fr:ready) fmt='Prêt — ouvrez https://%s:%s dans votre navigateur.' ;;
        bn:ready) fmt='প্রস্তুত — আপনার ব্রাউজারে https://%s:%s খুলুন।' ;;
        pt:ready) fmt='Pronto — abra https://%s:%s no seu navegador.' ;;
        ru:ready) fmt='Готово — откройте https://%s:%s в браузере.' ;;
        *) fmt="${key}" ;;
    esac
    # shellcheck disable=SC2059
    printf "${fmt}\n" "$@"
}

AGENT_BIN="/usr/local/bin/rueckgrat-agent"
UNINSTALL_BIN="/usr/local/bin/rueckgrat-agent-uninstall"
DATA_DIR="/var/lib/rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
AGENT_PORT="${RUECKGRAT_AGENT_PORT:-8443}"
RELEASE_URL="${RUECKGRAT_AGENT_URL:-}"
RELEASE_SHA256="${RUECKGRAT_AGENT_SHA256:-}"
RELEASE_TAG="${RUECKGRAT_AGENT_TAG:-}"
REPO="${RUECKGRAT_REPO:-tanzfisch/Rueckgrat}"
# empty when the script is piped into bash (curl ... | sudo bash)
SCRIPT_PATH="${BASH_SOURCE[0]:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --lang)
            [[ $# -ge 2 ]] || { msg unknown_opt "$1" >&2; exit 1; }
            _l="$(rg_normalize_lang "$2")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift 2
            ;;
        --lang=*)
            _l="$(rg_normalize_lang "${1#--lang=}")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift
            ;;
        -h|--help)
            msg usage
            exit 0
            ;;
        *)
            msg unknown_opt "$1" >&2
            msg usage >&2
            exit 1
            ;;
    esac
done

TMP_DIR=""
cleanup() {
    if [[ -n "${TMP_DIR}" ]]; then
        rm -rf "${TMP_DIR}"
    fi
}
trap cleanup EXIT

require_download_tools() {
    local tool
    for tool in curl sha256sum; do
        if ! command -v "${tool}" >/dev/null 2>&1; then
            msg need_tool "${tool}" >&2
            exit 1
        fi
    done
}

# download_agent <url> <sha256 or empty>
download_agent() {
    local url="$1"
    local expected="$2"
    require_download_tools
    TMP_DIR="$(mktemp -d)"
    msg downloading "rueckgrat-agent" "${url}"
    if ! curl -fsSL "${url}" -o "${TMP_DIR}/rueckgrat-agent"; then
        msg download_failed "rueckgrat-agent" "${url}" >&2
        exit 1
    fi
    if [[ -n "${expected}" ]]; then
        msg checking_sha
        if ! echo "${expected}  ${TMP_DIR}/rueckgrat-agent" | sha256sum -c --quiet -; then
            msg sha_failed "${url}" >&2
            exit 1
        fi
    fi
    install -m 0755 "${TMP_DIR}/rueckgrat-agent" "${AGENT_BIN}"
}

# download the prebuilt binary and its .sha256 from a GitHub release
download_release_agent() {
    local arch name url expected
    arch="$(uname -m)"
    case "${arch}" in
        x86_64|aarch64) ;;
        *)
            msg unsupported_arch "${arch}" >&2
            exit 1
            ;;
    esac
    name="rueckgrat-agent-linux-${arch}"
    if [[ -n "${RELEASE_TAG}" ]]; then
        url="https://github.com/${REPO}/releases/download/${RELEASE_TAG}/${name}"
    else
        url="https://github.com/${REPO}/releases/latest/download/${name}"
    fi
    require_download_tools
    TMP_DIR="$(mktemp -d)"
    msg downloading "${name}" "${url}"
    if ! curl -fsSL "${url}" -o "${TMP_DIR}/${name}"; then
        msg download_failed "${name}" "${url}" >&2
        exit 1
    fi
    if ! curl -fsSL "${url}.sha256" -o "${TMP_DIR}/${name}.sha256"; then
        msg checksum_dl_failed "${url}.sha256" >&2
        exit 1
    fi
    expected="$(awk 'NR == 1 { print $1 }' "${TMP_DIR}/${name}.sha256")"
    if [[ ! "${expected}" =~ ^[0-9a-fA-F]{64}$ ]]; then
        msg checksum_invalid "${url}.sha256" >&2
        exit 1
    fi
    msg checking_sha
    if ! echo "${expected}  ${TMP_DIR}/${name}" | sha256sum -c --quiet -; then
        msg sha_failed "${name}" >&2
        exit 1
    fi
    install -m 0755 "${TMP_DIR}/${name}" "${AGENT_BIN}"
}

if [[ "$(id -u)" -ne 0 ]]; then
    msg need_root >&2
    exit 1
fi

msg checking_docker
if ! command -v docker >/dev/null 2>&1; then
    msg installing_docker
    if ! command -v curl >/dev/null 2>&1; then
        msg need_curl_docker >&2
        exit 1
    fi
    curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

if command -v nvidia-smi >/dev/null 2>&1; then
    msg checking_nvidia
    if ! command -v nvidia-ctk >/dev/null 2>&1; then
        msg warn_nvidia_ctk
    fi
fi

# gVisor (runsc): the hub runs the contacts' sandbox containers in it (HUB_SANDBOX_RUNTIME), so root in a sandbox
# (sudo) stays away from the host's kernel. From gVisor's apt repository (https://gvisor.dev/docs/user_guide/install/),
# registered with Docker with --allow-suid (sudo in a sandbox needs its setuid bit, which gVisor ignores without it).
# Without it the hub runs the sandboxes with runc and says so in its log, so a failure here never stops the install.
GVISOR_ARGS="--allow-suid"

gvisor_registered() {
    docker info --format '{{json .Runtimes.runsc}}' 2>/dev/null | grep -q -- "\"${GVISOR_ARGS}\""
}

install_gvisor() {
    msg checking_gvisor
    if ! command -v docker >/dev/null 2>&1; then
        msg gvisor_fallback_warn
        return 0
    fi
    if gvisor_registered; then
        msg gvisor_ok
        return 0
    fi
    if ! command -v runsc >/dev/null 2>&1; then
        local distro="" arch
        if [[ -f /etc/os-release ]]; then
            . /etc/os-release
            distro="${ID:-} ${ID_LIKE:-}"
        fi
        arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
        if [[ ! "$distro" =~ debian|ubuntu ]] || ! command -v apt-get >/dev/null 2>&1; then
            msg gvisor_fallback_warn
            return 0
        fi
        case "${arch}" in
            amd64|arm64|x86_64|aarch64) ;;
            *)
                msg gvisor_fallback_warn
                return 0
                ;;
        esac
        msg gvisor_installing
        local keyring=/usr/share/keyrings/gvisor-archive-keyring.gpg tmp
        tmp="$(mktemp -d)"
        if ! { apt-get install -y ca-certificates curl gnupg >/dev/null \
                && curl -fsSL https://gvisor.dev/archive.key -o "$tmp/key.asc" \
                && gpg --batch --yes --dearmor -o "$tmp/keyring.gpg" "$tmp/key.asc"; }; then
            rm -rf "$tmp"
            msg gvisor_fallback_warn
            return 0
        fi
        mkdir -p /usr/share/keyrings
        cp "$tmp/keyring.gpg" "$keyring"
        chmod 644 "$keyring"
        echo "deb [arch=$(dpkg --print-architecture) signed-by=$keyring] https://storage.googleapis.com/gvisor/releases release main" > /etc/apt/sources.list.d/gvisor.list
        rm -rf "$tmp"
        if ! { apt-get update -y >/dev/null && apt-get install -y runsc; }; then
            msg gvisor_fallback_warn
            return 0
        fi
    fi

    # "runsc install" writes the runtime to /etc/docker/daemon.json (its runtimeArgs replaced, the rest kept),
    # a reload of Docker reads it, running containers keep running
    msg gvisor_registering "${GVISOR_ARGS}"
    if ! runsc install -- ${GVISOR_ARGS}; then
        msg gvisor_fallback_warn
        return 0
    fi
    systemctl reload docker || systemctl restart docker || true
    if gvisor_registered; then
        msg gvisor_ok
    else
        msg gvisor_fallback_warn
    fi
}

install_gvisor || msg gvisor_fallback_warn

mkdir -p "${DATA_DIR}"

if [[ -n "${RELEASE_URL}" ]]; then
    download_agent "${RELEASE_URL}" "${RELEASE_SHA256}"
elif [[ -n "${SCRIPT_PATH}" && -f "${SCRIPT_PATH}" && -x "$(dirname "${SCRIPT_PATH}")/build/rueckgrat-agent" ]]; then
    msg installing_local
    install -m 0755 "$(dirname "${SCRIPT_PATH}")/build/rueckgrat-agent" "${AGENT_BIN}"
else
    download_release_agent
fi

install_uninstaller() {
    local local_script=""
    if [[ -n "${SCRIPT_PATH}" && -f "$(dirname "${SCRIPT_PATH}")/uninstall.sh" ]]; then
        local_script="$(dirname "${SCRIPT_PATH}")/uninstall.sh"
        install -m 0755 "${local_script}" "${UNINSTALL_BIN}"
        return 0
    fi
    if command -v curl >/dev/null 2>&1; then
        local ref="${RELEASE_TAG:-master}"
        local url="https://raw.githubusercontent.com/${REPO}/${ref}/rueckgrat/agent/uninstall.sh"
        local tmp_u
        tmp_u="$(mktemp)"
        if curl -fsSL "${url}" -o "${tmp_u}"; then
            install -m 0755 "${tmp_u}" "${UNINSTALL_BIN}"
            rm -f "${tmp_u}"
            return 0
        fi
        rm -f "${tmp_u}"
    fi
    echo "Warning: could not install ${UNINSTALL_BIN}; you can still run uninstall.sh from GitHub." >&2
    return 0
}
install_uninstaller

msg installing_systemd
cat <<UNIT > "${SERVICE_FILE}"
[Unit]
Description=Rueckgrat Node Agent
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=${AGENT_BIN} --data-dir ${DATA_DIR} --port ${AGENT_PORT}
Restart=always
RestartSec=3
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable rueckgrat-agent
systemctl restart rueckgrat-agent

HOST_IP="$(hostname -I | awk '{print $1}')"
echo ""
msg ready "${HOST_IP}" "${AGENT_PORT}"
