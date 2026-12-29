cmake_minimum_required(VERSION 3.21)

project(hadmap_py_native LANGUAGES CXX)

set(MAPSDKPY_ROOT ${CMAKE_SOURCE_DIR})
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# 设置构建目录
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/lib)
set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/lib)

find_package(Python3 COMPONENTS Interpreter REQUIRED)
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
if(NOT TARGET PROJ::proj)
  find_library(PROJ_LIBRARY NAMES proj REQUIRED)
  find_path(PROJ_INCLUDE_DIR NAMES proj.h REQUIRED)
  add_library(PROJ::proj UNKNOWN IMPORTED)
  set_target_properties(PROJ::proj PROPERTIES
    IMPORTED_LOCATION "${PROJ_LIBRARY}"
    INTERFACE_INCLUDE_DIRECTORIES "${PROJ_INCLUDE_DIR}"
  )
endif()

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/../../cmake")

if(WIN32)
  find_package(map_sdk REQUIRED)
else()
  find_package(map_sdk REQUIRED)
endif()

file(GLOB PYTHON_API_SOURCES CONFIGURE_DEPENDS "${MAPSDKPY_ROOT}/python_api/*.cpp")

execute_process(
  COMMAND "${Python3_EXECUTABLE}" -c
          "import sys, sysconfig; print(sysconfig.get_path('include')); print(sys.base_prefix)"
  OUTPUT_VARIABLE PYTHON_PATHS
  OUTPUT_STRIP_TRAILING_WHITESPACE
  COMMAND_ERROR_IS_FATAL ANY
)
string(REPLACE "\n" ";" PYTHON_PATHS "${PYTHON_PATHS}")
list(GET PYTHON_PATHS 0 PYTHON_INCLUDE_DIR)
list(GET PYTHON_PATHS 1 PYTHON_BASE_PREFIX)

add_library(hadmap_python INTERFACE)
target_include_directories(hadmap_python INTERFACE "${PYTHON_INCLUDE_DIR}")
if(WIN32)
  find_library(PYTHON_STABLE_LIBRARY NAMES python3
    PATHS "${PYTHON_BASE_PREFIX}/libs"
    NO_DEFAULT_PATH
    REQUIRED
  )
  target_link_libraries(hadmap_python INTERFACE "${PYTHON_STABLE_LIBRARY}")
endif()

add_library(_hadmap_native MODULE ${PYTHON_API_SOURCES})
target_compile_definitions(_hadmap_native PRIVATE Py_LIMITED_API=0x03090000)
if(MSVC)
  target_compile_options(_hadmap_native PRIVATE /utf-8 /bigobj)
endif()

# Link libraries
target_link_libraries(_hadmap_native PRIVATE
  ${MAPSDK_LIBRARYS}
  tinyxml2::tinyxml2
  PROJ::proj
  hadmap_python
)
set_target_properties(_hadmap_native PROPERTIES PREFIX "")
if(WIN32)
  set_target_properties(_hadmap_native PROPERTIES SUFFIX ".pyd")
else()
  set_target_properties(_hadmap_native PROPERTIES SUFFIX ".abi3.so")
endif()

# copy_mapsdk_deps
if(WIN32)
  if(NOT CMAKE_BUILD_TYPE)
    copy_mapsdk_deps(${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/Release)
  else()
    copy_mapsdk_deps(${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/${CMAKE_BUILD_TYPE})
  endif()
else()
  copy_mapsdk_deps(${CMAKE_LIBRARY_OUTPUT_DIRECTORY})
endif()
