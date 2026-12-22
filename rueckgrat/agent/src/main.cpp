#include <csignal>
#include <cstdlib>
#include <iostream>
#include <string>

#include "agent.h"

namespace {
rueckgrat::agent::Agent* g_agent = nullptr;

void handleSignal(int) {
    if (g_agent != nullptr) {
        g_agent->requestStop();
    }
}
} // namespace

int main(int argc, char* argv[]) {
    rueckgrat::agent::Agent::Config config;
    if (argc > 0 && argv[0] != nullptr) {
        config.binaryPath = std::filesystem::weakly_canonical(argv[0]);
    }

    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--version") {
            std::cout << "rueckgrat-agent " << RUECKGRAT_AGENT_VERSION << "\n";
            return 0;
        }
        if (arg == "--help" || arg == "-h") {
            std::cout << "Usage: rueckgrat-agent [--data-dir PATH] [--port PORT] [--version]\n";
            return 0;
        }
        if (arg == "--data-dir" && i + 1 < argc) {
            config.dataDir = argv[++i];
        } else if (arg == "--port" && i + 1 < argc) {
            config.port = static_cast<uint16_t>(std::stoi(argv[++i]));
        } else {
            std::cerr << "Unknown argument: " << arg << "\n";
            return 2;
        }
    }

    rueckgrat::agent::Agent agent(std::move(config));
    g_agent = &agent;

    std::signal(SIGINT, handleSignal);
    std::signal(SIGTERM, handleSignal);

    if (!agent.start()) {
        return 1;
    }

    agent.runLoop();
    agent.stop();
    g_agent = nullptr;
    return 0;
}
