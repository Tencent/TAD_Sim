cmake_minimum_required(VERSION 3.21)
project(hadmap)

set(DEPS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../deps" CACHE PATH "deps dir")
set(simmapsdk_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}")

set(CMAKE_CXX_STANDARD 11)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(ALLOW_DUPLICATE_CUSTOM_TARGETS TRUE)
set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Choose the type of build: Debug Release RelWithDebInfo MinSizeRel")
set(CMAKE_PREFIX_PATH ${CMAKE_PREFIX_PATH} ${DEPS_DIR})
set(CMAKE_INSTALL_PREFIX ${simmapsdk_SOURCE_DIR} CACHE PATH "Install path prefix" FORCE)

add_compile_options($<$<BOOL:${UNIX}>:-fPIC>)
add_compile_options($<$<BOOL:${MSVC}>:/utf-8>)
add_compile_options($<$<BOOL:${MSVC}>:/MP6>)
add_compile_options($<$<BOOL:${MSVC}>:/bigobj>)
add_compile_options($<$<BOOL:${MSVC}>:-DWIN32_LEAN_AND_MEAN>)
add_compile_options($<$<AND:$<BOOL:${MSVC}>,$<CONFIG:Debug>>:/Z7>)
add_link_options($<$<BOOL:${UNIX}>:-ldl>)
add_link_options($<$<BOOL:${UNIX}>:-pthread>)

function(find_package_custom)
  CMAKE_PARSE_ARGUMENTS(LIB "" "NAME;ALIAS;INCLUDE" "" ${ARGN})

  if("${LIB_ALIAS}" STREQUAL "")
    set(LIB_ALIAS ${LIB_NAME})
  endif()

  if(TARGET ${LIB_ALIAS})
    return()
  endif()

  find_library(${LIB_NAME}_PATH
    NAMES ${LIB_NAME} lib${LIB_NAME}
    PATH_SUFFIXES ${CMAKE_BUILD_TYPE} ${CMAKE_VS_PLATFORM_NAME} ${CMAKE_VS_PLATFORM_NAME}/${CMAKE_BUILD_TYPE}
    NO_CACHE
    REQUIRED
  )
  string(REGEX REPLACE "/lib($|/.*)" "" ${LIB_NAME}_INCLUDE ${${LIB_NAME}_PATH})
  message(STATUS "Found ${LIB_NAME}: ${${LIB_NAME}_PATH}, ${${LIB_NAME}_INCLUDE}/${LIB_INCLUDE} => ${LIB_ALIAS}")
  add_library(${LIB_ALIAS} STATIC IMPORTED GLOBAL)
  set_target_properties(${LIB_ALIAS} PROPERTIES
    IMPORTED_LOCATION ${${LIB_NAME}_PATH}
    INTERFACE_INCLUDE_DIRECTORIES "$<BUILD_INTERFACE:${${LIB_NAME}_INCLUDE}/${LIB_INCLUDE};>"
  )

  if(${LIB_NAME} STREQUAL "gflags")
    # fix error: __imp_PathMatchSpec...
    set_target_properties(gflags PROPERTIES IMPORTED_LINK_INTERFACE_LIBRARIES shlwapi)
  endif()
endfunction()

find_package(tinyxml2 CONFIG QUIET)
if(NOT TARGET tinyxml2::tinyxml2)
  find_library(TINYXML2_LIBRARY NAMES tinyxml2 REQUIRED)
  find_path(TINYXML2_INCLUDE_DIR NAMES tinyxml2.h REQUIRED)
  add_library(tinyxml2::tinyxml2 UNKNOWN IMPORTED)
  set_target_properties(tinyxml2::tinyxml2 PROPERTIES
    IMPORTED_LOCATION "${TINYXML2_LIBRARY}"
    INTERFACE_INCLUDE_DIRECTORIES "${TINYXML2_INCLUDE_DIR}"
  )
endif()
find_package(PROJ CONFIG QUIET)
if(TARGET PROJ::proj)
  set(MAP_SDK_PROJ PROJ::proj)
  set(MAP_SDK_PROJ_NEW_API ON)
elseif(WIN32)
  find_package_custom(NAME proj_i ALIAS proj INCLUDE "include/proj-4.8.0")
  set(MAP_SDK_PROJ proj)
else()
  find_library(PROJ_LIBRARY NAMES proj REQUIRED)
  find_path(PROJ_INCLUDE_DIR NAMES proj_api.h proj.h REQUIRED)
  add_library(proj UNKNOWN IMPORTED)
  set_target_properties(proj PROPERTIES
    IMPORTED_LOCATION "${PROJ_LIBRARY}"
    INTERFACE_INCLUDE_DIRECTORIES "${PROJ_INCLUDE_DIR}")
  set(MAP_SDK_PROJ proj)
  if(NOT EXISTS "${PROJ_INCLUDE_DIR}/proj_api.h")
    set(MAP_SDK_PROJ_NEW_API ON)
  endif()
endif()

find_package(CURL QUIET)
if(WIN32 AND NOT TARGET CURL::libcurl)
  find_package_custom(NAME curl ALIAS CURL::libcurl INCLUDE "include")
elseif(NOT TARGET CURL::libcurl)
  find_package(CURL REQUIRED)
endif()

find_package(SQLite3 QUIET)
find_package(unofficial-sqlite3 CONFIG QUIET)
if(TARGET unofficial::sqlite3::sqlite3)
  set(MAP_SDK_SQLITE unofficial::sqlite3::sqlite3)
elseif(TARGET SQLite::SQLite3)
  set(MAP_SDK_SQLITE SQLite::SQLite3)
else()
  find_package_custom(NAME sqlite3_i ALIAS sqlite3 INCLUDE "include")
  set(MAP_SDK_SQLITE sqlite3)
endif()

find_path(SPATIALITE_INCLUDE_DIR spatialite.h)
find_library(SPATIALITE_LIBRARY_RELEASE NAMES spatialite PATH_SUFFIXES lib)
if(SPATIALITE_INCLUDE_DIR AND SPATIALITE_LIBRARY_RELEASE)
  add_library(spatialite UNKNOWN IMPORTED)
  set_target_properties(spatialite PROPERTIES
    IMPORTED_LOCATION "${SPATIALITE_LIBRARY_RELEASE}"
    INTERFACE_INCLUDE_DIRECTORIES "${SPATIALITE_INCLUDE_DIR}")
  if(VCPKG_TARGET_TRIPLET)
    find_library(SPATIALITE_VCPKG_DEBUG NAMES spatialite
      PATHS "${_VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/debug/lib" NO_DEFAULT_PATH)
    if(SPATIALITE_VCPKG_DEBUG)
      set_property(TARGET spatialite PROPERTY IMPORTED_LOCATION_DEBUG "${SPATIALITE_VCPKG_DEBUG}")
    endif()
  endif()
else()
  find_package_custom(NAME spatialite_i ALIAS spatialite INCLUDE "include")
endif()
find_package(Threads REQUIRED)

# ---------------------------------------------------------------------------------------
# build sub libs
# ---------------------------------------------------------------------------------------
option(BUILD_SHARED_LIBS "Default build static libs" OFF)

if(UE AND UNIX)
  set(UE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../UE_H/4.27/Linux/LibCxx)
  include_directories(${UE_DIR}/include/c++/v1 ${UE_DIR}/include)
  set(UE_LIBC ${UE_DIR}/lib/Linux/x86_64-unknown-linux-gnu/libc++.a)
  add_compile_options(-nostdinc++)
  set(BUILD_SHARED_LIBS ON)
  add_compile_options(-DTXSIMMAP_API)
  add_compile_options(-DTXSIMMAP_EXPORTS)
endif()

set_property(GLOBAL PROPERTY FIND_LIBRARY_USE_LIB64_PATHS ON)

list(APPEND simmapsdk_SUB_DIRS datamodel map_import mapdb transmission map_engine route_plan routingmap)

if(WIN32)
  list(APPEND simmapsdk_SUB_LIBS datamodel map_import mapdb transmission map_engine route_plan routingmap)
else()
  list(APPEND simmapsdk_SUB_LIBS datamodel mapimport mapdb transmission mapengine routeplan routingmap)
endif()

list(APPEND simmapsdk_SUB_DEPS
  "${UE_LIBC}"
  "::datamodel ${MAP_SDK_PROJ} tinyxml2::tinyxml2 Threads::Threads ${UE_LIBC}"
  "::datamodel spatialite ${MAP_SDK_SQLITE} ${UE_LIBC}"
  "::datamodel CURL::libcurl ${UE_LIBC}"
  "::map_import ::mapdb ::transmission ::datamodel tinyxml2::tinyxml2 ${UE_LIBC}"
  "::map_engine ::mapdb ::transmission ::datamodel CURL::libcurl ${UE_LIBC}"
  "::route_plan ::map_engine ::mapdb ::transmission ::datamodel Threads::Threads ${UE_LIBC}"
)

list(APPEND simmapsdk_SUB_INCS include include/map_import include include include include include)

foreach(DIR LIB DEP INC IN ZIP_LISTS simmapsdk_SUB_DIRS simmapsdk_SUB_LIBS simmapsdk_SUB_DEPS simmapsdk_SUB_INCS)
  file(GLOB LIB_SRCS CONFIGURE_DEPENDS
    ${simmapsdk_SOURCE_DIR}/${DIR}/src/*.cpp)
  if(DIR STREQUAL "datamodel")
    file(GLOB_RECURSE LIB_SRCS CONFIGURE_DEPENDS
      ${simmapsdk_SOURCE_DIR}/datamodel/src/*.cpp)
    list(FILTER LIB_SRCS EXCLUDE REGEX "/coord_trans_vehicle\\.cpp$")
  endif()
  add_library(${LIB} ${LIB_SRCS})
  target_include_directories(${LIB} PUBLIC ${simmapsdk_SOURCE_DIR}/${DIR}/include ${DEPS_DIR}/include ${DEPS_DIR})
  add_library(::${DIR} ALIAS ${LIB})

  if(NOT "${DEP}" STREQUAL "")
    string(REPLACE " " ";" DEP ${DEP})
    target_link_libraries(${LIB} PRIVATE ${DEP})
  endif()

  install(DIRECTORY ${simmapsdk_SOURCE_DIR}/${DIR}/include/ DESTINATION ${INC})
endforeach()

if(MAP_SDK_PROJ_NEW_API)
  if(WIN32)
    target_compile_definitions(map_import PRIVATE PROJ_NEW_API)
  else()
    target_compile_definitions(mapimport PRIVATE PROJ_NEW_API)
  endif()
endif()

if(WIN32)
  foreach(CONFIGURATION Debug Release RelWithDebInfo MinSizeRel)
    install(TARGETS ${simmapsdk_SUB_LIBS}
      CONFIGURATIONS ${CONFIGURATION}
      RUNTIME DESTINATION dll/${CMAKE_VS_PLATFORM_NAME}/${CONFIGURATION}
      ARCHIVE DESTINATION lib/${CMAKE_VS_PLATFORM_NAME}/${CONFIGURATION}
    )
  endforeach()
else()
  install(TARGETS ${simmapsdk_SUB_LIBS} DESTINATION devel/bin)
endif()

# ---------------------------------------------------------------------------------------
# build test
# ---------------------------------------------------------------------------------------
if(UNIX)
  add_executable(hadmap_test ${simmapsdk_SOURCE_DIR}/test/test.cpp)
  target_link_libraries(hadmap_test ${simmapsdk_SUB_LIBS})
endif()

include(CTest)
if(BUILD_TESTING)
  add_executable(hadmap_regression test/regression.cpp)
  target_link_libraries(hadmap_regression PRIVATE ::routingmap ::map_engine ::datamodel Threads::Threads
    ::mapdb tinyxml2::tinyxml2 ${MAP_SDK_SQLITE})
  foreach(test_case load save edit query queue)
    if(test_case STREQUAL "load")
      set(map_fixture "${CMAKE_CURRENT_SOURCE_DIR}/../../simcore/map_server/opendrive_io/test_data/circle_cross.xodr")
    else()
      set(map_fixture "${CMAKE_CURRENT_SOURCE_DIR}/../../simcore/excel2asam/tests/testdata/maps/crossroad_signals.xodr")
    endif()
    add_test(NAME hadmap_${test_case} COMMAND hadmap_regression ${test_case}
      "${map_fixture}")
    set_tests_properties(hadmap_${test_case} PROPERTIES TIMEOUT 15)
  endforeach()
endif()
