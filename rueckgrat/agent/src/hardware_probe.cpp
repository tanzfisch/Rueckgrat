#include "hardware_probe.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <mutex>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <sys/statvfs.h>
#include <thread>
#include <sys/utsname.h>

namespace rueckgrat::agent {

namespace {

constexpr const char* kNvidiaSmiTimeoutSeconds = "3";   // a hung nvidia-smi must not stall heartbeats

std::string trimCopy(std::string s) {
    const auto start = s.find_first_not_of(" \t\r\n");
    const auto end = s.find_last_not_of(" \t\r\n");
    if (start == std::string::npos) {
        return {};
    }
    return s.substr(start, end - start + 1);
}

std::vector<std::string> splitCsv(const std::string& line) {
    std::vector<std::string> fields;
    std::istringstream stream(line);
    std::string field;
    while (std::getline(stream, field, ',')) {
        fields.push_back(trimCopy(field));
    }
    if (!line.empty() && line.back() == ',') {
        fields.emplace_back();
    }
    return fields;
}

std::optional<uint64_t> parseUint(const std::string& text) {
    if (text.empty() || !std::isdigit(static_cast<unsigned char>(text.front()))) {
        return std::nullopt;   // e.g. "[N/A]" or "[Not Supported]"
    }
    try {
        return std::stoull(text);
    } catch (const std::exception&) {
        return std::nullopt;
    }
}

std::optional<double> parsePercent(const std::string& text) {
    const auto value = parseUint(text);
    if (!value.has_value()) {
        return std::nullopt;
    }
    return static_cast<double>(std::min<uint64_t>(*value, 100));
}

} // namespace

CommandRunner::Result HardwareProbe::runNvidiaSmi(const std::vector<std::string>& query) const {
    std::vector<std::string> args{"timeout", kNvidiaSmiTimeoutSeconds, "nvidia-smi"};
    args.insert(args.end(), query.begin(), query.end());
    auto result = m_runner.run(args);
    if (result.exitCode == 127) {
        // no timeout(1) on this system: run nvidia-smi directly
        args.erase(args.begin(), args.begin() + 2);
        result = m_runner.run(args);
    }
    return result;
}

nlohmann::json HardwareProbe::GpuInfo::toJson() const {
    // live fields are null when the GPU (or an older driver) does not report them
    return nlohmann::json{
        {"name", name},
        {"vram_total_mb", vramTotalMb},
        {"vram_free_mb", vramFreeMb},
        {"vram_used_mb", vramUsedMb.has_value() ? nlohmann::json(*vramUsedMb) : nlohmann::json(nullptr)},
        {"utilization_pct", utilizationPct.has_value() ? nlohmann::json(*utilizationPct) : nlohmann::json(nullptr)}
    };
}

HardwareProbe::GpuInfo HardwareProbe::GpuInfo::fromJson(const nlohmann::json& data) {
    GpuInfo info;
    if (data.is_object()) {
        info.name = data.value("name", std::string{});
        info.vramTotalMb = data.value("vram_total_mb", uint64_t{0});
        info.vramFreeMb = data.value("vram_free_mb", uint64_t{0});
        if (data.contains("vram_used_mb") && data["vram_used_mb"].is_number_unsigned()) {
            info.vramUsedMb = data["vram_used_mb"].get<uint64_t>();
        }
        if (data.contains("utilization_pct") && data["utilization_pct"].is_number()) {
            info.utilizationPct = data["utilization_pct"].get<double>();
        }
    }
    return info;
}

nlohmann::json HardwareProbe::Snapshot::toJson() const {
    nlohmann::json gpuArray = nlohmann::json::array();
    for (const auto& gpu : gpus) {
        gpuArray.push_back(gpu.toJson());
    }

    return nlohmann::json{
        {"cpu_cores", cpuCores},
        {"cpu_gflops", cpuGflops.has_value() ? nlohmann::json(*cpuGflops) : nlohmann::json(nullptr)},
        {"ram_total_mb", ramTotalMb},
        {"ram_free_mb", ramFreeMb},
        {"cpu_util_pct", cpuUtilizationPct.has_value() ? nlohmann::json(*cpuUtilizationPct) : nlohmann::json(nullptr)},
        {"disk_total_gb", diskTotalGb},
        {"disk_free_gb", diskFreeGb},
        {"gpus", std::move(gpuArray)},
        {"cuda_version", cudaVersion},
        {"amd_gfx", amdGfx},
        {"arch", arch}
    };
}

HardwareProbe::Snapshot HardwareProbe::Snapshot::fromJson(const nlohmann::json& data) {
    Snapshot snap;
    if (!data.is_object()) {
        return snap;
    }

    snap.cpuCores = data.value("cpu_cores", uint32_t{0});
    if (data.contains("cpu_gflops") && data["cpu_gflops"].is_number()) {
        snap.cpuGflops = data["cpu_gflops"].get<double>();
    }
    snap.ramTotalMb = data.value("ram_total_mb", uint64_t{0});
    snap.ramFreeMb = data.value("ram_free_mb", uint64_t{0});
    if (data.contains("cpu_util_pct") && data["cpu_util_pct"].is_number()) {
        snap.cpuUtilizationPct = data["cpu_util_pct"].get<double>();
    }
    snap.diskTotalGb = data.value("disk_total_gb", uint64_t{0});
    snap.diskFreeGb = data.value("disk_free_gb", uint64_t{0});

    if (data.contains("gpus") && data["gpus"].is_array()) {
        for (const auto& item : data["gpus"]) {
            snap.gpus.push_back(GpuInfo::fromJson(item));
        }
    }
    snap.cudaVersion = data.value("cuda_version", std::string{});
    snap.amdGfx = data.value("amd_gfx", std::string{});
    snap.arch = data.value("arch", std::string{});
    return snap;
}

namespace {

// FP32 multiply-add micro-benchmark: every thread keeps independent accumulators in registers and repeats
// x = x * m + a, so the result measures the FP32 throughput of all cores (clock, SIMD width and core count).
constexpr size_t kGflopsAccumulators = 8;
constexpr uint64_t kGflopsBlockIterations = 64;          // iterations between two clock reads
constexpr auto kGflopsWarmup = std::chrono::milliseconds(20);
constexpr auto kGflopsMeasure = std::chrono::milliseconds(150);

struct GflopsThreadResult {
    uint64_t flops = 0;
    float checksum = 0.0f;
};

// Runs the multiply-add loop until the deadline; returns the number of FP32 operations performed.
uint64_t runGflopsLoop(std::chrono::steady_clock::time_point deadline, float seed, float& checksum) {
    std::array<float, kGflopsAccumulators> x{};
    for (size_t i = 0; i < kGflopsAccumulators; ++i) {
        x[i] = seed + static_cast<float>(i) * 0.001f;
    }
    const float m = 0.9999999f;
    const float a = 0.0000001f;
    uint64_t iterations = 0;
    while (std::chrono::steady_clock::now() < deadline) {
        for (uint64_t k = 0; k < kGflopsBlockIterations; ++k) {
            for (size_t i = 0; i < kGflopsAccumulators; ++i) {
                x[i] = x[i] * m + a;
            }
        }
        iterations += kGflopsBlockIterations;
    }
    float sum = 0.0f;
    for (const float v : x) {
        sum += v;
    }
    checksum = sum;
    return iterations * kGflopsAccumulators * 2;   // one multiply and one add per accumulator update
}

double measureCpuGflops() {
    const unsigned int threadCount = std::max(1u, std::thread::hardware_concurrency());
    std::vector<GflopsThreadResult> results(threadCount);
    std::vector<std::thread> threads;
    threads.reserve(threadCount);
    std::chrono::steady_clock::time_point start;
    std::chrono::steady_clock::time_point end;
    try {
        // Warm-up brings the cores to their working clock before the timed run
        {
            const auto warmupEnd = std::chrono::steady_clock::now() + kGflopsWarmup;
            std::vector<std::thread> warmup;
            for (unsigned int t = 0; t < threadCount; ++t) {
                warmup.emplace_back([warmupEnd, t] {
                    float checksum = 0.0f;
                    runGflopsLoop(warmupEnd, 1.0f + static_cast<float>(t) * 0.01f, checksum);
                });
            }
            for (auto& th : warmup) {
                th.join();
            }
        }
        const auto deadline = std::chrono::steady_clock::now() + kGflopsMeasure;
        start = std::chrono::steady_clock::now();
        for (unsigned int t = 0; t < threadCount; ++t) {
            threads.emplace_back([&results, deadline, t] {
                auto& result = results[t];
                result.flops = runGflopsLoop(deadline, 1.0f + static_cast<float>(t) * 0.01f, result.checksum);
            });
        }
        for (auto& th : threads) {
            th.join();
        }
        end = std::chrono::steady_clock::now();
    } catch (const std::exception&) {
        for (auto& th : threads) {
            if (th.joinable()) {
                th.join();
            }
        }
        return 0.0;
    }
    // Keep the accumulators observable so the compiler cannot drop the loop
    volatile float sink = 0.0f;
    uint64_t totalFlops = 0;
    for (const auto& result : results) {
        sink = sink + result.checksum;
        totalFlops += result.flops;
    }
    (void)sink;
    const double seconds = std::chrono::duration<double>(end - start).count();
    if (seconds <= 0.0 || totalFlops == 0) {
        return 0.0;
    }
    return std::round(static_cast<double>(totalFlops) / (seconds * 1e9) * 10.0) / 10.0;
}

} // namespace

double HardwareProbe::cpuGflops() {
    static std::once_flag once;
    static double cached = 0.0;
    std::call_once(once, [] { cached = measureCpuGflops(); });
    return cached;
}

HardwareProbe::HardwareProbe(const CommandRunner& runner,
                             std::filesystem::path diskPath,
                             std::filesystem::path drmPath,
                             std::filesystem::path kfdTopologyPath,
                             std::filesystem::path procStatPath)
    : m_runner(runner),
      m_diskPath(std::move(diskPath)),
      m_drmPath(std::move(drmPath)),
      m_kfdTopologyPath(std::move(kfdTopologyPath)),
      m_procStatPath(std::move(procStatPath)) {}

HardwareProbe::Snapshot HardwareProbe::probe() const {
    Snapshot snapshot;
    snapshot.cpuCores = std::thread::hardware_concurrency();
    const double gflops = cpuGflops();
    if (gflops > 0.0) {
        snapshot.cpuGflops = gflops;
    }
    probeMemory(snapshot);
    probeCpu(snapshot);
    probeDisk(snapshot);
    probeGpus(snapshot);
    if (!snapshot.gpus.empty()) {
        snapshot.cudaVersion = probeCudaVersion();
        snapshot.amdGfx = probeAmdGfx();
    }
    snapshot.arch = detectArch();
    return snapshot;
}

void HardwareProbe::probeMemory(Snapshot& snapshot) const {
    std::ifstream meminfo("/proc/meminfo");
    if (!meminfo.is_open()) {
        return;
    }

    uint64_t totalKb = 0;
    uint64_t availableKb = 0;
    uint64_t freeKb = 0;

    std::string line;
    while (std::getline(meminfo, line)) {
        std::istringstream iss(line);
        std::string key;
        uint64_t value = 0;
        if (!(iss >> key >> value)) {
            continue;
        }
        if (key == "MemTotal:") {
            totalKb = value;
        } else if (key == "MemAvailable:") {
            availableKb = value;
        } else if (key == "MemFree:") {
            freeKb = value;
        }
    }

    snapshot.ramTotalMb = totalKb / 1024;
    snapshot.ramFreeMb = (availableKb > 0 ? availableKb : freeKb) / 1024;
}

void HardwareProbe::probeCpu(Snapshot& snapshot) const {
    // The aggregate "cpu" line of /proc/stat: user nice system idle iowait irq softirq steal ...
    std::ifstream stat(m_procStatPath);
    if (!stat.is_open()) {
        return;
    }
    std::string line;
    while (std::getline(stat, line)) {
        std::istringstream iss(line);
        std::string label;
        if (!(iss >> label) || label != "cpu") {
            continue;
        }
        uint64_t total = 0;
        uint64_t idle = 0;
        uint64_t value = 0;
        int field = 0;
        while (field < 8 && iss >> value) {
            total += value;
            if (field == 3 || field == 4) {   // idle, iowait
                idle += value;
            }
            ++field;
        }
        if (field < 4) {
            return;
        }
        std::lock_guard<std::mutex> lock(m_cpuMutex);
        if (m_prevCpuTotal.has_value() && total > *m_prevCpuTotal) {
            const uint64_t totalDelta = total - *m_prevCpuTotal;
            const uint64_t idleDelta = idle >= *m_prevCpuIdle ? idle - *m_prevCpuIdle : 0;
            const double busy = 1.0 - static_cast<double>(std::min(idleDelta, totalDelta)) / static_cast<double>(totalDelta);
            m_lastCpuUtilizationPct = std::round(std::clamp(busy, 0.0, 1.0) * 1000.0) / 10.0;
            m_prevCpuIdle = idle;
            m_prevCpuTotal = total;
        } else if (!m_prevCpuTotal.has_value()) {
            m_prevCpuIdle = idle;
            m_prevCpuTotal = total;
        }
        // counters that did not advance (two probes at once) keep the last utilization
        snapshot.cpuUtilizationPct = m_lastCpuUtilizationPct;
        return;
    }
}

void HardwareProbe::probeDisk(Snapshot& snapshot) const {
    struct statvfs stat{};
    if (::statvfs(m_diskPath.c_str(), &stat) != 0) {
        return;
    }

    const uint64_t blockSize = stat.f_frsize > 0 ? stat.f_frsize : stat.f_bsize;
    constexpr uint64_t kBytesPerGb = 1024ULL * 1024ULL * 1024ULL;
    snapshot.diskTotalGb = (static_cast<uint64_t>(stat.f_blocks) * blockSize) / kBytesPerGb;
    snapshot.diskFreeGb = (static_cast<uint64_t>(stat.f_bavail) * blockSize) / kBytesPerGb;
}

void HardwareProbe::probeGpus(Snapshot& snapshot) const {
    probeNvidiaGpus(snapshot);
    probeAmdGpus(snapshot);
}

std::string HardwareProbe::parseCudaVersion(const std::string& nvidiaSmiOutput) {
    static const std::string kMarker = "CUDA Version:";
    const auto marker = nvidiaSmiOutput.find(kMarker);
    if (marker == std::string::npos) {
        return {};
    }

    std::string rest = nvidiaSmiOutput.substr(marker + kMarker.size());
    const auto start = rest.find_first_not_of(" \t");
    if (start == std::string::npos) {
        return {};
    }
    rest = rest.substr(start);

    const auto end = rest.find_first_not_of("0123456789.");
    std::string version = end == std::string::npos ? rest : rest.substr(0, end);
    while (!version.empty() && version.back() == '.') {
        version.pop_back();
    }
    return version;
}

std::string HardwareProbe::probeCudaVersion() const {
    const auto result = m_runner.run({"nvidia-smi"});
    if (result.exitCode != 0) {
        return {};
    }
    return parseCudaVersion(result.output);
}

std::string HardwareProbe::parseAmdGfxTargetVersion(uint64_t targetVersion) {
    if (targetVersion == 0) {
        return {};
    }
    const uint64_t major = targetVersion / 10000;
    const uint64_t minor = (targetVersion / 100) % 100;
    const uint64_t stepping = targetVersion % 100;
    std::ostringstream oss;
    oss << "gfx" << major << std::hex << minor << stepping;
    return oss.str();
}

std::string HardwareProbe::probeAmdGfx() const {
    std::error_code ec;
    if (!std::filesystem::is_directory(m_kfdTopologyPath, ec)) {
        return {};
    }
    std::vector<std::filesystem::path> nodes;
    for (const auto& entry : std::filesystem::directory_iterator(m_kfdTopologyPath, ec)) {
        if (entry.is_directory(ec)) {
            nodes.push_back(entry.path());
        }
    }
    std::sort(nodes.begin(), nodes.end());
    for (const auto& nodeDir : nodes) {
        std::ifstream props(nodeDir / "properties");
        if (!props.is_open()) {
            continue;
        }
        std::string line;
        while (std::getline(props, line)) {
            std::istringstream iss(line);
            std::string key;
            uint64_t value = 0;
            if (iss >> key >> value && key == "gfx_target_version" && value > 0) {
                return parseAmdGfxTargetVersion(value);
            }
        }
    }
    return {};
}

void HardwareProbe::probeNvidiaGpus(Snapshot& snapshot) const {
    const auto result = runNvidiaSmi({
        "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,memory.free",
        "--format=csv,noheader,nounits"
    });
    if (result.exitCode != 0 || result.output.empty()) {
        return;
    }

    std::istringstream lines(result.output);
    std::string line;
    while (std::getline(lines, line)) {
        const auto fields = splitCsv(line);
        if (fields.size() < 3) {
            continue;
        }

        GpuInfo gpu;
        std::optional<uint64_t> used;
        std::optional<uint64_t> total;
        std::optional<uint64_t> free;
        if (fields.size() >= 6) {
            // index, name (may itself contain commas), utilization, used, total, free
            const size_t n = fields.size();
            gpu.name = fields[1];
            for (size_t i = 2; i + 4 < n; ++i) {
                gpu.name += ", " + fields[i];
            }
            gpu.utilizationPct = parsePercent(fields[n - 4]);
            used = parseUint(fields[n - 3]);
            total = parseUint(fields[n - 2]);
            free = parseUint(fields[n - 1]);
        } else {
            // older nvidia-smi output without live fields: name, total, free
            gpu.name = fields[0];
            total = parseUint(fields[1]);
            free = parseUint(fields[2]);
        }

        if (gpu.name.empty() || !total.has_value()) {
            continue;
        }
        gpu.vramTotalMb = *total;
        if (free.has_value()) {
            gpu.vramFreeMb = *free;
        } else if (used.has_value()) {
            gpu.vramFreeMb = *total > *used ? *total - *used : 0;
        }
        if (used.has_value()) {
            gpu.vramUsedMb = *used;
        } else if (free.has_value()) {
            gpu.vramUsedMb = *total > *free ? *total - *free : 0;
        }
        snapshot.gpus.push_back(std::move(gpu));
    }
}

void HardwareProbe::probeAmdGpus(Snapshot& snapshot) const {
    std::error_code ec;
    const std::filesystem::path& drmDir = m_drmPath;
    if (!std::filesystem::is_directory(drmDir, ec)) {
        return;
    }

    auto readTrimmed = [](const std::filesystem::path& filePath) -> std::string {
        std::ifstream in(filePath);
        if (!in.is_open()) {
            return {};
        }
        std::string value;
        std::getline(in, value);
        const auto start = value.find_first_not_of(" \t\r\n");
        const auto end = value.find_last_not_of(" \t\r\n");
        if (start == std::string::npos) {
            return {};
        }
        return value.substr(start, end - start + 1);
    };

    auto readUint64 = [&readTrimmed](const std::filesystem::path& filePath) -> uint64_t {
        const std::string s = readTrimmed(filePath);
        if (s.empty()) {
            return 0;
        }
        try {
            return std::stoull(s);
        } catch (...) {
            return 0;
        }
    };

    std::vector<std::filesystem::path> cards;
    for (const auto& entry : std::filesystem::directory_iterator(drmDir, ec)) {
        const std::string fname = entry.path().filename().string();
        if (fname.rfind("card", 0) != 0 || fname.size() <= 4) {
            continue;
        }
        const bool allDigits = std::all_of(fname.begin() + 4, fname.end(), [](unsigned char ch) {
            return std::isdigit(ch) != 0;
        });
        if (allDigits) {
            cards.push_back(entry.path());
        }
    }
    std::sort(cards.begin(), cards.end());

    for (const auto& cardPath : cards) {
        const auto deviceDir = cardPath / "device";
        std::string vendor = readTrimmed(deviceDir / "vendor");
        std::transform(vendor.begin(), vendor.end(), vendor.begin(), [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
        if (vendor != "0x1002") {
            continue;
        }

        std::string pciSlot;
        std::string pciId;
        {
            std::ifstream uevent(deviceDir / "uevent");
            std::string line;
            while (std::getline(uevent, line)) {
                if (line.rfind("PCI_SLOT_NAME=", 0) == 0) {
                    pciSlot = line.substr(14);
                } else if (line.rfind("PCI_ID=", 0) == 0) {
                    pciId = line.substr(7);
                }
            }
        }

        std::string name;
        if (!pciSlot.empty()) {
            const auto lspciRes = m_runner.run({"lspci", "-s", pciSlot});
            if (lspciRes.exitCode == 0 && !lspciRes.output.empty()) {
                std::istringstream iss(lspciRes.output);
                std::string firstLine;
                if (std::getline(iss, firstLine)) {
                    const auto colon = firstLine.find(": ");
                    if (colon != std::string::npos) {
                        name = firstLine.substr(colon + 2);
                    } else {
                        name = firstLine;
                    }
                    const auto end = name.find_last_not_of(" \t\r\n");
                    if (end != std::string::npos) {
                        name.erase(end + 1);
                    }
                }
            }
        }
        if (name.empty()) {
            name = pciId.empty() ? "AMD GPU" : ("AMD GPU (" + pciId + ")");
        }

        const uint64_t totalBytes = readUint64(deviceDir / "mem_info_vram_total");
        const std::string usedText = readTrimmed(deviceDir / "mem_info_vram_used");
        const uint64_t usedBytes = readUint64(deviceDir / "mem_info_vram_used");
        constexpr uint64_t kBytesPerMb = 1024ULL * 1024ULL;

        GpuInfo gpu;
        gpu.name = std::move(name);
        gpu.vramTotalMb = totalBytes / kBytesPerMb;
        gpu.vramFreeMb = (totalBytes > usedBytes) ? ((totalBytes - usedBytes) / kBytesPerMb) : 0;
        if (!usedText.empty() && totalBytes > 0) {
            gpu.vramUsedMb = usedBytes / kBytesPerMb;
        }
        const std::string busyText = readTrimmed(deviceDir / "gpu_busy_percent");
        gpu.utilizationPct = parsePercent(busyText);
        snapshot.gpus.push_back(std::move(gpu));
    }
}

std::string HardwareProbe::normalizeArch(const std::string& machine) {
    std::string arch = machine;
    std::transform(arch.begin(), arch.end(), arch.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    if (arch == "x86_64" || arch == "amd64" || arch == "x64") {
        return "x86_64";
    }
    if (arch == "aarch64" || arch == "arm64") {
        return "aarch64";
    }
    return arch;
}

std::string HardwareProbe::detectArch() {
    utsname info{};
    if (::uname(&info) != 0) {
        return {};
    }
    return normalizeArch(info.machine);
}

} // namespace rueckgrat::agent
