cmake_minimum_required(VERSION 3.21)
project(xxvis VERSION 0.2.0 DESCRIPTION "Image display helpers on xxfclib images" LANGUAGES C)

include(GNUInstallDirs)

set(_xxvis_top_level OFF)
if(CMAKE_CURRENT_SOURCE_DIR STREQUAL CMAKE_SOURCE_DIR)
    set(_xxvis_top_level ON)
endif()
option(XXVIS_BUILD_TESTS "Build the xxvis unit tests" ${_xxvis_top_level})
option(XXVIS_BUILD_PRIVATE_TESTS "Build the private xxvis tests (private_tests/)" OFF)

include(cmake/xxvis_deps.cmake)

# The image model and the codecs live in xxfclib (formats/image/xx_image*.h);
# xxvis holds the display helpers.
add_library(xxvis STATIC
    include/xxvis/xxvis.h
    src/xxvis.c
    src/xxvis_internal.h
    src/xxvis_resize.c
    src/xxvis_adjust.c
    src/xxvis_draw.c
    src/xxvis_draw_internal.h
    src/xxvis_font8x8.inc
    src/xxvis_chart.c)
add_library(xxvis::xxvis ALIAS xxvis)
target_include_directories(xxvis PUBLIC "$<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>" PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_compile_features(xxvis PUBLIC c_std_11)
set_target_properties(xxvis PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF POSITION_INDEPENDENT_CODE ON)
target_link_libraries(xxvis PUBLIC xxfclib::xxfclib)
if(MSVC)
    target_compile_options(xxvis PRIVATE /W4 /utf-8)
    target_compile_definitions(xxvis PRIVATE _CRT_SECURE_NO_WARNINGS)
else()
    target_compile_options(xxvis PRIVATE -Wall -Wextra -Wpedantic)
    if(NOT WIN32)
        target_link_libraries(xxvis PUBLIC m)
    endif()
endif()

if(XXVIS_BUILD_TESTS)
    enable_testing()
    add_executable(xxvis_contain_animation tests/test_contain_animation.c)
    target_link_libraries(xxvis_contain_animation PRIVATE xxvis::xxvis)
    target_compile_features(xxvis_contain_animation PRIVATE c_std_11)
    add_test(NAME xxvis.contain_animation COMMAND xxvis_contain_animation)
    set_tests_properties(xxvis.contain_animation PROPERTIES TIMEOUT 30)
    add_executable(xxvis_unit tests/test_unit.c)
    target_link_libraries(xxvis_unit PRIVATE xxvis::xxvis)
    set_target_properties(xxvis_unit PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF)
    if(MSVC)
        target_compile_options(xxvis_unit PRIVATE /W4 /utf-8)
        target_compile_definitions(xxvis_unit PRIVATE _CRT_SECURE_NO_WARNINGS)
    endif()
    # Test helpers: decode one frame (dump), every frame (dump_frames),
    # damaged-input driver (damage), raw-codec option probe (raw_options),
    # re-encode with every frame (save_frames).
    add_executable(xxvis_dump tests/dump.c)
    add_executable(xxvis_dump_frames tests/dump_frames.c)
    add_executable(xxvis_damage tests/damage.c)
    add_executable(xxvis_raw_options tests/raw_options.c)
    add_executable(xxvis_save_frames tests/save_frames.c)
    foreach(t xxvis_dump xxvis_dump_frames xxvis_damage xxvis_raw_options xxvis_save_frames)
        target_link_libraries(${t} PRIVATE xxvis::xxvis)
        if(MSVC)
            target_compile_definitions(${t} PRIVATE _CRT_SECURE_NO_WARNINGS)
        endif()
    endforeach()
    # Decoder oracles compare the codecs against Pillow / ffmpeg / spec buffers
    # when Python with Pillow is available. Every decoder run is capped.
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_FOUND)
        add_test(NAME xxvis.unit COMMAND ${Python3_EXECUTABLE} -I
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/layered_unit.py" $<TARGET_FILE:xxvis_unit>
            "${CMAKE_CURRENT_BINARY_DIR}/unit_capped.log")
        set_tests_properties(xxvis.unit PROPERTIES TIMEOUT 75)
        add_test(NAME xxvis.oracle COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle.py"
            $<TARGET_FILE:xxvis_dump> "${CMAKE_CURRENT_BINARY_DIR}/oracle")
        set_tests_properties(xxvis.oracle PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 600)
        add_test(NAME xxvis.oracle_layered COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle_layered.py"
            $<TARGET_FILE:xxvis_dump> "${CMAKE_CURRENT_BINARY_DIR}/oracle_layered")
        set_tests_properties(xxvis.oracle_layered PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 3600)
        add_test(NAME xxvis.oracle_layered_dependencies COMMAND ${Python3_EXECUTABLE} -I
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_oracle_layered_dependencies.py")
        set_tests_properties(xxvis.oracle_layered_dependencies PROPERTIES TIMEOUT 30)
        add_test(NAME xxvis.oracle_misc COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle_misc.py"
            $<TARGET_FILE:xxvis_dump_frames> "${CMAKE_CURRENT_BINARY_DIR}/oracle_misc")
        set_tests_properties(xxvis.oracle_misc PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 1800)
        add_test(NAME xxvis.oracle_fu_codecs COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle_fu_codecs.py"
            $<TARGET_FILE:xxvis_dump> $<TARGET_FILE:xxvis_save_frames> "${CMAKE_CURRENT_BINARY_DIR}/oracle_fu_codecs")
        set_tests_properties(xxvis.oracle_fu_codecs PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 1800)
        # xxvis_frame_pixels / xxvis_compose_frame: stills unchanged, animations composed (vs Pillow seek)
        add_test(NAME xxvis.oracle_compose COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle_compose.py"
            $<TARGET_FILE:xxvis_dump> "${CMAKE_CURRENT_BINARY_DIR}/oracle_compose")
        set_tests_properties(xxvis.oracle_compose PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 900)
    else()
        add_test(NAME xxvis.unit COMMAND xxvis_unit)
    endif()
endif()

if(XXVIS_BUILD_PRIVATE_TESTS)
    enable_testing()
    add_subdirectory(private_tests)
endif()

# lane layered: instrument raster codecs/core and their inflater for damage checks.
# Other format readers retain the normal build; this keeps the check incremental.
option(XXVIS_LAYERED_ASAN "AddressSanitizer for image decoder validation" OFF)
if(XXVIS_LAYERED_ASAN AND MSVC)
    get_target_property(_layered_sources xxfclib SOURCES)
    foreach(_layered_src IN LISTS _layered_sources)
        if(_layered_src MATCHES "src/formats/image/.*_codec[.]c$|src/formats/image/xx_image[^/]*[.]c$|src/algo/deflate/.*[.]c$")
            if(NOT IS_ABSOLUTE "${_layered_src}")
                set(_layered_src "${XXVIS_XXFCLIB_SOURCE_DIR}/${_layered_src}")
            endif()
            set_source_files_properties("${_layered_src}" TARGET_DIRECTORY xxfclib
                PROPERTIES COMPILE_OPTIONS "/fsanitize=address;/Zi")
        endif()
    endforeach()
    foreach(_layered_target xxvis_dump xxvis_unit xxvis_damage)
        if(TARGET ${_layered_target})
            target_compile_options(${_layered_target} PRIVATE /fsanitize=address /Zi)
            target_link_options(${_layered_target} PRIVATE /DEBUG /INCREMENTAL:NO)
        endif()
    endforeach()
endif()
