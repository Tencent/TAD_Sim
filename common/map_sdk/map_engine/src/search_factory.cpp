// Copyright 2024 Tencent Inc. All rights reserved.
//

#include "mapengine/search_factory.h"
#include "mapengine/local_search.h"
#include "mapengine/mem_search.h"
#include "mapengine/mem_search_ex.h"
#include "mapengine/remote_search.h"

namespace hadmap {
SearchFactory::SearchFactory() {}

SearchFactory::~SearchFactory() {}

SearchFactory* SearchFactory::getInstance() {
  static SearchFactory factory;
  return &factory;
}

ISearchPtr SearchFactory::getSearchInterface(MAP_DATA_TYPE type, const std::string& info, bool doubleRoad) {
  if (type == REMOTE) {
    return ISearchPtr(new RemoteSearch(type, info));
  } else if (type == MEMORY) {
    return ISearchPtr(new CloudSearch(type, info));
  } else if (type == OPENDRIVE) {
    return ISearchPtr(new OpenDriveSearch(type, info, doubleRoad));
  } else if (type == SQLITE) {
    return ISearchPtr(new LocalSearch(type, info));
  }
  return nullptr;
}

ISearchPtr SearchFactory::getSearchAreaInterface(
    MAP_DATA_TYPE type, const std::string& info,
    std::vector<std::tuple<hadmap::txPoint /*left_bottom*/, hadmap::txPoint /*right_top*/> > map_range_list) {
  if (type == REMOTE) {
    return nullptr;
  } else if (type == MEMORY) {
    return ISearchPtr(new CloudSearch(type, info));
  } else if (type == OPENDRIVE) {
    return ISearchPtr(new OpenDriveSearch(type, info, map_range_list));
  } else if (type == SQLITE) {
    return ISearchPtr(new LocalSearch(type, info));
  }
  return nullptr;
}
}  // namespace hadmap
