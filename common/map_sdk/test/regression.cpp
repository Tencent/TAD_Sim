// Copyright 2024 Tencent Inc. All rights reserved.
//

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <future>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <vector>

#include "mapengine/hadmap_codes.h"
#include "mapengine/hadmap_engine.h"
#include "routingmap/blocking_queue.hpp"
#include "routingmap/routing_map.h"
#include "sqlite_operation.h"
#include <sqlite3.h>
#include <tinyxml2.h>
#ifdef _WIN32
#  include <io.h>
#  include <sys/stat.h>
#endif

namespace {
using namespace hadmap;

void require(bool condition, const char* message) {
  if (!condition) throw std::runtime_error(message);
}

struct TestFile {
  explicit TestFile(std::string name) : path(std::move(name)) { std::remove(path.c_str()); }
  ~TestFile() { std::remove(path.c_str()); }
  std::string path;
};

struct Map {
  ~Map() { hadmapClose(&handle); }
  txMapHandle* handle = nullptr;
};

void copyMap(const char* source, const std::string& target) {
  std::ifstream input(source, std::ios::binary);
  std::ofstream output(target, std::ios::binary);
  output << input.rdbuf();
  require(input && output, "could not copy map fixture");
}

txRoads readRoads(txMapHandle* map) {
  txRoads roads;
  require(getRoads(map, true, roads) == TX_HADMAP_DATA_OK && !roads.empty(), "no roads found");
  return roads;
}

std::vector<objectpkid> readObjects(txMapHandle* map) {
  txObjects objects;
  require(getObjects(map, std::vector<txLaneId>{}, std::vector<OBJECT_TYPE>{}, objects) == TX_HADMAP_DATA_OK,
          "no map objects found");
  std::vector<objectpkid> ids;
  for (const auto& object : objects) ids.push_back(object->getId());
  std::sort(ids.begin(), ids.end());
  return ids;
}

void testLoad(const char* mapPath) {
  using Range = std::tuple<txPoint, txPoint>;
  const std::vector<Range> ranges{{txPoint(-1, -1, 0), txPoint(1, 1, 0)}};
  txMapHandle* handle = nullptr;
  require(hadmapConnect(nullptr, OPENDRIVE, &handle) == TX_HADMAP_PARAM_ERROR, "null map path accepted");
  require(hadmapConnect(mapPath, OPENDRIVE, nullptr) == TX_HADMAP_PARAM_ERROR, "null output handle accepted");
  const std::string missing = std::string(mapPath) + ".missing";
  const int missingStatus = hadmapConnect(missing.c_str(), ranges, OPENDRIVE, &handle);
  hadmapClose(&handle);
  require(missingStatus == TX_HADMAP_HANDLE_ERROR, "missing area map reported as loaded");
  require(hadmapConnect(mapPath, ranges, REMOTE, &handle) == TX_HADMAP_DATA_NOT_SUPPORT,
          "unsupported remote area load accepted");
  require(hadmapConnect(mapPath, ranges, OPENDRIVE, &handle) == TX_HADMAP_HANDLE_OK, "valid area load failed");
  txRoads roads;
  require(getRoads(handle, true, roads) == TX_HADMAP_DATA_EMPTY && roads.empty(),
          "an empty area should be a valid empty map");
  hadmapClose(&handle);
  require(hadmapConnect(mapPath, OPENDRIVE, &handle) == TX_HADMAP_HANDLE_OK, "full fixture load failed");
  const auto start = readRoads(handle).front()->getGeometry()->getStart();
  const std::vector<Range> populated{{txPoint(start.x - 0.1, start.y - 0.1, 0),
                                      txPoint(start.x + 0.1, start.y + 0.1, 0)}};
  require(hadmapConnect(mapPath, populated, OPENDRIVE, &handle) == TX_HADMAP_HANDLE_OK,
          "area covering roads failed to load");
  readRoads(handle);
  hadmapClose(&handle);
  TestFile malformed("regression-malformed.xodr");
  std::ofstream(malformed.path) << "<OpenDRIVE><road/></OpenDRIVE>";
  require(hadmapConnect(malformed.path.c_str(), ranges, OPENDRIVE, &handle) == TX_HADMAP_HANDLE_ERROR && !handle,
          "OpenDRIVE without a header accepted");
  std::ofstream(malformed.path) << "<OpenDRIVE><header/><road/></OpenDRIVE>";
  require(hadmapConnect(malformed.path.c_str(), ranges, OPENDRIVE, &handle) == TX_HADMAP_HANDLE_ERROR && !handle,
          "OpenDRIVE road without a planView accepted");
  bool rejected = false;
  try {
    RoutingMap map(COORD_WGS84, malformed.path);
  } catch (const std::runtime_error&) {
    rejected = true;
  }
  require(rejected, "RoutingMap accepted an invalid input file");
  RoutingMap valid(COORD_WGS84, mapPath);
  require(valid.getMapInterface() && valid.updateLocation(txPoint(0, 0, 0)), "RoutingMap rejected valid input");
}

void testSave(const char* mapPath) {
  TestFile source("regression-save-source.xodr");
  TestFile output("regression-save-output.xodr");
  TestFile database("regression-save-output.sqlite");
  copyMap(mapPath, source.path);
  Map map;
  require(hadmapConnect(source.path.c_str(), OPENDRIVE, &map.handle, false) == TX_HADMAP_HANDLE_OK,
          "could not load save fixture");
  const auto roadCount = readRoads(map.handle).size();
  const auto objectIds = readObjects(map.handle);
  require(hadmapOutput("regression-missing-directory/map.xodr", OPENDRIVE, map.handle) != TX_HADMAP_OK,
          "export to a missing directory reported success");
#ifdef _WIN32
  require(_chmod(source.path.c_str(), _S_IREAD) == 0, "could not mark source read-only");
  const int readOnlyResult = hadmapSave(map.handle);
  require(_chmod(source.path.c_str(), _S_IREAD | _S_IWRITE) == 0, "could not restore source permissions");
  require(readOnlyResult != TX_HADMAP_OK, "save to a read-only file reported success");
#endif
  require(hadmapOutput(output.path.c_str(), OPENDRIVE, map.handle) == TX_HADMAP_OK, "new OpenDRIVE export failed");
  require(hadmapOutput(output.path.c_str(), OPENDRIVE, map.handle) == TX_HADMAP_OK, "OpenDRIVE replacement failed");
  require(hadmapSave(map.handle) == TX_HADMAP_OK, "save after export failed");
  Map reopened;
  require(hadmapConnect(output.path.c_str(), OPENDRIVE, &reopened.handle, false) == TX_HADMAP_HANDLE_OK,
          "could not reopen OpenDRIVE export");
  require(readRoads(reopened.handle).size() == roadCount && readObjects(reopened.handle) == objectIds,
          "OpenDRIVE export changed roads or objects");
  const auto exportPath = database.path.c_str();
  require(hadmapOutput(exportPath, SQLITE, map.handle) == TX_HADMAP_OK, "SQLite export failed");
  require(hadmapOutput(exportPath, SQLITE, map.handle) != TX_HADMAP_OK, "duplicate SQLite export reported success");
  sqlite3* databaseHandle = nullptr;
  const int openResult = sqlite3_open_v2(exportPath, &databaseHandle, SQLITE_OPEN_READONLY, nullptr);
  int tasks = -1;
  if (openResult == SQLITE_OK) {
    sqlite3_stmt* count = nullptr;
    if (sqlite3_prepare_v2(databaseHandle, "SELECT COUNT(*) FROM TX_TASK", -1, &count, nullptr) == SQLITE_OK &&
        sqlite3_step(count) == SQLITE_ROW) {
      tasks = sqlite3_column_int(count, 0);
    }
    sqlite3_finalize(count);
  }
  sqlite3_close(databaseHandle);
  require(tasks == 1, "failed SQLite export left an extra task row");
  Map sqlite;
  require(hadmapConnect(exportPath, SQLITE, &sqlite.handle) == TX_HADMAP_HANDLE_OK, "could not reopen SQLite export");
  require(readRoads(sqlite.handle).size() == roadCount, "failed SQLite export modified existing roads");

  TestFile failureDatabase("regression-sqlite-failure.sqlite");
  sqliteOperation failingDatabase(failureDatabase.path);
  require(failingDatabase.connect() && failingDatabase.initialize(), "could not initialize failure database");
  sqlite3* control = nullptr;
  require(sqlite3_open(failureDatabase.path.c_str(), &control) == SQLITE_OK, "could not open failure database");
  const int triggerResult = sqlite3_exec(
      control,
      "CREATE TRIGGER fail_object_geometry BEFORE INSERT ON TX_OBJECT_GEOM "
      "WHEN (SELECT COUNT(*) FROM TX_OBJECT_GEOM) >= 1 "
      "BEGIN SELECT RAISE(ABORT, 'forced object geometry failure'); END;",
      nullptr, nullptr, nullptr);
  require(triggerResult == SQLITE_OK, "could not create failure trigger");
  tx_object_geom_vec objectGeometries(2);
  require(!failingDatabase.insertObjectGeoms(objectGeometries),
          "object geometry insert failure reported success");
  sqlite3_stmt* countStatement = nullptr;
  int insertedCount = -1;
  require(sqlite3_prepare_v2(control, "SELECT COUNT(*) FROM TX_OBJECT_GEOM", -1, &countStatement, nullptr) ==
              SQLITE_OK &&
              sqlite3_step(countStatement) == SQLITE_ROW,
          "could not inspect failed object geometry transaction");
  insertedCount = sqlite3_column_int(countStatement, 0);
  sqlite3_finalize(countStatement);
  sqlite3_close(control);
  require(insertedCount == 0, "failed object geometry transaction was not rolled back");
}

void testEdit(const char* mapPath) {
  TestFile source("regression-edit-source.xodr");
  copyMap(mapPath, source.path);
  Map map;
  require(hadmapConnect(source.path.c_str(), OPENDRIVE, &map.handle, false) == TX_HADMAP_HANDLE_OK,
          "could not load edit fixture");
  const auto oldObjects = readObjects(map.handle);
  auto road = readRoads(map.handle).front();
  const auto originalName = road->getName();
  const auto id = road->getId();
  road->setName("edited");
  auto missing = std::make_shared<txRoad>(*road);
  missing->setId(999999999);
  require(upDateRoads(map.handle, {road, missing}) == TX_HADMAP_DATA_ERROR, "partial road update reported success");
  txRoadPtr result;
  require(getRoad(map.handle, id, false, result) == TX_HADMAP_DATA_OK && result->getName() == originalName,
          "rejected batch changed a road");
  require(upDateRoads(map.handle, {road}) == TX_HADMAP_OK, "valid road update failed");
  require(readObjects(map.handle) == oldObjects, "road update removed associated map objects");
  require(hadmapSave(map.handle) == TX_HADMAP_OK, "could not save edited map");
  tinyxml2::XMLDocument document;
  require(document.LoadFile(source.path.c_str()) == tinyxml2::XML_SUCCESS, "saved map is invalid XML");
  auto* element = document.RootElement()->FirstChildElement("road");
  while (element && element->Unsigned64Attribute("id") != id) element = element->NextSiblingElement("road");
  require(element && element->Attribute("name", "edited"), "saved road name does not match the accepted update");
  Map reopened;
  require(hadmapConnect(source.path.c_str(), OPENDRIVE, &reopened.handle, false) == TX_HADMAP_HANDLE_OK,
          "could not reopen edited map");
  require(getRoad(reopened.handle, id, false, result) == TX_HADMAP_DATA_OK && readObjects(reopened.handle) == oldObjects,
          "saved edit lost the road or map objects");
}

void testQuery(const char* mapPath) {
  Map map;
  require(hadmapConnect(mapPath, OPENDRIVE, &map.handle, false) == TX_HADMAP_HANDLE_OK, "could not load query fixture");
  auto full = readRoads(map.handle).front();
  require(!full->getSections().empty(), "full road lacks sections");
  txRoadPtr road;
  require(getRoad(map.handle, full->getId(), false, road) == TX_HADMAP_DATA_OK && road->getSections().empty() &&
              road->getGeometry() && !road->getGeometry()->empty(),
          "road-only query must keep geometry and omit sections");
  txRoads roads;
  require(getRoads(map.handle, std::vector<roadpkid>{full->getId()}, false, roads) == TX_HADMAP_DATA_OK &&
              roads.front()->getSections().empty(),
          "ID list query ignored wholeData");
  require(getRoads(map.handle, false, roads) == TX_HADMAP_DATA_OK && roads.front()->getSections().empty(),
          "all-roads query ignored wholeData");
  const txPoint origin(0, 0, 0);
  const double radius = 1000;
  const double delta = radius / 111300;
  txLanes byRadius, byEnvelope;
  const int status = getLanes(map.handle, origin, radius, byRadius);
  require(status == getLanes(map.handle, PointVec{{-delta, -delta, 0}, {delta, delta, 0}}, byEnvelope) &&
              byRadius.size() == byEnvelope.size(),
          "radius query did not use the documented metre-based envelope");
  require(getLanes(map.handle, origin, -1, byRadius) == TX_HADMAP_PARAM_ERROR &&
              getLanes(map.handle, origin, std::numeric_limits<double>::infinity(), byRadius) == TX_HADMAP_PARAM_ERROR,
          "negative or non-finite query radius accepted");
}

void testQueue() {
  BlockingQueue<int> queue;
  std::promise<void> entering;
  auto consumer = std::async(std::launch::async, [&] {
    entering.set_value();
    int value = 0;
    return queue.pop(value);
  });
  entering.get_future().wait();
  std::this_thread::sleep_for(std::chrono::milliseconds(30));
  queue.stop();
  const bool woke = consumer.wait_for(std::chrono::seconds(1)) == std::future_status::ready;
  if (!woke) queue.push(42);
  require(!consumer.get() && woke, "stop did not wake the waiting consumer");
  require(!queue.push(1), "closed queue accepted an item");
}
}  // namespace

int main(int argc, char** argv) {
  if (argc != 3) return 1;
  try {
    const std::string test = argv[1];
    if (test == "load") testLoad(argv[2]);
    else if (test == "save") testSave(argv[2]);
    else if (test == "edit") testEdit(argv[2]);
    else if (test == "query") testQuery(argv[2]);
    else if (test == "queue") testQueue();
    else throw std::runtime_error("Unknown test case");
  } catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
