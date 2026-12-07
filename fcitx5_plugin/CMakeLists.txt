cmake_minimum_required(VERSION 3.16)
project(fcitx5-zhiyin VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include(GNUInstallDirs)

find_package(Fcitx5Core REQUIRED)
find_package(Fcitx5Utils REQUIRED)

add_library(zhiyin MODULE
    zhiyin.cpp
)

target_link_libraries(zhiyin PRIVATE
    Fcitx5::Core
    Fcitx5::Utils
)

set_target_properties(zhiyin PROPERTIES
    PREFIX ""
    OUTPUT_NAME "zhiyin"
    CXX_VISIBILITY_PRESET hidden
)

install(TARGETS zhiyin
    LIBRARY DESTINATION "${CMAKE_INSTALL_LIBDIR}/fcitx5"
)

install(FILES zhiyin-addon.conf
    DESTINATION "${CMAKE_INSTALL_DATADIR}/fcitx5/addon"
    RENAME zhiyin.conf
)

install(FILES zhiyin.conf
    DESTINATION "${CMAKE_INSTALL_DATADIR}/fcitx5/inputmethod"
)
