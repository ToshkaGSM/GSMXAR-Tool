cmake_minimum_required(VERSION 3.28)
project(MTKClientSprd LANGUAGES CXX)
if(NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
    message(FATAL_ERROR "The desktop distribution requires MSVC x64")
endif()
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_compile_options(/utf-8 /Gy /Gw /permissive- /Zc:__cplusplus /bigobj)
add_compile_definitions(NOMINMAX WIN32_LEAN_AND_MEAN _WIN32_WINNT=0x0602)
add_subdirectory("${UNIFLASH_SOURCE}" uniflash EXCLUDE_FROM_ALL)
# MSVC 19.44 rejects {} for the Windows SDK's zero-size trailing PipeList.
# Generate a compatible copy, leaving the pinned dependency untouched.
set(usbdir "${UNIFLASH_SOURCE}/src/transport")
file(READ "${usbdir}/windows_transport.cc" usb_source)
string(REPLACE "USB_NODE_CONNECTION_INFORMATION_EX connection{};"
       "USB_NODE_CONNECTION_INFORMATION_EX connection; ZeroMemory(&connection, sizeof(connection));"
       usb_msvc "${usb_source}")
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/transport_msvc.cc"
     "// Modified for MTKClient Pro: SDK compatible initialization\n${usb_msvc}")
set_source_files_properties("${usbdir}/windows_transport.cc" TARGET_DIRECTORY uniflash_core PROPERTIES HEADER_FILE_ONLY TRUE)
target_sources(uniflash_core PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/transport_msvc.cc")
target_include_directories(uniflash_core PRIVATE "${usbdir}")
add_executable(sprd-stock sprd_stock.cpp)
target_link_libraries(sprd-stock PRIVATE UniFlash::Core)
target_link_options(sprd-stock PRIVATE /OPT:REF /OPT:ICF /DYNAMICBASE /NXCOMPAT)
add_library(pac-check SHARED pac_check.cpp)
