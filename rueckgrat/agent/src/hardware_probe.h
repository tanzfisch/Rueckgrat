#pragma once

#include <cstdint>
#include <mutex>
#include <optional>
#include <filesystem>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "command_runner.h"

namespace rueckgrat::agent {

class HardwareProbe {
public:
    struct GpuInfo {
        std::string name;
        uint64_t vramTotalMb = 0;
        uint64_t vramFreeMb = 0;
        std::optional<uint64_t> vramUsedMb;      // live, empty when the GPU does not report it
        std::optional<double> utilizationPct;    // live GPU utilization in percent, empty when not reported

        nlohmann::json toJson() const;
        static GpuInfo fromJson(const nlohmann::json& data);
    };

    struct Snapshot {
        uint32_t cpuCores = 0;
        std::optional<double> cpuGflops;          // multi-core FP32 GFLOPS measured once per agent process, empty when not measured
        uint64_t ramTotalMb = 0;
        uint64_t ramFreeMb = 0;
        std::optional<double> cpuUtilizationPct;  // live CPU utilization in percent since the previous probe, empty on the first
        uint64_t diskTotalGb = 0;
        uint64_t diskFreeGb = 0;
        std::vector<GpuInfo> gpus;
        std::string cudaVersion;
        std::string amdGfx;
        std::string arch;

        nlohmann::json toJson() const;
        static Snapshot fromJson(const nlohmann::json& data);
    };

    explicit HardwareProbe(const CommandRunner& runner,
                           std::filesystem::path diskPath = "/",
                           std::filesystem::path drmPath = "/sys/class/drm",
                           std::filesystem::path kfdTopologyPath = "/sys/class/kfd/kfd/topology/nodes",
                           std::filesystem::path procStatPath = "/proc/stat");

    Snapshot probe() const;

    static std::string parseCudaVersion(const std::string& nvidiaSmiOutput);
    static std::string parseAmdGfxTargetVersion(uint64_t targetVersion);
    static std::string normalizeArch(const std::string& machine);
    static std::string detectArch();
    // Multi-core FP32 GFLOPS micro-benchmark; measured on the first call and cached for the lifetime of the process
    static double cpuGflops();

private:
    void probeMemory(Snapshot& snapshot) const;
    void probeCpu(Snapshot& snapshot) const;
    void probeDisk(Snapshot& snapshot) const;
    void probeGpus(Snapshot& snapshot) const;
    void probeNvidiaGpus(Snapshot& snapshot) const;
    void probeAmdGpus(Snapshot& snapshot) const;
    CommandRunner::Result runNvidiaSmi(const std::vector<std::string>& query) const;
    std::string probeCudaVersion() const;
    std::string probeAmdGfx() const;

    const CommandRunner& m_runner;
    std::filesystem::path m_diskPath;
    std::filesystem::path m_drmPath;
    std::filesystem::path m_kfdTopologyPath;
    std::filesystem::path m_procStatPath;
    // CPU time counters of the previous probe (idle includes iowait), to compute the utilization between two probes
    mutable std::mutex m_cpuMutex;
    mutable std::optional<uint64_t> m_prevCpuIdle;
    mutable std::optional<uint64_t> m_prevCpuTotal;
    mutable std::optional<double> m_lastCpuUtilizationPct;
};

} // namespace rueckgrat::agent
