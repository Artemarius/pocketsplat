# palettebench — headless SH1 palette trainer bench (desktop and phone; depends on splatcore only).
# palette_nd.cpp: the Phase 11 d-generic trainers (desktop study, palette_nd.h). On x86-64 the whole
# tool builds with AVX2 (the d-generic kernel's eight-wide rows; splatcore itself keeps its
# baseline flags) and without fused multiply-adds, so scores round as splatcore's do.
add_executable(palettebench main.cpp palette_nd.cpp)
target_link_libraries(palettebench PRIVATE splatcore pocketsplat_warnings)
if(CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|x86_64|amd64)$")
    if(MSVC)
        target_compile_options(palettebench PRIVATE /arch:AVX2)
    else()
        target_compile_options(palettebench PRIVATE -mavx2 -ffp-contract=off)
    endif()
elseif(NOT MSVC)
    target_compile_options(palettebench PRIVATE -ffp-contract=off)
endif()
if(POCKETSPLAT_BUILD_TESTS)
    add_test(NAME palettebench_nd_matches_production COMMAND palettebench --self-test)
endif()
