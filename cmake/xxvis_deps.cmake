# Dependencies of xxvis: xxfclib's "formats" profile (every format reader,
# the abstract image interface xx_image_props.h, deflate and the I/O layer).
# A host that already has xxfclib::xxfclib (any profile that contains the
# formats) is reused as is.

set(XXVIS_XXFCLIB_SOURCE_DIR "${CMAKE_CURRENT_LIST_DIR}/../../xxfclib" CACHE PATH "xxfclib source checkout")
get_filename_component(XXVIS_XXFCLIB_SOURCE_DIR "${XXVIS_XXFCLIB_SOURCE_DIR}" ABSOLUTE)

if(NOT TARGET xxfclib::xxfclib)
    if(NOT EXISTS "${XXVIS_XXFCLIB_SOURCE_DIR}/CMakeLists.txt")
        message(FATAL_ERROR "xxfclib was not found at ${XXVIS_XXFCLIB_SOURCE_DIR}; set XXVIS_XXFCLIB_SOURCE_DIR")
    endif()
    function(xxvis_add_xxfclib)
        set(BUILD_SHARED_LIBS OFF)
        set(XXFC_BUILD_PROFILE formats CACHE STRING "xxfclib source profile" FORCE)
        set(XXFC_BUILD_TESTS OFF CACHE BOOL "" FORCE)
        add_subdirectory("${XXVIS_XXFCLIB_SOURCE_DIR}" "${CMAKE_BINARY_DIR}/_deps/xxfclib" EXCLUDE_FROM_ALL)
    endfunction()
    xxvis_add_xxfclib()
endif()
