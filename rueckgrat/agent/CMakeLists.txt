cmake_minimum_required(VERSION 3.20)
project(rueckgrat_agent VERSION 0.1.0 LANGUAGES CXX)

# Release builds pass the release version (tag without the leading "v") via -DRUECKGRAT_AGENT_VERSION=...
set(RUECKGRAT_AGENT_VERSION "${PROJECT_VERSION}" CACHE STRING "Version reported by rueckgrat-agent")

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(Threads REQUIRED)
find_package(OpenSSL REQUIRED)

include(FetchContent)

find_package(nlohmann_json 3.11 QUIET)
if(NOT nlohmann_json_FOUND)
    FetchContent_Declare(
        nlohmann_json
        GIT_REPOSITORY https://github.com/nlohmann/json.git
        GIT_TAG v3.11.3
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(nlohmann_json)
endif()

find_package(httplib 0.15 QUIET)
if(NOT httplib_FOUND)
    set(HTTPLIB_REQUIRE_OPENSSL ON CACHE BOOL "" FORCE)
    set(HTTPLIB_USE_ZLIB_IF_AVAILABLE OFF CACHE BOOL "" FORCE)
    set(HTTPLIB_USE_BROTLI_IF_AVAILABLE OFF CACHE BOOL "" FORCE)
    set(HTTPLIB_USE_ZSTD_IF_AVAILABLE OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(
        httplib
        GIT_REPOSITORY https://github.com/yhirose/cpp-httplib.git
        GIT_TAG v0.18.3
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(httplib)
endif()

set(AGENT_LIB_SOURCES
    src/agent_state.cpp
    src/node_identity.cpp
    src/command_runner.cpp
    src/hardware_probe.cpp
    src/lan_discovery.cpp
    src/pairing_manager.cpp
    src/stack_manager.cpp
    src/log_collector.cpp
    src/source_packer.cpp
    src/self_updater.cpp
    src/hub_client.cpp
    src/http_server.cpp
    src/agent.cpp
)

add_library(rueckgrat_agent_lib STATIC ${AGENT_LIB_SOURCES})
target_include_directories(rueckgrat_agent_lib PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_compile_definitions(rueckgrat_agent_lib PUBLIC
    RUECKGRAT_AGENT_VERSION="${RUECKGRAT_AGENT_VERSION}"
    CPPHTTPLIB_OPENSSL_SUPPORT
)
target_compile_options(rueckgrat_agent_lib PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(rueckgrat_agent_lib PUBLIC
    OpenSSL::SSL
    OpenSSL::Crypto
    nlohmann_json::nlohmann_json
    httplib::httplib
    Threads::Threads
)

add_executable(rueckgrat-agent src/main.cpp)
target_compile_options(rueckgrat-agent PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(rueckgrat-agent PRIVATE rueckgrat_agent_lib)

enable_testing()
add_subdirectory(tests)
