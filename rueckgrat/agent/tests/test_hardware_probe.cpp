#include "hardware_probe.h"
#include <chrono>
#include <fstream>
#include "test_helpers.h"

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

namespace {
// The probe runs nvidia-smi through timeout(1); the mocks answer nvidia-smi itself.
std::vector<std::string> withoutTimeout(std::vector<std::string> args) {
    if (args.size() >= 3 && args[0] == "timeout" && args[2] == "nvidia-smi") {
        args.erase(args.begin(), args.begin() + 2);
    }
    return args;
}
}

int main() {
    MockCommandRunner gpuRunner([](const std::vector<std::string>& rawArgs, const std::filesystem::path&) {
        const auto args = withoutTimeout(rawArgs);
        if (args.size() == 1 && args[0] == "nvidia-smi") {
            return CommandRunner::Result{
                0,
                "| NVIDIA-SMI 570.86.10    Driver Version: 570.86.10    CUDA Version: 12.8     |\n"
            };
        }
        if (!args.empty() && args[0] == "nvidia-smi") {
            return CommandRunner::Result{
                0,
                "0, NVIDIA GeForce RTX 4090, 37, 3564, 24564, 21000\n1, NVIDIA GeForce RTX 3090, [N/A], 6576, 24576, 18000\n"
            };
        }
        return CommandRunner::Result{1, {}};
    });

    HardwareProbe probe(gpuRunner, "/", "/nonexistent-drm-dir");
    const auto gflopsStart = std::chrono::steady_clock::now();
    const auto snap = probe.probe();                                  // first hardware collection runs the GFLOPS benchmark
    const double gflopsFirstProbeMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - gflopsStart).count();
    EXPECT_TRUE(snap.cpuCores > 0);
    EXPECT_TRUE(snap.ramTotalMb > 0);
    EXPECT_TRUE(snap.diskTotalGb > 0);
    EXPECT_EQ(snap.gpus.size(), 2u);
    if (snap.gpus.size() == 2u) {
        EXPECT_EQ(snap.gpus[0].name, "NVIDIA GeForce RTX 4090");
        EXPECT_EQ(snap.gpus[0].vramTotalMb, 24564u);
        EXPECT_EQ(snap.gpus[0].vramFreeMb, 21000u);
        EXPECT_EQ(snap.gpus[1].name, "NVIDIA GeForce RTX 3090");
        EXPECT_TRUE(snap.gpus[0].utilizationPct.has_value() && *snap.gpus[0].utilizationPct == 37.0);
        EXPECT_TRUE(snap.gpus[0].vramUsedMb.has_value() && *snap.gpus[0].vramUsedMb == 3564u);
        EXPECT_TRUE(!snap.gpus[1].utilizationPct.has_value());
        EXPECT_TRUE(snap.gpus[1].vramUsedMb.has_value() && *snap.gpus[1].vramUsedMb == 6576u);
    }
    {
        const auto json = snap.toJson()["gpus"];
        EXPECT_EQ(json[0]["utilization_pct"].get<double>(), 37.0);
        EXPECT_EQ(json[0]["vram_used_mb"].get<uint64_t>(), 3564u);
        EXPECT_TRUE(json[1]["utilization_pct"].is_null());
        const auto back = HardwareProbe::Snapshot::fromJson(snap.toJson());
        EXPECT_TRUE(back.gpus[0].utilizationPct.has_value() && *back.gpus[0].utilizationPct == 37.0);
        EXPECT_TRUE(!back.gpus[1].utilizationPct.has_value());
        EXPECT_TRUE(back.gpus[1].vramUsedMb.has_value() && *back.gpus[1].vramUsedMb == 6576u);
    }

    EXPECT_EQ(snap.cudaVersion, "12.8");

    EXPECT_EQ(HardwareProbe::parseCudaVersion(
        "| NVIDIA-SMI 580.65.06    Driver Version: 580.65.06    CUDA Version: 13.0     |\n"), "13.0");
    EXPECT_EQ(HardwareProbe::parseCudaVersion("CUDA Version: 12.6"), "12.6");
    EXPECT_EQ(HardwareProbe::parseCudaVersion("CUDA Version: N/A"), "");
    EXPECT_EQ(HardwareProbe::parseCudaVersion("no driver info"), "");
    EXPECT_EQ(HardwareProbe::parseCudaVersion(""), "");

    const auto roundTrip = HardwareProbe::Snapshot::fromJson(snap.toJson());
    EXPECT_EQ(roundTrip.cpuCores, snap.cpuCores);
    EXPECT_EQ(roundTrip.ramTotalMb, snap.ramTotalMb);
    EXPECT_EQ(roundTrip.gpus.size(), 2u);
    EXPECT_EQ(roundTrip.cudaVersion, "12.8");
    EXPECT_EQ(HardwareProbe::Snapshot::fromJson(nlohmann::json::object()).cudaVersion, "");

    MockCommandRunner noGpuRunner([](const std::vector<std::string>&, const std::filesystem::path&) {
        return CommandRunner::Result{127, "nvidia-smi: not found"};
    });
    HardwareProbe noGpuProbe(noGpuRunner, "/", "/nonexistent-drm-dir");
    const auto noGpuSnap = noGpuProbe.probe();
    EXPECT_EQ(noGpuSnap.gpus.size(), 0u);
    EXPECT_EQ(noGpuSnap.cudaVersion, "");

    EXPECT_TRUE(!snap.arch.empty());
    EXPECT_EQ(snap.arch, HardwareProbe::detectArch());
    EXPECT_EQ(HardwareProbe::Snapshot::fromJson(snap.toJson()).arch, snap.arch);
    EXPECT_EQ(HardwareProbe::normalizeArch("amd64"), "x86_64");
    EXPECT_EQ(HardwareProbe::normalizeArch("X86_64"), "x86_64");
    EXPECT_EQ(HardwareProbe::normalizeArch("arm64"), "aarch64");
    EXPECT_EQ(HardwareProbe::normalizeArch("aarch64"), "aarch64");


    // AMD GPU detection via sysfs + lspci
    TempDir fakeDrm("hw-amd");
    const auto cardDev = fakeDrm.path() / "card0" / "device";
    std::filesystem::create_directories(cardDev);
    {
        std::ofstream(cardDev / "vendor") << "0x1002\n";
        std::ofstream(cardDev / "mem_info_vram_total") << "25753026560\n";
        std::ofstream(cardDev / "mem_info_vram_used") << "1073741824\n";
        std::ofstream(cardDev / "gpu_busy_percent") << "42\n";
        std::ofstream(cardDev / "uevent") << "DRIVER=amdgpu\nPCI_ID=1002:744C\nPCI_SLOT_NAME=0000:03:00.0\n";
    }
    MockCommandRunner amdRunner([](const std::vector<std::string>& args, const std::filesystem::path&) {
        if (args.size() == 3 && args[0] == "lspci" && args[1] == "-s" && args[2] == "0000:03:00.0") {
            return CommandRunner::Result{
                0,
                "03:00.0 VGA compatible controller: Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XTX]\n"
            };
        }
        return CommandRunner::Result{127, {}};
    });
    HardwareProbe amdProbe(amdRunner, "/", fakeDrm.path());
    const auto amdSnap = amdProbe.probe();
    EXPECT_EQ(amdSnap.gpus.size(), 1u);
    if (amdSnap.gpus.size() == 1u) {
        EXPECT_TRUE(amdSnap.gpus[0].name.find("Radeon RX 7900 XTX") != std::string::npos);
        EXPECT_EQ(amdSnap.gpus[0].vramTotalMb, 24560u);
        EXPECT_EQ(amdSnap.gpus[0].vramFreeMb, 23536u);
        EXPECT_TRUE(amdSnap.gpus[0].vramUsedMb.has_value() && *amdSnap.gpus[0].vramUsedMb == 1024u);
        EXPECT_TRUE(amdSnap.gpus[0].utilizationPct.has_value() && *amdSnap.gpus[0].utilizationPct == 42.0);
    }

    // AMD without gpu_busy_percent: utilization stays unknown (null in json), VRAM still reported
    std::filesystem::remove(cardDev / "gpu_busy_percent");
    const auto amdNoBusy = amdProbe.probe();
    EXPECT_EQ(amdNoBusy.gpus.size(), 1u);
    if (amdNoBusy.gpus.size() == 1u) {
        EXPECT_TRUE(!amdNoBusy.gpus[0].utilizationPct.has_value());
        EXPECT_TRUE(amdNoBusy.toJson()["gpus"][0]["utilization_pct"].is_null());
        EXPECT_EQ(amdNoBusy.gpus[0].vramFreeMb, 23536u);
    }
    // AMD without mem_info_vram_used: used stays unknown
    std::filesystem::remove(cardDev / "mem_info_vram_used");
    const auto amdNoUsed = amdProbe.probe();
    EXPECT_EQ(amdNoUsed.gpus.size(), 1u);
    if (amdNoUsed.gpus.size() == 1u) {
        EXPECT_TRUE(!amdNoUsed.gpus[0].vramUsedMb.has_value());
    }

    // Older nvidia-smi output (name,total,free) still parses; live fields unknown
    MockCommandRunner legacyRunner([](const std::vector<std::string>& rawArgs, const std::filesystem::path&) {
        const auto args = withoutTimeout(rawArgs);
        if (args.size() > 1 && args[0] == "nvidia-smi") {
            return CommandRunner::Result{0, "NVIDIA T4, 15360, 15000\n"};
        }
        return CommandRunner::Result{1, {}};
    });
    HardwareProbe legacyProbe(legacyRunner, "/", "/nonexistent-drm-dir");
    const auto legacySnap = legacyProbe.probe();
    EXPECT_EQ(legacySnap.gpus.size(), 1u);
    if (legacySnap.gpus.size() == 1u) {
        EXPECT_EQ(legacySnap.gpus[0].name, "NVIDIA T4");
        EXPECT_EQ(legacySnap.gpus[0].vramFreeMb, 15000u);
        EXPECT_TRUE(!legacySnap.gpus[0].utilizationPct.has_value());
        EXPECT_TRUE(legacySnap.gpus[0].vramUsedMb.has_value() && *legacySnap.gpus[0].vramUsedMb == 360u);
    }

    // nvidia-smi query runs under a timeout
    bool sawTimeout = false;
    MockCommandRunner timeoutRunner([&sawTimeout](const std::vector<std::string>& args, const std::filesystem::path&) {
        if (args.size() >= 3 && args[0] == "timeout" && args[2] == "nvidia-smi") {
            sawTimeout = true;
        }
        return CommandRunner::Result{124, {}};
    });
    HardwareProbe timeoutProbe(timeoutRunner, "/", "/nonexistent-drm-dir");
    EXPECT_EQ(timeoutProbe.probe().gpus.size(), 0u);
    EXPECT_TRUE(sawTimeout);

    // no timeout(1): falls back to running nvidia-smi directly
    MockCommandRunner noTimeoutRunner([](const std::vector<std::string>& args, const std::filesystem::path&) {
        if (!args.empty() && args[0] == "timeout") {
            return CommandRunner::Result{127, {}};
        }
        if (args.size() > 1 && args[0] == "nvidia-smi") {
            return CommandRunner::Result{0, "0, NVIDIA L4, 5, 100, 23034, 22934\n"};
        }
        return CommandRunner::Result{1, {}};
    });
    HardwareProbe noTimeoutProbe(noTimeoutRunner, "/", "/nonexistent-drm-dir");
    const auto noTimeoutSnap = noTimeoutProbe.probe();
    EXPECT_EQ(noTimeoutSnap.gpus.size(), 1u);
    if (noTimeoutSnap.gpus.size() == 1u) {
        EXPECT_EQ(noTimeoutSnap.gpus[0].name, "NVIDIA L4");
        EXPECT_TRUE(noTimeoutSnap.gpus[0].utilizationPct.has_value() && *noTimeoutSnap.gpus[0].utilizationPct == 5.0);
    }

    // #332 AMD gfx_target_version parsing and KFD topology probing
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(0), "");
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(120000), "gfx1200");
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(120001), "gfx1201");
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(110000), "gfx1100");
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(100300), "gfx1030");
    EXPECT_EQ(HardwareProbe::parseAmdGfxTargetVersion(90010), "gfx90a");
    {
        TempDir kfdTmp("rg_hw_kfd");
        std::filesystem::create_directories(kfdTmp.path() / "drm/card0/device");
        { std::ofstream(kfdTmp.path() / "drm/card0/device/vendor") << "0x1002\n"; }
        { std::ofstream(kfdTmp.path() / "drm/card0/device/mem_info_vram_total") << (16ULL * 1024 * 1024 * 1024) << "\n"; }
        { std::ofstream(kfdTmp.path() / "drm/card0/device/mem_info_vram_used") << (512ULL * 1024 * 1024) << "\n"; }
        std::filesystem::create_directories(kfdTmp.path() / "kfd/0");
        { std::ofstream(kfdTmp.path() / "kfd/0/properties") << "cpu_cores_count 8\ngfx_target_version 0\n"; }
        std::filesystem::create_directories(kfdTmp.path() / "kfd/1");
        { std::ofstream(kfdTmp.path() / "kfd/1/properties") << "simd_count 32\ngfx_target_version 120000\n"; }
        MockCommandRunner amdRunner([](const std::vector<std::string>&, const std::filesystem::path&) {
            return CommandRunner::Result{1, {}};
        });
        HardwareProbe amdProbe(amdRunner, "/", kfdTmp.path() / "drm", kfdTmp.path() / "kfd");
        const auto amdSnap = amdProbe.probe();
        EXPECT_EQ(amdSnap.gpus.size(), 1u);
        EXPECT_EQ(amdSnap.amdGfx, "gfx1200");
        const auto amdRt = HardwareProbe::Snapshot::fromJson(amdSnap.toJson());
        EXPECT_EQ(amdRt.amdGfx, "gfx1200");
    }

    // CPU utilization: from the change of the /proc/stat counters between two probes
    {
        TempDir cpuTmp("rg_hw_cpu");
        const auto statPath = cpuTmp.path() / "stat";
        MockCommandRunner cpuRunner([](const std::vector<std::string>&, const std::filesystem::path&) {
            return CommandRunner::Result{1, {}};
        });
        { std::ofstream(statPath) << "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 50 0 50 400 0 0 0 0 0 0\n"; }
        HardwareProbe cpuProbe(cpuRunner, "/", "/nonexistent-drm-dir", "/nonexistent-kfd", statPath);
        const auto first = cpuProbe.probe();
        EXPECT_TRUE(!first.cpuUtilizationPct.has_value());          // no previous counters yet
        EXPECT_TRUE(first.toJson()["cpu_util_pct"].is_null());
        { std::ofstream(statPath) << "cpu  200 0 200 1000 0 0 0 0 0 0\ncpu0 100 0 100 500 0 0 0 0 0 0\n"; }
        const auto second = cpuProbe.probe();                        // +400 total, +200 idle -> 50%
        EXPECT_TRUE(second.cpuUtilizationPct.has_value() && *second.cpuUtilizationPct == 50.0);
        EXPECT_EQ(second.toJson()["cpu_util_pct"].get<double>(), 50.0);
        const auto same = cpuProbe.probe();                          // counters did not advance: last value kept
        EXPECT_TRUE(same.cpuUtilizationPct.has_value() && *same.cpuUtilizationPct == 50.0);
        const auto back = HardwareProbe::Snapshot::fromJson(second.toJson());
        EXPECT_TRUE(back.cpuUtilizationPct.has_value() && *back.cpuUtilizationPct == 50.0);
        EXPECT_TRUE(!HardwareProbe::Snapshot::fromJson(nlohmann::json::object()).cpuUtilizationPct.has_value());

        HardwareProbe missingStat(cpuRunner, "/", "/nonexistent-drm-dir", "/nonexistent-kfd", cpuTmp.path() / "missing");
        EXPECT_TRUE(!missingStat.probe().cpuUtilizationPct.has_value());
    }

    // CPU GFLOPS: measured once per process and cached, reported as cpu_gflops
    {
        const double first = HardwareProbe::cpuGflops();
        const auto cachedStart = std::chrono::steady_clock::now();
        const double second = HardwareProbe::cpuGflops();
        const auto t2 = std::chrono::steady_clock::now();
        const double secondMs = std::chrono::duration<double, std::milli>(t2 - cachedStart).count();
        std::cout << "cpu_gflops=" << first << " first_probe_ms=" << gflopsFirstProbeMs << " cached_call_ms=" << secondMs << "\n";
        EXPECT_TRUE(first > 0.0);
        EXPECT_EQ(second, first);
        EXPECT_TRUE(secondMs < 50.0);                                  // cached: no second benchmark
        EXPECT_TRUE(snap.cpuGflops.has_value() && *snap.cpuGflops == first);
        EXPECT_EQ(snap.toJson()["cpu_gflops"].get<double>(), first);
        const auto back = HardwareProbe::Snapshot::fromJson(snap.toJson());
        EXPECT_TRUE(back.cpuGflops.has_value() && *back.cpuGflops == first);
        EXPECT_TRUE(!HardwareProbe::Snapshot::fromJson(nlohmann::json::object()).cpuGflops.has_value());
        EXPECT_TRUE(HardwareProbe::Snapshot{}.toJson()["cpu_gflops"].is_null());
    }

    return g_failures == 0 ? 0 : 1;
}
