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
    add_executable(xxvis_unit tests/test_unit.c)
    target_link_libraries(xxvis_unit PRIVATE xxvis::xxvis)
    set_target_properties(xxvis_unit PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF)
    if(MSVC)
        target_compile_options(xxvis_unit PRIVATE /W4 /utf-8)
        target_compile_definitions(xxvis_unit PRIVATE _CRT_SECURE_NO_WARNINGS)
    endif()
    add_test(NAME xxvis.unit COMMAND xxvis_unit)
    # Decoder oracle: tests/oracle.py compares every codec against Pillow
    # when Python with Pillow is available.
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_FOUND)
        add_executable(xxvis_dump tests/dump.c)
        target_link_libraries(xxvis_dump PRIVATE xxvis::xxvis)
        if(MSVC)
            target_compile_definitions(xxvis_dump PRIVATE _CRT_SECURE_NO_WARNINGS)
        endif()
        add_test(NAME xxvis.oracle COMMAND ${Python3_EXECUTABLE} -I "${CMAKE_CURRENT_SOURCE_DIR}/tests/oracle.py"
            $<TARGET_FILE:xxvis_dump> "${CMAKE_CURRENT_BINARY_DIR}/oracle")
        set_tests_properties(xxvis.oracle PROPERTIES SKIP_RETURN_CODE 77 TIMEOUT 600)
    endif()
endif()

if(XXVIS_BUILD_PRIVATE_TESTS)
    enable_testing()
    add_subdirectory(private_tests)
endif()
