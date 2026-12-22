#include "hardware_probe.h"
#include <fstream>
#include "test_helpers.h"

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    MockCommandRunner gpuRunner([](const std::vector<std::string>& args, const std::filesystem::path&) {
        if (args.size() == 1 && args[0] == "nvidia-smi") {
            return CommandRunner::Result{
                0,
                "| NVIDIA-SMI 570.86.10    Driver Version: 570.86.10    CUDA Version: 12.8     |\n"
            };
        }
        if (!args.empty() && args[0] == "nvidia-smi") {
            return CommandRunner::Result{
                0,
                "NVIDIA GeForce RTX 4090, 24564, 21000\nNVIDIA GeForce RTX 3090, 24576, 18000\n"
            };
        }
        return CommandRunner::Result{1, {}};
    });

    HardwareProbe probe(gpuRunner, "/", "/nonexistent-drm-dir");
    const auto snap = probe.probe();
    EXPECT_TRUE(snap.cpuCores > 0);
    EXPECT_TRUE(snap.ramTotalMb > 0);
    EXPECT_TRUE(snap.diskTotalGb > 0);
    EXPECT_EQ(snap.gpus.size(), 2u);
    if (snap.gpus.size() == 2u) {
        EXPECT_EQ(snap.gpus[0].name, "NVIDIA GeForce RTX 4090");
        EXPECT_EQ(snap.gpus[0].vramTotalMb, 24564u);
        EXPECT_EQ(snap.gpus[0].vramFreeMb, 21000u);
        EXPECT_EQ(snap.gpus[1].name, "NVIDIA GeForce RTX 3090");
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
    }

    return g_failures == 0 ? 0 : 1;
}
