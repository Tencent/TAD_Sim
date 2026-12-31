// Copyright 2024 Tencent Inc. All rights reserved.
//
// This file defines the class Map.

#include "hadmap_map.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <mutex>
#include <proj.h>
#include <set>
#include <stdexcept>
#include <string>
#include <tinyxml2.h>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

#include "common/coord_trans.h"
#include "common/map_util.h"
#include "mapengine/hadmap_codes.h"
#include "mapengine/hadmap_engine.h"
#include "structs/hadmap_curve.h"
#include "structs/hadmap_lane.h"
#include "structs/hadmap_lanelink.h"
#include "structs/hadmap_junction.h"
#include "structs/hadmap_road.h"
#include "structs/hadmap_section.h"
#include "types/map_defs.h"
#include "utils.h"

namespace hadmap {
namespace {

constexpr double kBoundaryEpsilon = 1e-7;
constexpr double kGeometryEpsilon = 1e-9;
constexpr double kWorldLaneCorridor = 5.0;
// Coordinator rev2 keeps the conservative 5 cm disambiguation gap; nearby
// ordinary-lane candidates are gathered from a 10 m WGS84 search envelope.
constexpr double kWorldLaneAmbiguityGap = 0.05;
constexpr double kWorldLaneNearbyRadiusMeters = 10.0;
constexpr double kConnectorClosureTolerance = 0.1;
constexpr double kPi = 3.14159265358979323846;

double Clamp(double value, double lower, double upper) {
  return std::max(lower, std::min(value, upper));
}

double NormalizeAngle(double angle) {
  const double two_pi = 2.0 * 3.14159265358979323846;
  while (angle > 3.14159265358979323846) angle -= two_pi;
  while (angle <= -3.14159265358979323846) angle += two_pi;
  return angle;
}

std::string CanonicalDirection(const std::string& direction) {
  if (direction.empty() || direction == "T" || direction == "Straight") return "T";
  if (direction == "L" || direction == "L0" || direction == "Left") return "L";
  if (direction == "R" || direction == "R0" || direction == "Right") return "R";
  return direction;
}

std::string LinkDirection(const txLaneLinkPtr& link) {
  return CanonicalDirection(CalDirection(link->getDeltaDierction()));
}

double LaneDirectionSign(int64_t lane_id) { return lane_id < 0 ? 1.0 : -1.0; }

double LaneTravelStartS(int64_t lane_id, double nominal_start, double nominal_end) {
  return lane_id < 0 ? nominal_start : nominal_end;
}

double LaneTravelEndS(int64_t lane_id, double nominal_start, double nominal_end) {
  return lane_id < 0 ? nominal_end : nominal_start;
}

std::string TrimWhitespace(const std::string& value) {
  const size_t first = value.find_first_not_of(" \t\r\n");
  if (first == std::string::npos) return std::string();
  const size_t last = value.find_last_not_of(" \t\r\n");
  return value.substr(first, last - first + 1);
}

double BuildPolylineArcs(const PointVec& points, std::vector<double>& arcs) {
  arcs.assign(points.size(), 0.0);
  for (size_t i = 1; i < points.size(); ++i) {
    const double dx = points[i].x - points[i - 1].x;
    const double dy = points[i].y - points[i - 1].y;
    arcs[i] = arcs[i - 1] + std::hypot(dx, dy);
  }
  return arcs.empty() ? 0.0 : arcs.back();
}

PointVec Wgs84Envelope(const txPoint& center, double radius_meters) {
  const double latitude_radians = center.y * kPi / 180.0;
  const double longitude_scale = std::max(0.1, std::fabs(std::cos(latitude_radians)));
  const double latitude_delta = radius_meters / 111300.0;
  const double longitude_delta = latitude_delta / longitude_scale;
  PointVec envelope;
  envelope.emplace_back(center.x - longitude_delta, center.y - latitude_delta, center.z);
  envelope.emplace_back(center.x + longitude_delta, center.y + latitude_delta, center.z);
  return envelope;
}

bool FindSegmentOnPolyline(const PointVec& points, const std::vector<double>& arcs, double arc,
                           size_t& left, double& fraction) {
  if (points.size() < 2 || arcs.size() != points.size()) return false;
  const double total = arcs.back();
  if (!std::isfinite(total) || total <= kGeometryEpsilon) return false;
  const double clamped = Clamp(arc, 0.0, total);
  if (clamped <= kGeometryEpsilon) {
    for (size_t i = 0; i + 1 < arcs.size(); ++i) {
      if (arcs[i + 1] - arcs[i] > kGeometryEpsilon) {
        left = i;
        fraction = 0.0;
        return true;
      }
    }
    return false;
  }
  if (clamped >= total - kGeometryEpsilon) {
    for (size_t i = arcs.size() - 2;; --i) {
      if (arcs[i + 1] - arcs[i] > kGeometryEpsilon) {
        left = i;
        fraction = 1.0;
        return true;
      }
      if (i == 0) break;
    }
    return false;
  }
  auto it = std::upper_bound(arcs.begin(), arcs.end(), clamped);
  size_t right = static_cast<size_t>(it - arcs.begin());
  if (right >= arcs.size()) right = arcs.size() - 1;
  while (right > 0 && arcs[right] - arcs[right - 1] <= kGeometryEpsilon) --right;
  if (right == 0 || arcs[right] - arcs[right - 1] <= kGeometryEpsilon) {
    for (size_t i = 0; i + 1 < arcs.size(); ++i) {
      if (arcs[i + 1] - arcs[i] > kGeometryEpsilon) {
        left = i;
        fraction = Clamp((clamped - arcs[i]) / (arcs[i + 1] - arcs[i]), 0.0, 1.0);
        return true;
      }
    }
    return false;
  }
  left = right - 1;
  fraction = Clamp((clamped - arcs[left]) / (arcs[right] - arcs[left]), 0.0, 1.0);
  return true;
}

struct PolylineProjection {
  size_t segment = 0;
  double fraction = 0.0;
  double arc = 0.0;
  double offset = 0.0;
  double distance = 0.0;
  double heading = 0.0;
};

bool ProjectPointToPolyline(const PointVec& points, const std::vector<double>& arcs, double x,
                            double y, PolylineProjection& projection) {
  if (points.size() < 2 || arcs.size() != points.size()) return false;
  double best_distance_squared = std::numeric_limits<double>::max();
  bool found = false;
  for (size_t i = 0; i + 1 < points.size(); ++i) {
    const double dx = points[i + 1].x - points[i].x;
    const double dy = points[i + 1].y - points[i].y;
    const double length_squared = dx * dx + dy * dy;
    if (length_squared <= kGeometryEpsilon * kGeometryEpsilon) continue;
    const double t = Clamp(
        ((x - points[i].x) * dx + (y - points[i].y) * dy) / length_squared, 0.0, 1.0);
    const double closest_x = points[i].x + t * dx;
    const double closest_y = points[i].y + t * dy;
    const double distance_squared =
        (x - closest_x) * (x - closest_x) + (y - closest_y) * (y - closest_y);
    if (distance_squared >= best_distance_squared) continue;
    best_distance_squared = distance_squared;
    const double length = std::sqrt(length_squared);
    projection.segment = i;
    projection.fraction = t;
    projection.arc = arcs[i] + t * (arcs[i + 1] - arcs[i]);
    projection.offset =
        ((x - closest_x) * (-dy) + (y - closest_y) * dx) / length;
    projection.distance = std::sqrt(distance_squared);
    projection.heading = std::atan2(dy, dx);
    found = true;
  }
  return found;
}

txPoint InterpolatePoint(const txPoint& first, const txPoint& second, double fraction) {
  return txPoint(first.x + (second.x - first.x) * fraction,
                 first.y + (second.y - first.y) * fraction,
                 first.z + (second.z - first.z) * fraction, first.w, first.h);
}

double Wgs84HeadingBetween(const txPoint& first, const txPoint& second) {
  double x = second.x;
  double y = second.y;
  double z = 0.0;
  coord_trans_api::lonlat2enu(x, y, z, first.x, first.y, 0.0);
  return std::atan2(y, x);
}

std::string ProjError(PJ_CONTEXT* context) {
  if (!context) return "PROJ context is unavailable";
  const int code = proj_context_errno(context);
  if (code == 0) return "unknown PROJ error";
  const char* message = proj_context_errno_string(context, code);
  return message ? std::string(message) : ("PROJ error " + std::to_string(code));
}

}  // namespace

struct Map::MapProjection {
  PJ_CONTEXT* context = nullptr;
  PJ* transform = nullptr;

  ~MapProjection() {
    if (transform) proj_destroy(transform);
    if (context) proj_context_destroy(context);
  }
};

Map::Map() {}
Map::~Map() { Release(); }

bool Map::operator==(const Map& other) const { return _maphandler == other._maphandler; }

bool Map::Load(const std::string& fname) {
  auto pos = fname.find_last_of(".");
  if (pos == std::string::npos) return false;
  const std::string ext = fname.substr(pos);
  if (_kHadmapTypeDict.count(ext) == 0) return false;

  if (_maphandler) {
    Release();
  } else {
    _ClearMapMetadata();
  }
  const MAP_DATA_TYPE map_type = _kHadmapTypeDict.at(ext);
  const bool loaded =
      hadmapConnect(fname.c_str(), map_type, &_maphandler, false) == TX_HADMAP_HANDLE_OK;
  if (loaded) _LoadMapMetadata(fname);
  return loaded;
}

void Map::Release() {
  hadmapClose(&_maphandler);
  _maphandler = nullptr;
  _ClearMapMetadata();
}

void Map::_ClearMapMetadata() {
  _road_metadata.clear();
  _connections.clear();
  _use_nominal_station_distance = false;
  _max_connector_length = 0.0;
  _geo_reference.clear();
  {
    std::lock_guard<std::mutex> lock(_projection_mutex);
    _projection.reset();
  }
}

bool Map::_LoadMapMetadata(const std::string& fname) {
  _ClearMapMetadata();
  auto dot = fname.find_last_of('.');
  if (dot == std::string::npos || fname.substr(dot) != ".xodr") return false;

  tinyxml2::XMLDocument document;
  if (document.LoadFile(fname.c_str()) != tinyxml2::XML_SUCCESS) return false;
  tinyxml2::XMLElement* root = document.FirstChildElement("OpenDRIVE");
  if (!root) return false;
  tinyxml2::XMLElement* header = root->FirstChildElement("header");
  double header_west = 0.0;
  double header_south = 0.0;
  const char* geo_reference = nullptr;
  if (header) {
    header->QueryDoubleAttribute("west", &header_west);
    header->QueryDoubleAttribute("south", &header_south);
    if (tinyxml2::XMLElement* element = header->FirstChildElement("geoReference")) {
      geo_reference = element->GetText();
    }
  }
  _geo_reference = geo_reference ? TrimWhitespace(geo_reference) : std::string();
  // Without a geoReference the local map units are the metric station system.
  _use_nominal_station_distance = header && _geo_reference.empty();

  struct ParsedLane {
    int64_t lane_id = 0;
    double width = 0.0;
    bool constant_width = false;
    std::vector<LaneWidthRecord> width_records;
  };

  struct ParsedSection {
    double start = 0.0;
    std::vector<int64_t> lane_ids;
    std::unordered_map<int64_t, LaneMetadata> lane_metadata;
  };

  bool found_road = false;
  for (tinyxml2::XMLElement* road = root->FirstChildElement("road"); road;
       road = road->NextSiblingElement("road")) {
    uint64_t road_id = 0;
    double road_length = 0.0;
    if (road->QueryUnsigned64Attribute("id", &road_id) != tinyxml2::XML_SUCCESS ||
        road->QueryDoubleAttribute("length", &road_length) != tinyxml2::XML_SUCCESS ||
        road_length <= 0.0) {
      continue;
    }

    RoadMetadata metadata;
    metadata.length = road_length;
    int64_t junction_id = -1;
    if (road->QueryInt64Attribute("junction", &junction_id) == tinyxml2::XML_SUCCESS && junction_id >= 0) {
      metadata.junction_id = static_cast<junctionpkid>(junction_id);
    }
    if (tinyxml2::XMLElement* elevation_profile = road->FirstChildElement("elevationProfile")) {
      int elevation_records = 0;
      for (tinyxml2::XMLElement* elevation = elevation_profile->FirstChildElement("elevation");
           elevation; elevation = elevation->NextSiblingElement("elevation")) {
        ++elevation_records;
        double a = 0.0;
        double b = 0.0;
        double c = 0.0;
        double d = 0.0;
        elevation->QueryDoubleAttribute("a", &a);
        elevation->QueryDoubleAttribute("b", &b);
        elevation->QueryDoubleAttribute("c", &c);
        elevation->QueryDoubleAttribute("d", &d);
        if (elevation_records > 1 || std::fabs(a) > 1e-9 || std::fabs(b) > 1e-9 ||
            std::fabs(c) > 1e-9 || std::fabs(d) > 1e-9) {
          metadata.level_elevation = false;
        }
      }
    }
    if (tinyxml2::XMLElement* plan_view = road->FirstChildElement("planView")) {
      for (tinyxml2::XMLElement* geometry = plan_view->FirstChildElement("geometry"); geometry;
           geometry = geometry->NextSiblingElement("geometry")) {
        PlanViewGeometry parsed_geometry;
        geometry->QueryDoubleAttribute("s", &parsed_geometry.s);
        geometry->QueryDoubleAttribute("x", &parsed_geometry.x);
        geometry->QueryDoubleAttribute("y", &parsed_geometry.y);
        geometry->QueryDoubleAttribute("hdg", &parsed_geometry.hdg);
        geometry->QueryDoubleAttribute("length", &parsed_geometry.length);
        parsed_geometry.x += header_west;
        parsed_geometry.y += header_south;
        if (tinyxml2::XMLElement* line = geometry->FirstChildElement("line")) {
          (void)line;
          parsed_geometry.type = PlanViewType::Line;
        } else if (tinyxml2::XMLElement* arc = geometry->FirstChildElement("arc")) {
          arc->QueryDoubleAttribute("curvature", &parsed_geometry.curvature);
          parsed_geometry.type = PlanViewType::Arc;
        } else if (tinyxml2::XMLElement* spiral = geometry->FirstChildElement("spiral")) {
          spiral->QueryDoubleAttribute("curvStart", &parsed_geometry.curv_start);
          spiral->QueryDoubleAttribute("curvEnd", &parsed_geometry.curv_end);
          parsed_geometry.type = PlanViewType::Spiral;
        } else if (tinyxml2::XMLElement* poly3 = geometry->FirstChildElement("paramPoly3")) {
          poly3->QueryDoubleAttribute("aU", &parsed_geometry.a_u);
          poly3->QueryDoubleAttribute("bU", &parsed_geometry.b_u);
          poly3->QueryDoubleAttribute("cU", &parsed_geometry.c_u);
          poly3->QueryDoubleAttribute("dU", &parsed_geometry.d_u);
          poly3->QueryDoubleAttribute("aV", &parsed_geometry.a_v);
          poly3->QueryDoubleAttribute("bV", &parsed_geometry.b_v);
          poly3->QueryDoubleAttribute("cV", &parsed_geometry.c_v);
          poly3->QueryDoubleAttribute("dV", &parsed_geometry.d_v);
          const char* p_range = poly3->Attribute("pRange");
          parsed_geometry.normalized = !p_range || std::string(p_range) != "arcLength";
          parsed_geometry.type = PlanViewType::ParamPoly3;
        }
        metadata.plan_view.push_back(parsed_geometry);
      }
    }

    std::vector<ParsedSection> sections;
    tinyxml2::XMLElement* lanes = road->FirstChildElement("lanes");
    if (lanes) {
      bool lane_offset_constant = true;
      double lane_offset_value = 0.0;
      int lane_offset_records = 0;
      for (tinyxml2::XMLElement* lane_offset = lanes->FirstChildElement("laneOffset"); lane_offset;
           lane_offset = lane_offset->NextSiblingElement("laneOffset")) {
        ++lane_offset_records;
        double s = 0.0;
        double a = 0.0;
        double b = 0.0;
        double c = 0.0;
        double d = 0.0;
        lane_offset->QueryDoubleAttribute("s", &s);
        lane_offset->QueryDoubleAttribute("a", &a);
        lane_offset->QueryDoubleAttribute("b", &b);
        lane_offset->QueryDoubleAttribute("c", &c);
        lane_offset->QueryDoubleAttribute("d", &d);
        if (lane_offset_records > 1 || std::fabs(s) > 1e-9 || std::fabs(b) > 1e-9 ||
            std::fabs(c) > 1e-9 || std::fabs(d) > 1e-9) {
          lane_offset_constant = false;
        }
        lane_offset_value = a;
      }
      metadata.reliable_lane_offset = lane_offset_constant;
      metadata.lane_offset = lane_offset_constant ? lane_offset_value : 0.0;

      for (tinyxml2::XMLElement* section = lanes->FirstChildElement("laneSection"); section;
           section = section->NextSiblingElement("laneSection")) {
        double start = 0.0;
        if (section->QueryDoubleAttribute("s", &start) != tinyxml2::XML_SUCCESS) start = 0.0;
        ParsedSection parsed;
        parsed.start = start;
        std::vector<ParsedLane> left_lanes;
        std::vector<ParsedLane> right_lanes;
        const char* groups[] = {"left", "center", "right"};
        for (const char* group_name : groups) {
          tinyxml2::XMLElement* group = section->FirstChildElement(group_name);
          if (!group) continue;
          for (tinyxml2::XMLElement* lane = group->FirstChildElement("lane"); lane;
               lane = lane->NextSiblingElement("lane")) {
            int64_t lane_id = 0;
            if (lane->QueryInt64Attribute("id", &lane_id) != tinyxml2::XML_SUCCESS || lane_id == 0) {
              continue;
            }
            parsed.lane_ids.push_back(lane_id);

            ParsedLane parsed_lane;
            parsed_lane.lane_id = lane_id;
            int width_records = 0;
            bool width_constant = true;
            for (tinyxml2::XMLElement* width = lane->FirstChildElement("width"); width;
                 width = width->NextSiblingElement("width")) {
              double s_offset = 0.0;
              double a = 0.0;
              double b = 0.0;
              double c = 0.0;
              double d = 0.0;
              width->QueryDoubleAttribute("sOffset", &s_offset);
              width->QueryDoubleAttribute("a", &a);
              width->QueryDoubleAttribute("b", &b);
              width->QueryDoubleAttribute("c", &c);
              width->QueryDoubleAttribute("d", &d);
              if (width_records == 0) {
                parsed_lane.width = a;
              } else if (std::fabs(a - parsed_lane.width) > 1e-9) {
                width_constant = false;
              }
              if (std::fabs(b) > 1e-9 || std::fabs(c) > 1e-9 || std::fabs(d) > 1e-9) {
                width_constant = false;
              }
              LaneWidthRecord record;
              record.s_offset = s_offset;
              record.a = a;
              record.b = b;
              record.c = c;
              record.d = d;
              parsed_lane.width_records.push_back(record);
              ++width_records;
            }
            parsed_lane.constant_width =
                width_records > 0 && width_constant && parsed_lane.width > 0.0 &&
                std::isfinite(parsed_lane.width);
            if (lane_id < 0) {
              right_lanes.push_back(parsed_lane);
            } else {
              left_lanes.push_back(parsed_lane);
            }
          }
        }

        std::sort(right_lanes.begin(), right_lanes.end(),
                  [](const ParsedLane& left, const ParsedLane& right) {
                    return left.lane_id > right.lane_id;
                  });
        double cursor = lane_offset_value;
        bool chain_constant = lane_offset_constant;
        for (const auto& lane : right_lanes) {
          LaneMetadata lane_metadata;
          lane_metadata.widths = lane.width_records;
          if (chain_constant && lane.constant_width) {
            cursor -= lane.width / 2.0;
            lane_metadata.center_offset = cursor;
            lane_metadata.reliable_center_offset = true;
            cursor -= lane.width / 2.0;
          } else {
            chain_constant = false;
          }
          parsed.lane_metadata[lane.lane_id] = lane_metadata;
        }

        std::sort(left_lanes.begin(), left_lanes.end(),
                  [](const ParsedLane& left, const ParsedLane& right) {
                    return left.lane_id < right.lane_id;
                  });
        cursor = lane_offset_value;
        chain_constant = lane_offset_constant;
        for (const auto& lane : left_lanes) {
          LaneMetadata lane_metadata;
          lane_metadata.widths = lane.width_records;
          if (chain_constant && lane.constant_width) {
            cursor += lane.width / 2.0;
            lane_metadata.center_offset = cursor;
            lane_metadata.reliable_center_offset = true;
            cursor += lane.width / 2.0;
          } else {
            chain_constant = false;
          }
          parsed.lane_metadata[lane.lane_id] = lane_metadata;
        }
        sections.push_back(std::move(parsed));
      }
    }
    std::sort(sections.begin(), sections.end(),
              [](const ParsedSection& left, const ParsedSection& right) {
                return left.start < right.start;
              });
    for (auto& section : sections) {
      metadata.section_starts.push_back(section.start);
      metadata.lane_ids.push_back(std::move(section.lane_ids));
      metadata.lane_metadata.push_back(std::move(section.lane_metadata));
    }
    if (metadata.junction_id != JUNC_PKID_INVALID) {
      _max_connector_length = std::max(_max_connector_length, metadata.length);
    }
    _road_metadata[road_id] = std::move(metadata);
    found_road = true;
  }

  for (tinyxml2::XMLElement* junction = root->FirstChildElement("junction"); junction;
       junction = junction->NextSiblingElement("junction")) {
    for (tinyxml2::XMLElement* connection = junction->FirstChildElement("connection"); connection;
         connection = connection->NextSiblingElement("connection")) {
      uint64_t incoming = 0;
      uint64_t connecting = 0;
      if (connection->QueryUnsigned64Attribute("incomingRoad", &incoming) != tinyxml2::XML_SUCCESS ||
          connection->QueryUnsigned64Attribute("connectingRoad", &connecting) != tinyxml2::XML_SUCCESS) {
        continue;
      }
      ConnectionMetadata metadata;
      metadata.incoming_road = incoming;
      metadata.connecting_road = connecting;
      for (tinyxml2::XMLElement* lane_link = connection->FirstChildElement("laneLink"); lane_link;
           lane_link = lane_link->NextSiblingElement("laneLink")) {
        int64_t from = 0;
        int64_t to = 0;
        if (lane_link->QueryInt64Attribute("from", &from) == tinyxml2::XML_SUCCESS &&
            lane_link->QueryInt64Attribute("to", &to) == tinyxml2::XML_SUCCESS) {
          metadata.lane_links.emplace_back(from, to);
        }
      }
      _connections.push_back(std::move(metadata));
    }
  }
  return found_road;
}

txJunctions Map::GetAllJunctions() {
  txJunctions junctions;
  getJunctions(_maphandler, junctions);
  return junctions;
}

std::shared_ptr<Waypoint> Map::GetWaypoint(uint64_t road_id, int64_t lane_id, double offset, double s) {
  return std::make_shared<Waypoint>(shared_from_this(), Position(PositionLane(road_id, lane_id, offset, s)));
}

bool Map::_HasGeoReference() const { return !_geo_reference.empty(); }

void Map::_EnsureProjection() const {
  if (_projection && _projection->transform) return;
  if (_geo_reference.empty()) {
    throw std::runtime_error("Cannot initialize PROJ: map has no geoReference");
  }

  std::unique_ptr<MapProjection> created(new MapProjection());
  created->context = proj_context_create();
  if (!created->context) {
    throw std::runtime_error("Cannot initialize PROJ: failed to create context");
  }
  proj_log_level(created->context, PJ_LOG_NONE);
  proj_context_set_enable_network(created->context, 0);

  const std::string wgs84 = "+proj=longlat +datum=WGS84 +no_defs";
  PJ* raw = proj_create_crs_to_crs(created->context, wgs84.c_str(), _geo_reference.c_str(),
                                   nullptr);
  if (!raw) {
    const std::string error = ProjError(created->context);
    throw std::runtime_error("Cannot initialize PROJ for geoReference '" + _geo_reference +
                             "': " + error);
  }
  PJ* normalized = proj_normalize_for_visualization(created->context, raw);
  if (!normalized) {
    const std::string error = ProjError(created->context);
    proj_destroy(raw);
    throw std::runtime_error("Cannot normalize PROJ axis order for geoReference '" +
                             _geo_reference + "': " + error);
  }
  proj_destroy(raw);
  created->transform = normalized;
  _projection = std::move(created);
}

txPoint Map::_ProjectToCrs(const txPoint& point, const char* source) const {
  std::lock_guard<std::mutex> lock(_projection_mutex);
  _EnsureProjection();
  const PJ_COORD input = proj_coord(point.x, point.y, point.z, 0.0);
  const PJ_COORD output = proj_trans(_projection->transform, PJ_FWD, input);
  if (!std::isfinite(output.xyz.x) || !std::isfinite(output.xyz.y) ||
      !std::isfinite(output.xyz.z)) {
    throw std::runtime_error("Cannot project " + std::string(source) +
                             " from WGS84 through geoReference: " +
                             ProjError(_projection->context));
  }
  return txPoint(output.xyz.x, output.xyz.y, output.xyz.z);
}

txPoint Map::_UnprojectFromCrs(const txPoint& point, const char* source) const {
  std::lock_guard<std::mutex> lock(_projection_mutex);
  _EnsureProjection();
  const PJ_COORD input = proj_coord(point.x, point.y, point.z, 0.0);
  const PJ_COORD output = proj_trans(_projection->transform, PJ_INV, input);
  if (!std::isfinite(output.xyz.x) || !std::isfinite(output.xyz.y) ||
      !std::isfinite(output.xyz.z)) {
    throw std::runtime_error("Cannot unproject " + std::string(source) +
                             " from geoReference to WGS84: " +
                             ProjError(_projection->context));
  }
  return txPoint(output.xyz.x, output.xyz.y, output.xyz.z);
}

bool Map::_BuildProjectedCurve(const txCurve* curve, ProjectedCurve& projected,
                               std::string& reason) const {
  projected = ProjectedCurve();
  reason.clear();
  const txLineCurve* line_curve = dynamic_cast<const txLineCurve*>(curve);
  if (!line_curve) {
    reason = "geometry is not a sampled line curve";
    return false;
  }
  if (line_curve->getCoordType() != COORD_WGS84) {
    reason = "geometry is not stored in WGS84";
    return false;
  }
  PointVec source_points;
  line_curve->getPoints(source_points);
  if (source_points.size() < 2) {
    reason = "geometry has fewer than two points";
    return false;
  }
  projected.source_points = source_points;
  projected.crs_points.resize(source_points.size());
  for (size_t i = 0; i < source_points.size(); ++i) {
    txPoint point(source_points[i].x, source_points[i].y, source_points[i].z);
    if (_HasGeoReference()) {
      point = _ProjectToCrs(point, "geometry point");
    } else if (_use_nominal_station_distance) {
      coord_trans_api::lonlat2mercator(point.x, point.y);
    } else {
      reason = "geometry has no supported coordinate frame";
      return false;
    }
    projected.crs_points[i] = point;
  }
  projected.total_length = BuildPolylineArcs(projected.crs_points, projected.arc_lengths);
  if (!std::isfinite(projected.total_length) ||
      projected.total_length <= kGeometryEpsilon) {
    reason = "projected geometry has zero planar length";
    return false;
  }
  return true;
}

bool Map::_BuildProjectedLaneState(LaneState& state, std::string& reason) const {
  reason.clear();
  if (!state.lane || !state.lane->getGeometry()) {
    reason = "lane has no geometry";
    return false;
  }
  if (_HasGeoReference() || _use_nominal_station_distance) {
    auto metadata = _road_metadata.find(state.lane->getRoadId());
    if (metadata != _road_metadata.end()) {
      ProjectedCurve analytic;
      std::string analytic_reason;
      if (_BuildAnalyticLaneCurve(metadata->second, state.lane->getId(),
                                  state.nominal_start, state.nominal_end,
                                  analytic, analytic_reason)) {
        state.projected = std::move(analytic);
        return true;
      }
    }
  }
  ProjectedCurve lane_curve;
  if (!_BuildProjectedCurve(state.lane->getGeometry(), lane_curve, reason)) return false;

  txRoadPtr road;
  if (!_maphandler ||
      getRoad(_maphandler, state.lane->getRoadId(), false, road) != TX_HADMAP_DATA_OK || !road ||
      !road->getGeometry()) {
    reason = "lane road reference geometry is unavailable";
    return false;
  }
  ProjectedCurve road_curve;
  if (!_BuildProjectedCurve(road->getGeometry(), road_curve, reason)) return false;
  auto metadata = _road_metadata.find(state.lane->getRoadId());
  if (metadata == _road_metadata.end() || metadata->second.length <= kGeometryEpsilon) {
    reason = "lane road metadata is unavailable";
    return false;
  }
  const double station_scale = metadata->second.length / road_curve.total_length;
  if (!std::isfinite(station_scale) || station_scale <= 0.0) {
    reason = "lane road projected station scale is invalid";
    return false;
  }

  std::vector<double> stations(lane_curve.crs_points.size(), 0.0);
  for (size_t i = 0; i < lane_curve.crs_points.size(); ++i) {
    PolylineProjection projection;
    if (!ProjectPointToPolyline(road_curve.crs_points, road_curve.arc_lengths,
                                lane_curve.crs_points[i].x, lane_curve.crs_points[i].y,
                                projection)) {
      reason = "lane center cannot be mapped onto the projected road reference line";
      return false;
    }
    stations[i] = projection.arc * station_scale;
    if (!std::isfinite(stations[i]) || (i > 0 && stations[i] + 1e-4 < stations[i - 1])) {
      reason = "projected lane center station mapping is not monotonic";
      return false;
    }
  }

  const double tolerance = std::max(0.1, 0.005 * (state.nominal_end - state.nominal_start));
  if (stations.front() < state.nominal_start - tolerance ||
      stations.front() > state.nominal_start + tolerance ||
      stations.back() < state.nominal_end - tolerance ||
      stations.back() > state.nominal_end + tolerance) {
    reason = "projected lane geometry does not cover the original lane section";
    return false;
  }

  PointVec crs_points = lane_curve.crs_points;
  PointVec source_points = lane_curve.source_points;
  const std::vector<double> original_arcs = lane_curve.arc_lengths;
  if (stations.front() > state.nominal_start + 1e-9) {
    bool extended = false;
    for (size_t i = 1; i < crs_points.size(); ++i) {
      const double station_span = stations[i] - stations[0];
      const double arc_span = original_arcs[i] - original_arcs[0];
      if (station_span <= kGeometryEpsilon || arc_span <= kGeometryEpsilon) continue;
      const double ratio = (stations[0] - state.nominal_start) / station_span;
      if (!std::isfinite(ratio) || ratio < 0.0 || ratio > 0.5) break;
      const double ux = (crs_points[i].x - crs_points[0].x) / arc_span;
      const double uy = (crs_points[i].y - crs_points[0].y) / arc_span;
      const double uz = (crs_points[i].z - crs_points[0].z) / arc_span;
      crs_points[0].x -= ux * ratio * arc_span;
      crs_points[0].y -= uy * ratio * arc_span;
      crs_points[0].z -= uz * ratio * arc_span;
      source_points[0].x -= (source_points[i].x - source_points[0].x) * ratio;
      source_points[0].y -= (source_points[i].y - source_points[0].y) * ratio;
      source_points[0].z -= (source_points[i].z - source_points[0].z) * ratio;
      stations[0] = state.nominal_start;
      extended = true;
      break;
    }
    if (!extended) {
      reason = "projected lane geometry cannot be closed to its section start";
      return false;
    }
  }
  if (stations.back() < state.nominal_end - 1e-9) {
    bool extended = false;
    const size_t last = crs_points.size() - 1;
    for (size_t i = last; i > 0; --i) {
      const double station_span = stations[last] - stations[i - 1];
      const double arc_span = original_arcs[last] - original_arcs[i - 1];
      if (station_span <= kGeometryEpsilon || arc_span <= kGeometryEpsilon) continue;
      const double ratio = (state.nominal_end - stations[last]) / station_span;
      if (!std::isfinite(ratio) || ratio < 0.0 || ratio > 0.5) break;
      const double ux = (crs_points[last].x - crs_points[i - 1].x) / arc_span;
      const double uy = (crs_points[last].y - crs_points[i - 1].y) / arc_span;
      const double uz = (crs_points[last].z - crs_points[i - 1].z) / arc_span;
      crs_points[last].x += ux * ratio * arc_span;
      crs_points[last].y += uy * ratio * arc_span;
      crs_points[last].z += uz * ratio * arc_span;
      source_points[last].x += (source_points[last].x - source_points[i - 1].x) * ratio;
      source_points[last].y += (source_points[last].y - source_points[i - 1].y) * ratio;
      source_points[last].z += (source_points[last].z - source_points[i - 1].z) * ratio;
      stations[last] = state.nominal_end;
      extended = true;
      break;
    }
    if (!extended) {
      reason = "projected lane geometry cannot be closed to its section end";
      return false;
    }
  }
  for (double& station : stations) {
    station = Clamp(station, state.nominal_start, state.nominal_end);
  }
  stations.front() = state.nominal_start;
  stations.back() = state.nominal_end;
  for (size_t i = 1; i < stations.size(); ++i) {
    if (stations[i] + 1e-6 < stations[i - 1]) {
      reason = "projected lane center station mapping is not monotonic";
      return false;
    }
  }

  state.projected.source_points = std::move(source_points);
  state.projected.crs_points = std::move(crs_points);
  state.projected.stations = std::move(stations);
  state.projected.total_length =
      BuildPolylineArcs(state.projected.crs_points, state.projected.arc_lengths);
  if (!std::isfinite(state.projected.total_length) ||
      state.projected.total_length <= kGeometryEpsilon) {
    reason = "projected lane center has zero planar length";
    return false;
  }
  return true;
}

double Map::_LaneGeometryArcAtStation(const LaneState& state, double s) const {
  const ProjectedCurve& curve = state.projected;
  if (curve.stations.size() < 2 || curve.stations.size() != curve.arc_lengths.size()) {
    return state.geometry_s;
  }
  if (s <= curve.stations.front()) return curve.arc_lengths.front();
  if (s >= curve.stations.back()) return curve.arc_lengths.back();
  for (size_t i = 0; i + 1 < curve.stations.size(); ++i) {
    const double span = curve.stations[i + 1] - curve.stations[i];
    if (s <= curve.stations[i + 1] && span > kGeometryEpsilon) {
      const double fraction = Clamp((s - curve.stations[i]) / span, 0.0, 1.0);
      return curve.arc_lengths[i] +
             fraction * (curve.arc_lengths[i + 1] - curve.arc_lengths[i]);
    }
  }
  return curve.arc_lengths.back();
}

double Map::_LaneStationAtGeometryArc(const LaneState& state, double geometry_s) const {
  const ProjectedCurve& curve = state.projected;
  if (curve.arc_lengths.size() < 2 || curve.arc_lengths.size() != curve.stations.size()) {
    return state.nominal_start;
  }
  const double total = curve.arc_lengths.back();
  const double clamped = Clamp(geometry_s, 0.0, total);
  if (clamped <= kGeometryEpsilon) return curve.stations.front();
  if (clamped >= total - kGeometryEpsilon) return curve.stations.back();
  for (size_t i = 0; i + 1 < curve.arc_lengths.size(); ++i) {
    const double span = curve.arc_lengths[i + 1] - curve.arc_lengths[i];
    if (clamped <= curve.arc_lengths[i + 1] && span > kGeometryEpsilon) {
      const double fraction = Clamp((clamped - curve.arc_lengths[i]) / span, 0.0, 1.0);
      return curve.stations[i] + fraction * (curve.stations[i + 1] - curve.stations[i]);
    }
  }
  return curve.stations.back();
}

double Map::_LaneWgs84TravelHeading(const LaneState& state, double geometry_s) const {
  if (!state.lane) return 0.0;
  const ProjectedCurve& curve = state.projected;
  size_t left = 0;
  double fraction = 0.0;
  if (!FindSegmentOnPolyline(curve.crs_points, curve.arc_lengths, geometry_s, left, fraction) ||
      curve.source_points.size() != curve.crs_points.size()) {
    return 0.0;
  }
  double heading = 0.0;
  bool found = false;
  for (size_t i = left; i + 1 < curve.source_points.size(); ++i) {
    const double dx = curve.source_points[i + 1].x - curve.source_points[i].x;
    const double dy = curve.source_points[i + 1].y - curve.source_points[i].y;
    if (std::fabs(dx) + std::fabs(dy) <= 1e-15) continue;
    heading = Wgs84HeadingBetween(curve.source_points[i], curve.source_points[i + 1]);
    found = true;
    break;
  }
  if (!found) {
    for (size_t i = left + 1; i > 0; --i) {
      const double dx = curve.source_points[i].x - curve.source_points[i - 1].x;
      const double dy = curve.source_points[i].y - curve.source_points[i - 1].y;
      if (std::fabs(dx) + std::fabs(dy) <= 1e-15) continue;
      heading = Wgs84HeadingBetween(curve.source_points[i - 1], curve.source_points[i]);
      found = true;
      break;
    }
  }
  if (!found) return 0.0;
  if (state.lane->getId() > 0) heading = NormalizeAngle(heading + kPi);
  return NormalizeAngle(heading);
}

double Map::_ConnectorWgs84Heading(const ConnectorGeometry& geometry, double arc) const {
  if (geometry.source_points.size() != geometry.local_points.size()) return 0.0;
  size_t left = 0;
  double fraction = 0.0;
  if (!FindSegmentOnPolyline(geometry.local_points, geometry.arc_lengths, arc, left, fraction)) {
    return 0.0;
  }
  for (size_t i = left; i + 1 < geometry.source_points.size(); ++i) {
    const double dx = geometry.source_points[i + 1].x - geometry.source_points[i].x;
    const double dy = geometry.source_points[i + 1].y - geometry.source_points[i].y;
    if (std::fabs(dx) + std::fabs(dy) <= 1e-15) continue;
    return Wgs84HeadingBetween(geometry.source_points[i], geometry.source_points[i + 1]);
  }
  for (size_t i = left + 1; i > 0; --i) {
    const double dx = geometry.source_points[i].x - geometry.source_points[i - 1].x;
    const double dy = geometry.source_points[i].y - geometry.source_points[i - 1].y;
    if (std::fabs(dx) + std::fabs(dy) <= 1e-15) continue;
    return Wgs84HeadingBetween(geometry.source_points[i - 1], geometry.source_points[i]);
  }
  return 0.0;
}

std::map<std::string, MAP_DATA_TYPE> Map::_kHadmapTypeDict = {
    {".sqlite", MAP_DATA_TYPE::SQLITE},
    {".xodr", MAP_DATA_TYPE::OPENDRIVE},
};

txLanePtr Map::_GetNearestLane(const PositionWorld& world) {
  txLanePtr lane;
  const int status = getLane(_maphandler, txPoint(world.x, world.y, world.z), lane);
  if (status == TX_HADMAP_DATA_OK && lane) return lane;
  return nullptr;
}

bool Map::_BuildLaneStates(roadpkid road_id, lanepkid lane_id, std::vector<LaneState>& states) {
  states.clear();
  if (!_maphandler || road_id == ROAD_PKID_INVALID || lane_id == 0) return false;

  txSections sections;
  if (getSections(_maphandler, txSectionId(road_id, SECT_PKID_INVALID), sections) != TX_HADMAP_DATA_OK ||
      sections.empty()) {
    return false;
  }
  std::sort(sections.begin(), sections.end(),
            [](const txSectionPtr& left, const txSectionPtr& right) { return left->getId() < right->getId(); });

  std::vector<double> starts(sections.size(), 0.0);
  std::vector<double> ends(sections.size(), 0.0);
  auto metadata = _road_metadata.find(road_id);
  if (metadata != _road_metadata.end() && metadata->second.length > 0.0 &&
      metadata->second.section_starts.size() == sections.size()) {
    for (size_t i = 0; i < sections.size(); ++i) {
      starts[i] = metadata->second.section_starts[i];
      ends[i] = i + 1 < sections.size() ? metadata->second.section_starts[i + 1] : metadata->second.length;
    }
  } else {
    double cursor = 0.0;
    for (size_t i = 0; i < sections.size(); ++i) {
      starts[i] = cursor;
      const double length = std::max(0.0, sections[i]->getLength());
      cursor += length;
      ends[i] = cursor;
    }
  }

  txLanes lanes;
  if (getLanes(_maphandler, txLaneId(road_id, SECT_PKID_INVALID, lane_id), lanes) != TX_HADMAP_DATA_OK ||
      lanes.empty()) {
    return false;
  }
  std::unordered_map<sectionpkid, txLanePtr> lanes_by_section;
  for (const auto& lane : lanes) {
    if (lane->getId() == lane_id) lanes_by_section[lane->getSectionId()] = lane;
  }
  if (lanes_by_section.empty()) return false;

  for (size_t i = 0; i < sections.size(); ++i) {
    auto found = lanes_by_section.find(sections[i]->getId());
    if (found == lanes_by_section.end() || !found->second->getGeometry()) continue;

    LaneState state;
    state.lane = found->second;
    state.section_id = sections[i]->getId();
    state.nominal_start = starts[i];
    state.nominal_end = ends[i];
    if (state.nominal_end - state.nominal_start <= kGeometryEpsilon) continue;
    if (_HasGeoReference() || _use_nominal_station_distance) {
      std::string reason;
      if (!_BuildProjectedLaneState(state, reason)) {
        if (_HasGeoReference()) {
          throw std::runtime_error("Cannot project lane " + std::to_string(road_id) + "/" +
                                   std::to_string(lane_id) + " section " +
                                   std::to_string(state.section_id) + ": " + reason);
        }
        state.geometry_length = found->second->getLength();
        if (state.geometry_length <= kGeometryEpsilon) continue;
      } else {
        state.geometry_length = state.projected.total_length;
      }
    } else {
      state.geometry_length = found->second->getLength();
      if (state.geometry_length <= kGeometryEpsilon) continue;
    }
    states.push_back(std::move(state));
  }
  return !states.empty();
}

bool Map::_ResolveLaneAtS(roadpkid road_id, lanepkid lane_id, double s, LaneState& state) {
  if (!std::isfinite(s) || s < -kBoundaryEpsilon) return false;

  std::vector<LaneState> states;
  if (!_BuildLaneStates(road_id, lane_id, states)) return false;

  LaneState selected;
  bool found = false;
  // Section ownership is the half-open interval [start, next_start), including both lane signs.
  for (const auto& candidate : states) {
    if (s + kBoundaryEpsilon >= candidate.nominal_start) {
      selected = candidate;
      found = true;
    } else {
      break;
    }
  }
  if (!found || s < selected.nominal_start - 1e-6 || s > selected.nominal_end + 1e-6) return false;

  const double nominal_length = selected.nominal_end - selected.nominal_start;
  if (nominal_length <= kGeometryEpsilon) return false;
  if (!selected.projected.crs_points.empty()) {
    selected.geometry_s = Clamp(_LaneGeometryArcAtStation(selected, s), 0.0,
                                selected.geometry_length);
  } else {
    const double fraction = Clamp((s - selected.nominal_start) / nominal_length, 0.0, 1.0);
    selected.geometry_s = fraction * selected.geometry_length;
  }
  selected.lane_s = lane_id > 0 ? selected.geometry_length - selected.geometry_s : selected.geometry_s;
  state = std::move(selected);
  return true;
}

void Map::_UpdateLaneState(LaneState& state, double s) const {
  if (!state.lane) return;
  const double nominal_length = state.nominal_end - state.nominal_start;
  if (nominal_length <= kGeometryEpsilon) return;
  if (!state.projected.crs_points.empty()) {
    state.geometry_s =
        Clamp(_LaneGeometryArcAtStation(state, s), 0.0, state.geometry_length);
  } else {
    const double fraction = Clamp((s - state.nominal_start) / nominal_length, 0.0, 1.0);
    state.geometry_s = fraction * state.geometry_length;
  }
  state.lane_s = state.lane->getId() > 0 ? state.geometry_length - state.geometry_s : state.geometry_s;
}

PositionWorld Map::_ConvertLaneState2World(const PositionLane& lane, const LaneState& state) const {
  if (!state.lane || !state.lane->getGeometry()) return PositionWorld();
  if (_HasGeoReference() && state.projected.crs_points.size() >= 2) {
    size_t left = 0;
    double fraction = 0.0;
    if (!FindSegmentOnPolyline(state.projected.crs_points, state.projected.arc_lengths,
                               state.geometry_s, left, fraction)) {
      return PositionWorld();
    }
    const txPoint& first = state.projected.crs_points[left];
    const txPoint& second = state.projected.crs_points[left + 1];
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length = std::hypot(dx, dy);
    if (length <= kGeometryEpsilon) return PositionWorld();
    txPoint projected = InterpolatePoint(first, second, fraction);
    const double direction = state.lane->getId() < 0 ? 1.0 : -1.0;
    const double left_x = direction * (-dy / length);
    const double left_y = direction * (dx / length);
    projected.x += lane.offset * left_x;
    projected.y += lane.offset * left_y;
    const txPoint world = _UnprojectFromCrs(projected, "lane position");
    const double heading = _LaneWgs84TravelHeading(state, state.geometry_s);
    return PositionWorld(world.x, world.y, projected.z, heading + lane.orientation.h,
                         lane.orientation.p, lane.orientation.r);
  }
  if (_use_nominal_station_distance && state.projected.crs_points.size() >= 2) {
    size_t left = 0;
    double fraction = 0.0;
    if (!FindSegmentOnPolyline(state.projected.crs_points, state.projected.arc_lengths,
                               state.geometry_s, left, fraction)) {
      return PositionWorld();
    }
    const txPoint& first = state.projected.crs_points[left];
    const txPoint& second = state.projected.crs_points[left + 1];
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length = std::hypot(dx, dy);
    if (length <= kGeometryEpsilon) return PositionWorld();
    txPoint local = InterpolatePoint(first, second, fraction);
    const double direction = state.lane->getId() < 0 ? 1.0 : -1.0;
    local.x += lane.offset * direction * (-dy / length);
    local.y += lane.offset * direction * (dx / length);
    double lon = local.x;
    double lat = local.y;
    coord_trans_api::mercator2lonlat(lon, lat);
    const double heading = _LaneWgs84TravelHeading(state, state.geometry_s);
    return PositionWorld(lon, lat, local.z, heading + lane.orientation.h,
                         lane.orientation.p, lane.orientation.r);
  }
  double x = 0.0;
  double y = 0.0;
  double yaw = 0.0;
  if (!state.lane->sl2xy(state.lane_s, lane.offset, x, y, yaw)) return PositionWorld();
  const txPoint geometry_point = state.lane->getGeometry()->getPoint(state.geometry_s);
  return PositionWorld(x, y, geometry_point.z, yaw + lane.orientation.h, lane.orientation.p,
                       lane.orientation.r);
}

bool Map::_ResolveLaneAtWorldCandidate(const txLanePtr& lane, const PositionWorld& world,
                                       LaneState& state, double& offset, double& yaw,
                                       double& projection_distance) {
  projection_distance = -1.0;
  if (!lane || !lane->getGeometry()) return false;
  auto metadata = _road_metadata.find(lane->getRoadId());
  if (metadata != _road_metadata.end() && metadata->second.junction_id != JUNC_PKID_INVALID) {
    return false;
  }
  std::vector<LaneState> states;
  if (!_BuildLaneStates(lane->getRoadId(), lane->getId(), states)) return false;
  if (_HasGeoReference() || _use_nominal_station_distance) {
    txPoint crs(world.x, world.y, world.z);
    if (_HasGeoReference()) {
      crs = _ProjectToCrs(crs, "world position");
    } else {
      coord_trans_api::lonlat2mercator(crs.x, crs.y);
    }
    for (auto& candidate : states) {
      if (candidate.section_id != lane->getSectionId()) continue;
      if (candidate.projected.crs_points.size() < 2) continue;
      PolylineProjection projection;
      if (!ProjectPointToPolyline(candidate.projected.crs_points,
                                  candidate.projected.arc_lengths, crs.x, crs.y,
                                  projection)) {
        return false;
      }
      candidate.lane = lane;
      candidate.geometry_s = Clamp(projection.arc, 0.0, candidate.geometry_length);
      candidate.lane_s =
          lane->getId() > 0 ? candidate.geometry_length - candidate.geometry_s
                            : candidate.geometry_s;
      offset = lane->getId() > 0 ? -projection.offset : projection.offset;
      yaw = _LaneWgs84TravelHeading(candidate, candidate.geometry_s);
      projection_distance = projection.distance;
      state = std::move(candidate);
      return true;
    }
    if (_HasGeoReference()) return false;
  }

  double lane_s = 0.0;
  if (!lane->xy2sl(world.x, world.y, lane_s, offset, yaw)) return false;
  for (auto& candidate : states) {
    if (candidate.section_id != lane->getSectionId()) continue;
    const double geometry_s = lane->getId() > 0 ? candidate.geometry_length - lane_s : lane_s;
    candidate.lane = lane;
    candidate.lane_s = lane_s;
    candidate.geometry_s = Clamp(geometry_s, 0.0, candidate.geometry_length);
    state = std::move(candidate);
    return true;
  }
  return false;
}

bool Map::_ResolveLaneAtWorld(const PositionWorld& world, LaneState& state, double& offset,
                              double& yaw, double& projection_distance) {
  return _ResolveLaneAtWorldCandidate(_GetNearestLane(world), world, state, offset, yaw,
                                      projection_distance);
}

double Map::_LaneStateZAtGeometry(const LaneState& state) const {
  if (state.projected.crs_points.size() >= 2) {
    size_t left = 0;
    double fraction = 0.0;
    if (FindSegmentOnPolyline(state.projected.crs_points, state.projected.arc_lengths,
                              state.geometry_s, left, fraction)) {
      return InterpolatePoint(state.projected.crs_points[left],
                              state.projected.crs_points[left + 1], fraction).z;
    }
  }
  if (!state.lane || !state.lane->getGeometry()) return 0.0;
  return state.lane->getGeometry()->getPoint(state.geometry_s).z;
}

bool Map::_ResolveConnectingIdentity(const txLaneLinkPtr& link, double& road_length, int64_t& lane_id,
                                     std::string& reason) const {
  road_length = 0.0;
  lane_id = 0;
  reason.clear();
  if (!link || !link->getGeometry()) {
    reason = "lane link has no geometry";
    return false;
  }
  const roadpkid road_id = link->getOdrRoadId();
  if (road_id == ROAD_PKID_INVALID) {
    reason = "lane link has no original road id";
    return false;
  }
  auto metadata = _road_metadata.find(road_id);
  if (metadata == _road_metadata.end()) {
    reason = "lane link original road metadata is missing";
    return false;
  }
  const RoadMetadata& road = metadata->second;
  if (road.junction_id == JUNC_PKID_INVALID) {
    reason = "lane link original road is not a junction connector";
    return false;
  }
  if (road.length <= 0.0 || road.section_starts.empty() || road.lane_ids.empty()) {
    reason = "connector road metadata has no valid lane sections";
    return false;
  }

  auto is_lane = [&](int64_t id) {
    for (const auto& lane_ids : road.lane_ids) {
      if (std::find(lane_ids.begin(), lane_ids.end(), id) != lane_ids.end()) return true;
    }
    return false;
  };
  auto add_candidate = [&](std::vector<int64_t>& candidates, int64_t id) {
    if (is_lane(id) && std::find(candidates.begin(), candidates.end(), id) == candidates.end()) {
      candidates.push_back(id);
    }
  };

  std::vector<int64_t> candidates;
  for (const auto& connection : _connections) {
    if (connection.connecting_road != road_id) continue;
    if (connection.incoming_road == link->fromRoadId()) {
      for (const auto& lane_link : connection.lane_links) {
        if (lane_link.first == link->fromLaneId()) add_candidate(candidates, lane_link.second);
      }
    }
    if (connection.incoming_road == link->toRoadId()) {
      for (const auto& lane_link : connection.lane_links) {
        if (lane_link.first == link->toLaneId()) add_candidate(candidates, lane_link.second);
      }
    }
  }
  if (candidates.empty()) {
    reason = "connector road/lane mapping is missing from junction laneLinks";
    return false;
  }
  if (candidates.size() != 1) {
    reason = "connector road/lane mapping is ambiguous in junction laneLinks";
    return false;
  }
  road_length = road.length;
  lane_id = candidates.front();
  return true;
}

bool Map::_EvaluateConnectorLaneCenterOffset(const RoadMetadata& road, int64_t lane_id,
                                             double station, double& center_offset,
                                             std::string& reason) const {
  center_offset = 0.0;
  reason.clear();
  if (road.section_starts.empty() ||
      road.lane_metadata.size() != road.section_starts.size() ||
      road.lane_ids.size() != road.section_starts.size()) {
    reason = "connector road metadata has no valid lane sections";
    return false;
  }
  if (!std::isfinite(station) || station < -1e-6 || station > road.length + 1e-6) {
    reason = "connector station is outside the original road length";
    return false;
  }
  const double clamped = Clamp(station, 0.0, road.length);
  size_t section_index = 0;
  for (size_t i = 0; i < road.section_starts.size(); ++i) {
    if (clamped + 1e-9 >= road.section_starts[i]) {
      section_index = i;
    } else {
      break;
    }
  }
  const double section_start = road.section_starts[section_index];
  const double section_end = section_index + 1 < road.section_starts.size()
                                 ? road.section_starts[section_index + 1]
                                 : road.length;
  if (clamped < section_start - 1e-6 || clamped > section_end + 1e-6) {
    reason = "connector station is outside the selected lane section";
    return false;
  }
  if (!road.reliable_lane_offset) {
    reason = "connector laneOffset cannot be proven from original OpenDRIVE metadata";
    return false;
  }

  const auto& section_metadata = road.lane_metadata[section_index];
  const double local_s = clamped - section_start;
  auto evaluate_width = [&](int64_t id, double& width) {
    auto found = section_metadata.find(id);
    if (found == section_metadata.end() || found->second.widths.empty()) {
      reason = "connector lane width metadata is missing for lane " + std::to_string(id);
      return false;
    }
    const LaneWidthRecord* selected = nullptr;
    for (const auto& record : found->second.widths) {
      if (record.s_offset <= local_s + 1e-9 &&
          (!selected || record.s_offset > selected->s_offset)) {
        selected = &record;
      }
    }
    if (!selected) {
      reason = "connector lane width metadata has no applicable record for lane " +
               std::to_string(id);
      return false;
    }
    const double offset = local_s - selected->s_offset;
    width = selected->a + selected->b * offset +
            selected->c * offset * offset +
            selected->d * offset * offset * offset;
    if (!std::isfinite(width) || width <= kGeometryEpsilon) {
      reason = "connector lane width metadata is invalid for lane " + std::to_string(id);
      return false;
    }
    return true;
  };

  double cursor = road.lane_offset;
  if (lane_id < 0) {
    for (int64_t id = -1; id >= lane_id; --id) {
      double width = 0.0;
      if (!evaluate_width(id, width)) return false;
      cursor -= width / 2.0;
      if (id == lane_id) {
        center_offset = cursor;
        return true;
      }
      cursor -= width / 2.0;
    }
  } else if (lane_id > 0) {
    for (int64_t id = 1; id <= lane_id; ++id) {
      double width = 0.0;
      if (!evaluate_width(id, width)) return false;
      cursor += width / 2.0;
      if (id == lane_id) {
        center_offset = cursor;
        return true;
      }
      cursor += width / 2.0;
    }
  }
  reason = "connector lane id has no provable centerline offset";
  return false;
}

bool Map::_BuildPlanViewSamples(const RoadMetadata& road, PointVec& points,
                                std::vector<double>& stations,
                                std::vector<double>& headings, std::string& reason) const {
  points.clear();
  stations.clear();
  headings.clear();
  reason.clear();
  if (road.plan_view.empty()) {
    reason = "road planView metadata is missing";
    return false;
  }
  constexpr double kSampleStep = 0.05;
  auto append_sample = [&](double x, double y, double z, double station,
                           double heading) -> bool {
    if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(station) ||
        !std::isfinite(heading)) {
      reason = "planView geometry produced a non-finite sample";
      return false;
    }
    if (!points.empty() && std::hypot(x - points.back().x, y - points.back().y) <=
                               kGeometryEpsilon &&
        std::fabs(station - stations.back()) <= 1e-9) {
      return true;
    }
    if (!headings.empty()) {
      heading = headings.back() + NormalizeAngle(heading - headings.back());
    }
    points.push_back(txPoint(x, y, z));
    stations.push_back(station);
    headings.push_back(heading);
    return true;
  };
  for (const auto& geometry : road.plan_view) {
    if (!std::isfinite(geometry.length) || geometry.length <= kGeometryEpsilon ||
        !std::isfinite(geometry.x) || !std::isfinite(geometry.y) ||
        !std::isfinite(geometry.hdg)) {
      reason = "planView geometry is invalid";
      return false;
    }
    if (geometry.type == PlanViewType::Line || geometry.type == PlanViewType::Arc) {
      const double curvature = geometry.type == PlanViewType::Arc ? geometry.curvature : 0.0;
      if (!std::isfinite(curvature)) {
        reason = "planView curvature is invalid";
        return false;
      }
      const int steps =
          std::max(1, static_cast<int>(std::ceil(geometry.length / kSampleStep)));
      const double cos_hdg = std::cos(geometry.hdg);
      const double sin_hdg = std::sin(geometry.hdg);
      for (int i = 0; i <= steps; ++i) {
        const double distance = geometry.length * static_cast<double>(i) / steps;
        double x = geometry.x;
        double y = geometry.y;
        double heading = geometry.hdg;
        if (std::fabs(curvature) <= 1e-12) {
          x += cos_hdg * distance;
          y += sin_hdg * distance;
        } else {
          const double angle = heading + curvature * distance;
          x += (std::sin(angle) - sin_hdg) / curvature;
          y += (-std::cos(angle) + cos_hdg) / curvature;
          heading = angle;
        }
        if (!append_sample(x, y, 0.0, geometry.s + distance, heading)) return false;
      }
      continue;
    }
    if (geometry.type == PlanViewType::Spiral) {
      if (!std::isfinite(geometry.curv_start) || !std::isfinite(geometry.curv_end)) {
        reason = "planView spiral curvature is invalid";
        return false;
      }
      const int steps =
          std::max(64, std::min(8192, static_cast<int>(std::ceil(geometry.length / kSampleStep))));
      const double step_length = geometry.length / steps;
      double x = geometry.x;
      double y = geometry.y;
      double heading = geometry.hdg;
      if (!append_sample(x, y, 0.0, geometry.s, heading)) return false;
      for (int i = 0; i < steps; ++i) {
        const double fraction = (static_cast<double>(i) + 0.5) / steps;
        const double curvature =
            geometry.curv_start + (geometry.curv_end - geometry.curv_start) * fraction;
        const double mid_heading = heading + 0.5 * curvature * step_length;
        x += std::cos(mid_heading) * step_length;
        y += std::sin(mid_heading) * step_length;
        heading += curvature * step_length;
        if (!append_sample(x, y, 0.0,
                           geometry.s + geometry.length * static_cast<double>(i + 1) / steps,
                           heading)) {
          return false;
        }
      }
      continue;
    }
    if (geometry.type == PlanViewType::ParamPoly3) {
      const double p_max = geometry.normalized ? 1.0 : geometry.length;
      const int steps = std::max(
          64, std::min(8192, static_cast<int>(std::ceil(geometry.length / kSampleStep))));
      const double cos_hdg = std::cos(geometry.hdg);
      const double sin_hdg = std::sin(geometry.hdg);
      PointVec samples;
      std::vector<double> sample_headings;
      std::vector<double> sample_arcs;
      samples.reserve(static_cast<size_t>(steps) + 1);
      sample_headings.reserve(static_cast<size_t>(steps) + 1);
      sample_arcs.reserve(static_cast<size_t>(steps) + 1);
      for (int i = 0; i <= steps; ++i) {
        const double p = p_max * static_cast<double>(i) / steps;
        const double p2 = p * p;
        const double u = geometry.a_u + geometry.b_u * p + geometry.c_u * p2 +
                         geometry.d_u * p2 * p;
        const double v = geometry.a_v + geometry.b_v * p + geometry.c_v * p2 +
                         geometry.d_v * p2 * p;
        const double du = geometry.b_u + 2.0 * geometry.c_u * p +
                          3.0 * geometry.d_u * p2;
        const double dv = geometry.b_v + 2.0 * geometry.c_v * p +
                          3.0 * geometry.d_v * p2;
        const double x = geometry.x + u * cos_hdg - v * sin_hdg;
        const double y = geometry.y + u * sin_hdg + v * cos_hdg;
        if (!std::isfinite(x) || !std::isfinite(y)) {
          reason = "planView paramPoly3 geometry produced a non-finite point";
          return false;
        }
        samples.emplace_back(x, y, 0.0);
        const double dx = du * cos_hdg - dv * sin_hdg;
        const double dy = du * sin_hdg + dv * cos_hdg;
        sample_headings.push_back(
            std::hypot(dx, dy) <= kGeometryEpsilon ? geometry.hdg : std::atan2(dy, dx));
        if (i == 0) {
          sample_arcs.push_back(0.0);
        } else {
          sample_arcs.push_back(sample_arcs.back() +
                                std::hypot(x - samples[samples.size() - 2].x,
                                           y - samples[samples.size() - 2].y));
        }
      }
      if (sample_arcs.back() <= kGeometryEpsilon) {
        reason = "planView paramPoly3 geometry has zero arc length";
        return false;
      }
      const double arc_scale = geometry.length / sample_arcs.back();
      for (size_t i = 0; i < samples.size(); ++i) {
        if (!append_sample(samples[i].x, samples[i].y, 0.0,
                           geometry.s + sample_arcs[i] * arc_scale,
                           sample_headings[i])) {
          return false;
        }
      }
      continue;
    }
    reason = "planView geometry type is not supported by analytic lane mapping";
    return false;
  }
  if (points.size() < 2) {
    reason = "planView geometry has fewer than two points";
    return false;
  }
  return true;
}

bool Map::_BuildAnalyticLaneCurve(const RoadMetadata& road, int64_t lane_id,
                                  double start_s, double end_s,
                                  ProjectedCurve& curve, std::string& reason) const {
  curve = ProjectedCurve();
  reason.clear();
  if (!road.level_elevation) {
    reason = "elevation profiles require the sampled SDK geometry path";
    return false;
  }
  PointVec reference_points;
  std::vector<double> reference_stations;
  std::vector<double> reference_headings;
  if (!_BuildPlanViewSamples(road, reference_points, reference_stations,
                             reference_headings, reason)) {
    return false;
  }
  const double tolerance = 1e-4;
  if (start_s < reference_stations.front() - tolerance ||
      end_s > reference_stations.back() + tolerance || end_s - start_s <= kGeometryEpsilon) {
    reason = "lane section is outside the sampled planView station range";
    return false;
  }
  std::vector<double> target_stations;
  target_stations.push_back(Clamp(start_s, reference_stations.front(),
                                  reference_stations.back()));
  target_stations.push_back(Clamp(end_s, reference_stations.front(),
                                  reference_stations.back()));
  for (double station : reference_stations) {
    if (station > start_s + tolerance && station < end_s - tolerance) {
      target_stations.push_back(station);
    }
  }
  std::sort(target_stations.begin(), target_stations.end());
  target_stations.erase(
      std::unique(target_stations.begin(), target_stations.end(),
                  [](double left, double right) { return std::fabs(left - right) <= 1e-9; }),
      target_stations.end());

  auto sample_reference = [&](double station, txPoint& point, double& heading) {
    if (station <= reference_stations.front()) {
      point = reference_points.front();
      heading = reference_headings.front();
      return;
    }
    if (station >= reference_stations.back()) {
      point = reference_points.back();
      heading = reference_headings.back();
      return;
    }
    auto it = std::lower_bound(reference_stations.begin(), reference_stations.end(), station);
    size_t right = static_cast<size_t>(it - reference_stations.begin());
    if (right == 0) {
      point = reference_points.front();
      heading = reference_headings.front();
      return;
    }
    if (right >= reference_stations.size()) {
      point = reference_points.back();
      heading = reference_headings.back();
      return;
    }
    const size_t left = right - 1;
    const double span = reference_stations[right] - reference_stations[left];
    const double fraction =
        span > kGeometryEpsilon ? Clamp((station - reference_stations[left]) / span, 0.0, 1.0)
                                : 0.0;
    point = InterpolatePoint(reference_points[left], reference_points[right], fraction);
    heading = reference_headings[left] +
              fraction * (reference_headings[right] - reference_headings[left]);
  };

  curve.crs_points.reserve(target_stations.size());
  curve.source_points.reserve(target_stations.size());
  curve.stations.reserve(target_stations.size());
  for (double station : target_stations) {
    txPoint reference;
    double heading = 0.0;
    sample_reference(station, reference, heading);
    double center_offset = 0.0;
    if (!_EvaluateConnectorLaneCenterOffset(road, lane_id, station, center_offset, reason)) {
      return false;
    }
    txPoint local = reference;
    local.x += center_offset * (-std::sin(heading));
    local.y += center_offset * std::cos(heading);
    txPoint source;
    if (_HasGeoReference()) {
      source = _UnprojectFromCrs(local, "analytic lane center");
    } else if (_use_nominal_station_distance) {
      double lon = local.x;
      double lat = local.y;
      coord_trans_api::mercator2lonlat(lon, lat);
      source = txPoint(lon, lat, local.z);
    } else {
      reason = "analytic lane center has no supported coordinate frame";
      return false;
    }
    curve.crs_points.push_back(local);
    curve.source_points.push_back(source);
    curve.stations.push_back(station);
  }
  curve.total_length = BuildPolylineArcs(curve.crs_points, curve.arc_lengths);
  if (!std::isfinite(curve.total_length) || curve.total_length <= kGeometryEpsilon) {
    reason = "analytic lane center has zero length";
    return false;
  }
  return true;
}

bool Map::_InferConnectorLaneIdentity(const txLaneLinkPtr& link, const PointVec& local_points,
                                      double& road_length, int64_t& lane_id,
                                      std::string& reason) const {
  road_length = 0.0;
  lane_id = 0;
  reason.clear();
  if (!link || local_points.size() < 2) {
    reason = "lane link has no usable geometry";
    return false;
  }
  auto metadata = _road_metadata.find(link->getOdrRoadId());
  if (metadata == _road_metadata.end() ||
      metadata->second.junction_id == JUNC_PKID_INVALID) {
    reason = "connector road metadata is unavailable";
    return false;
  }
  const RoadMetadata& road = metadata->second;
  PointVec reference_points;
  std::vector<double> reference_stations;
  std::vector<double> reference_headings;
  if (!_BuildPlanViewSamples(road, reference_points, reference_stations,
                             reference_headings, reason)) {
    return false;
  }
  std::vector<double> reference_arcs;
  const double reference_total = BuildPolylineArcs(reference_points, reference_arcs);
  if (reference_total <= kGeometryEpsilon) {
    reason = "connector planView reference has zero length";
    return false;
  }
  auto station_at_arc = [&](double arc) {
    if (arc <= reference_arcs.front()) return reference_stations.front();
    if (arc >= reference_arcs.back()) return reference_stations.back();
    auto it = std::upper_bound(reference_arcs.begin(), reference_arcs.end(), arc);
    size_t right = static_cast<size_t>(it - reference_arcs.begin());
    if (right == 0) return reference_stations.front();
    if (right >= reference_arcs.size()) return reference_stations.back();
    const size_t left = right - 1;
    const double span = reference_arcs[right] - reference_arcs[left];
    if (span <= kGeometryEpsilon) return reference_stations[right];
    const double fraction = Clamp((arc - reference_arcs[left]) / span, 0.0, 1.0);
    return reference_stations[left] +
           fraction * (reference_stations[right] - reference_stations[left]);
  };

  std::vector<double> stations;
  std::vector<double> offsets;
  stations.reserve(local_points.size());
  offsets.reserve(local_points.size());
  for (const auto& point : local_points) {
    PolylineProjection projection;
    if (!ProjectPointToPolyline(reference_points, reference_arcs, point.x, point.y,
                                projection)) {
      reason = "connector link geometry cannot be projected to planView";
      return false;
    }
    stations.push_back(station_at_arc(projection.arc));
    offsets.push_back(projection.offset);
  }

  std::set<int64_t> lane_candidates;
  for (const auto& section_lanes : road.lane_ids) {
    lane_candidates.insert(section_lanes.begin(), section_lanes.end());
  }
  const double endpoint_tolerance = std::max(0.25, 0.01 * road.length);
  const double offset_tolerance = std::max(0.25, 0.01 * road.length);
  std::vector<int64_t> matches;
  for (int64_t candidate : lane_candidates) {
    const double direction = LaneDirectionSign(candidate);
    const double start_s = candidate < 0 ? 0.0 : road.length;
    const double end_s = candidate < 0 ? road.length : 0.0;
    bool valid = std::fabs(stations.front() - start_s) <= endpoint_tolerance &&
                 std::fabs(stations.back() - end_s) <= endpoint_tolerance;
    for (size_t i = 1; valid && i < stations.size(); ++i) {
      if ((stations[i] - stations[i - 1]) * direction < -1e-4) valid = false;
    }
    for (size_t i = 0; valid && i < stations.size(); ++i) {
      double expected_offset = 0.0;
      if (!_EvaluateConnectorLaneCenterOffset(road, candidate, stations[i],
                                              expected_offset, reason) ||
          std::fabs(offsets[i] - expected_offset) > offset_tolerance) {
        valid = false;
      }
    }
    if (valid) matches.push_back(candidate);
  }
  if (matches.size() == 1) {
    road_length = road.length;
    lane_id = matches.front();
    reason.clear();
    return true;
  }
  reason = matches.empty()
               ? "connector lane identity cannot be proven from original width/geometry metadata"
               : "connector lane identity is ambiguous in original width/geometry metadata";
  return false;
}

bool Map::_BuildConnectorGeometry(const txLaneLinkPtr& link, ConnectorGeometry& geometry) const {
  geometry = ConnectorGeometry();
  geometry.link = link;
  if (!link || !link->getGeometry()) {
    geometry.reason = "lane link has no geometry";
    return false;
  }
  geometry.road_id = link->getOdrRoadId();
  const txLineCurve* line_curve = dynamic_cast<const txLineCurve*>(link->getGeometry());
  if (!line_curve) {
    geometry.reason = "lane link geometry is not a sampled line curve";
    return false;
  }
  PointVec points;
  line_curve->getPoints(points);
  if (points.size() < 2) {
    geometry.reason = "lane link geometry has fewer than two points";
    return false;
  }

  std::string identity_reason;
  double road_length = 0.0;
  int64_t lane_id = 0;
  bool has_identity =
      _ResolveConnectingIdentity(link, road_length, lane_id, identity_reason);
  if (has_identity) {
    geometry.road_length = road_length;
    geometry.lane_id = lane_id;
  }
  bool has_offset = false;
  std::string offset_reason;

  geometry.local_points.resize(points.size());
  geometry.arc_lengths.assign(points.size(), 0.0);
  geometry.source_points = points;
  // Recover the metric frame used by the original OpenDRIVE geometry instead of using
  // the ECEF chord length as the lane travel distance.
  if (_HasGeoReference()) {
    for (size_t i = 0; i < points.size(); ++i) {
      geometry.local_points[i] =
          _ProjectToCrs(txPoint(points[i].x, points[i].y, points[i].z),
                        "lane link geometry");
    }
  } else if (_use_nominal_station_distance) {
    for (size_t i = 0; i < points.size(); ++i) {
      double x = points[i].x;
      double y = points[i].y;
      coord_trans_api::lonlat2mercator(x, y);
      geometry.local_points[i] = txPoint(x, y, points[i].z);
    }
  } else {
    geometry.ref_lon = points.front().x;
    geometry.ref_lat = points.front().y;
    for (size_t i = 0; i < points.size(); ++i) {
      double x = points[i].x;
      double y = points[i].y;
      double z = points[i].z;
      coord_trans_api::lonlat2enu(x, y, z, geometry.ref_lon, geometry.ref_lat, 0.0);
      geometry.local_points[i] = txPoint(x, y, z);
    }
  }

  if (!has_identity) {
    double inferred_length = 0.0;
    int64_t inferred_lane = 0;
    std::string inferred_reason;
    if (_InferConnectorLaneIdentity(link, geometry.local_points, inferred_length,
                                    inferred_lane, inferred_reason)) {
      road_length = inferred_length;
      lane_id = inferred_lane;
      geometry.road_length = road_length;
      geometry.lane_id = lane_id;
      has_identity = true;
    } else if (identity_reason.empty()) {
      identity_reason = inferred_reason;
    }
  }

  if (has_identity) {
    auto road_metadata = _road_metadata.find(geometry.road_id);
    if (road_metadata != _road_metadata.end()) {
      ProjectedCurve analytic;
      std::string analytic_reason;
      if (_BuildAnalyticLaneCurve(road_metadata->second, lane_id, 0.0, road_length,
                                  analytic, analytic_reason)) {
        if (lane_id < 0) {
          geometry.local_points = analytic.crs_points;
          geometry.source_points = analytic.source_points;
          geometry.station_values = analytic.stations;
        } else {
          geometry.local_points.assign(analytic.crs_points.rbegin(),
                                       analytic.crs_points.rend());
          geometry.source_points.assign(analytic.source_points.rbegin(),
                                        analytic.source_points.rend());
          geometry.station_values.assign(analytic.stations.rbegin(),
                                         analytic.stations.rend());
        }
        double center_offset = 0.0;
        if (_EvaluateConnectorLaneCenterOffset(road_metadata->second, lane_id,
                                                lane_id < 0 ? 0.0 : road_length,
                                                center_offset, offset_reason)) {
          geometry.center_offset = center_offset;
          has_offset = true;
        } else {
          offset_reason = "connector lane center offset metadata is unavailable";
        }
      } else if (road_metadata->second.lane_metadata.size() == 1) {
        const auto& section_metadata = road_metadata->second.lane_metadata.front();
        auto found = section_metadata.find(lane_id);
        if (found != section_metadata.end() && found->second.reliable_center_offset) {
          geometry.center_offset = found->second.center_offset;
          has_offset = true;
        } else {
          offset_reason = analytic_reason;
        }
      } else {
        offset_reason = analytic_reason;
      }
    } else {
      offset_reason = "connector road metadata is unavailable";
    }
  }

  geometry.arc_lengths.assign(geometry.local_points.size(), 0.0);
  const size_t segment_count = geometry.local_points.size() - 1;
  std::vector<double> segment_heading(segment_count, 0.0);
  std::vector<bool> segment_valid(segment_count, false);
  size_t previous_valid = segment_count;
  for (size_t i = 0; i < segment_count; ++i) {
    const txPoint& first = geometry.local_points[i];
    const txPoint& second = geometry.local_points[i + 1];
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length = std::hypot(dx, dy);
    if (length <= kGeometryEpsilon) {
      geometry.arc_lengths[i + 1] = geometry.arc_lengths[i];
      continue;
    }
    double heading = std::atan2(dy, dx);
    if (previous_valid != segment_count) {
      heading = segment_heading[previous_valid] +
                NormalizeAngle(heading - segment_heading[previous_valid]);
    }
    segment_heading[i] = heading;
    segment_valid[i] = true;
    previous_valid = i;
    geometry.arc_lengths[i + 1] = geometry.arc_lengths[i] + length;
  }
  geometry.total_length = geometry.arc_lengths.back();
  if (geometry.total_length <= kGeometryEpsilon) {
    geometry.reason = "lane link geometry has zero local length";
    return false;
  }

  geometry.headings.assign(geometry.local_points.size(), 0.0);
  size_t first_valid = segment_count;
  size_t last_valid = segment_count;
  for (size_t i = 0; i < segment_count; ++i) {
    if (segment_valid[i]) {
      if (first_valid == segment_count) first_valid = i;
      last_valid = i;
    }
  }
  if (first_valid == segment_count) {
    geometry.reason = "lane link geometry has no valid direction";
    return false;
  }
  for (size_t i = 0; i < geometry.local_points.size(); ++i) {
    if (i == 0) {
      geometry.headings[i] = segment_heading[first_valid];
      continue;
    }
    if (i + 1 == geometry.local_points.size()) {
      geometry.headings[i] = segment_heading[last_valid];
      continue;
    }
    const bool previous_valid_segment = segment_valid[i - 1];
    const bool next_valid_segment = segment_valid[i];
    if (previous_valid_segment && next_valid_segment) {
      geometry.headings[i] =
          segment_heading[i - 1] +
          0.5 * NormalizeAngle(segment_heading[i] - segment_heading[i - 1]);
    } else if (previous_valid_segment) {
      geometry.headings[i] = segment_heading[i - 1];
    } else if (next_valid_segment) {
      geometry.headings[i] = segment_heading[i];
    } else {
      geometry.headings[i] = geometry.headings[i - 1];
    }
  }
  // Extrapolate endpoint headings by half a turn of the adjacent segment when possible.
  if (segment_count >= 2 && first_valid + 1 < segment_count) {
    size_t second_valid = first_valid + 1;
    while (second_valid < segment_count && !segment_valid[second_valid]) ++second_valid;
    if (second_valid < segment_count) {
      geometry.headings.front() =
          segment_heading[first_valid] -
          0.5 * (segment_heading[second_valid] - segment_heading[first_valid]);
    }
  }
  if (segment_count >= 2 && last_valid > 0) {
    size_t previous = last_valid - 1;
    while (previous > 0 && !segment_valid[previous]) --previous;
    if (segment_valid[previous]) {
      geometry.headings.back() =
          segment_heading[last_valid] +
          0.5 * (segment_heading[last_valid] - segment_heading[previous]);
    }
  }

  geometry.sdk_length = line_curve->getLength();
  if (geometry.sdk_length <= kGeometryEpsilon) {
    geometry.reason = "lane link SDK geometry has zero length";
    return false;
  }
  geometry.sdk_arc_lengths.assign(geometry.source_points.size(), 0.0);
  const bool wgs84_geometry = line_curve->getCoordType() == COORD_WGS84;
  for (size_t i = 1; i < geometry.source_points.size(); ++i) {
    const double segment_length = map_util::distanceBetweenPoints(
        Point3d(geometry.source_points[i - 1].x, geometry.source_points[i - 1].y,
                geometry.source_points[i - 1].z),
        Point3d(geometry.source_points[i].x, geometry.source_points[i].y,
                geometry.source_points[i].z),
        wgs84_geometry);
    geometry.sdk_arc_lengths[i] = geometry.sdk_arc_lengths[i - 1] + segment_length;
  }
  if (geometry.sdk_arc_lengths.back() <= kGeometryEpsilon) {
    geometry.reason = "lane link SDK geometry has zero measured length";
    return false;
  }
  const double ratio = geometry.sdk_length / geometry.sdk_arc_lengths.back();
  for (double& value : geometry.sdk_arc_lengths) value *= ratio;
  if (!has_identity) {
    geometry.reason = identity_reason;
    return false;
  }
  if (!has_offset) {
    geometry.reason = offset_reason.empty()
                          ? "connector lane center station mapping cannot be proven"
                          : offset_reason;
    return false;
  }
  geometry.direction = LaneDirectionSign(geometry.lane_id);
  geometry.start_s = geometry.lane_id < 0 ? 0.0 : geometry.road_length;
  geometry.reliable = true;
  geometry.reason.clear();
  return true;
}

bool Map::_FindConnectorGeometry(roadpkid road_id, lanepkid lane_id, ConnectorGeometry& geometry) const {
  geometry = ConnectorGeometry();
  auto metadata = _road_metadata.find(road_id);
  if (metadata == _road_metadata.end() || metadata->second.junction_id == JUNC_PKID_INVALID) return false;
  txJunctionPtr junction;
  if (getJunction(_maphandler, metadata->second.junction_id, junction) != TX_HADMAP_DATA_OK || !junction) {
    return false;
  }
  std::vector<lanelinkpkid> link_ids;
  junction->getLaneLink(link_ids);
  std::vector<txLaneLinkPtr> matches;
  for (lanelinkpkid link_id : link_ids) {
    txLaneLinkPtr candidate;
    if (getLaneLink(_maphandler, link_id, candidate) != TX_HADMAP_DATA_OK || !candidate) continue;
    if (candidate->getOdrRoadId() != road_id) continue;
    double candidate_length = 0.0;
    int64_t candidate_lane = 0;
    std::string reason;
    if (_ResolveConnectingIdentity(candidate, candidate_length, candidate_lane, reason) &&
        candidate_lane == lane_id) {
      matches.push_back(candidate);
    }
  }
  if (matches.empty()) {
    // Preserve an explicit "unreliable" diagnosis when the connection/laneLink
    // mapping is missing but the link can still be identified by its road and
    // boundary lane ids.
    for (lanelinkpkid link_id : link_ids) {
      txLaneLinkPtr candidate;
      if (getLaneLink(_maphandler, link_id, candidate) != TX_HADMAP_DATA_OK || !candidate ||
          candidate->getOdrRoadId() != road_id) {
        continue;
      }
      if (candidate->fromLaneId() == lane_id || candidate->toLaneId() == lane_id) {
        matches.push_back(candidate);
      }
    }
  }
  if (matches.empty()) return false;
  if (matches.size() > 1) {
    geometry.link = matches.front();
    geometry.road_id = road_id;
    geometry.lane_id = lane_id;
    geometry.reliable = false;
    geometry.reason = "multiple lane links map to the same connector road/lane";
    return true;
  }
  if (!_BuildConnectorGeometry(matches.front(), geometry) && geometry.reason.empty()) {
    geometry.reason = "connector geometry could not be built";
  }
  return true;
}

double Map::_InterpolateConnectorHeading(const ConnectorGeometry& geometry, double arc) const {
  if (geometry.headings.empty()) return 0.0;
  if (geometry.arc_lengths.size() < 2 || arc <= 0.0) return geometry.headings.front();
  if (arc >= geometry.total_length) return geometry.headings.back();
  auto it = std::upper_bound(geometry.arc_lengths.begin(), geometry.arc_lengths.end(), arc);
  if (it == geometry.arc_lengths.begin()) return geometry.headings.front();
  if (it == geometry.arc_lengths.end()) return geometry.headings.back();
  const size_t right = static_cast<size_t>(it - geometry.arc_lengths.begin());
  const size_t left = right - 1;
  const double span = geometry.arc_lengths[right] - geometry.arc_lengths[left];
  if (span <= kGeometryEpsilon) return geometry.headings[right];
  const double fraction = Clamp((arc - geometry.arc_lengths[left]) / span, 0.0, 1.0);
  return geometry.headings[left] + fraction * (geometry.headings[right] - geometry.headings[left]);
}

double Map::_ConnectorSAtArc(const ConnectorGeometry& geometry, double arc) const {
  const double clamped_arc = Clamp(arc, 0.0, geometry.total_length);
  if (geometry.station_values.size() == geometry.local_points.size() &&
      geometry.station_values.size() >= 2 &&
      geometry.arc_lengths.size() == geometry.local_points.size()) {
    size_t left = 0;
    double fraction = 0.0;
    if (FindSegmentOnPolyline(geometry.local_points, geometry.arc_lengths, clamped_arc,
                              left, fraction)) {
      return geometry.station_values[left] +
             fraction * (geometry.station_values[left + 1] - geometry.station_values[left]);
    }
  }
  if (geometry.headings.empty()) return geometry.start_s;
  const double delta_psi =
      _InterpolateConnectorHeading(geometry, clamped_arc) - geometry.headings.front();
  return geometry.start_s + geometry.direction * clamped_arc + geometry.center_offset * delta_psi;
}

bool Map::_ConnectorArcFromS(const ConnectorGeometry& geometry, double s, double& arc) const {
  arc = 0.0;
  if (!geometry.reliable || geometry.total_length <= kGeometryEpsilon || geometry.headings.empty()) {
    return false;
  }
  const double start_s = _ConnectorSAtArc(geometry, 0.0);
  const double end_s = _ConnectorSAtArc(geometry, geometry.total_length);
  const double lower = std::min(start_s, end_s);
  const double upper = std::max(start_s, end_s);
  const double tolerance = std::max(kConnectorClosureTolerance, 0.002 * geometry.road_length);
  if (s < lower - tolerance || s > upper + tolerance) return false;
  if (std::fabs(s - start_s) <= 1e-9) {
    arc = 0.0;
    return true;
  }
  if (std::fabs(s - end_s) <= 1e-9) {
    arc = geometry.total_length;
    return true;
  }
  double low = 0.0;
  double high = geometry.total_length;
  for (int i = 0; i < 60; ++i) {
    const double middle = 0.5 * (low + high);
    const double mapped = _ConnectorSAtArc(geometry, middle);
    if ((mapped - s) * geometry.direction < 0.0) {
      low = middle;
    } else {
      high = middle;
    }
  }
  arc = 0.5 * (low + high);
  return std::fabs(_ConnectorSAtArc(geometry, arc) - s) <= tolerance;
}

PositionWorld Map::_ConnectorWorldAtArc(const ConnectorGeometry& geometry, double arc, double offset,
                                        const Orientation& orientation) const {
  if (!geometry.link || !geometry.link->getGeometry() ||
      geometry.local_points.size() < 2 ||
      geometry.arc_lengths.size() != geometry.local_points.size()) {
    return PositionWorld();
  }
  const double clamped_arc = Clamp(arc, 0.0, geometry.total_length);
  if (_HasGeoReference()) {
    if (geometry.source_points.size() != geometry.local_points.size()) return PositionWorld();
    size_t left = 0;
    double fraction = 0.0;
    if (!FindSegmentOnPolyline(geometry.local_points, geometry.arc_lengths, clamped_arc,
                               left, fraction)) {
      return PositionWorld();
    }
    const txPoint& first = geometry.local_points[left];
    const txPoint& second = geometry.local_points[left + 1];
    txPoint projected = InterpolatePoint(first, second, fraction);
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length = std::hypot(dx, dy);
    if (length <= kGeometryEpsilon) return PositionWorld();
    projected.x += offset * (-dy / length);
    projected.y += offset * (dx / length);
    const txPoint world = _UnprojectFromCrs(projected, "connector position");
    const double wgs84_heading = _ConnectorWgs84Heading(geometry, clamped_arc);
    return PositionWorld(world.x, world.y, projected.z, wgs84_heading + orientation.h,
                         orientation.p, orientation.r);
  }
  if (!geometry.station_values.empty() && _use_nominal_station_distance) {
    if (geometry.source_points.size() != geometry.local_points.size()) return PositionWorld();
    size_t left = 0;
    double fraction = 0.0;
    if (!FindSegmentOnPolyline(geometry.local_points, geometry.arc_lengths, clamped_arc,
                               left, fraction)) {
      return PositionWorld();
    }
    const txPoint& first = geometry.local_points[left];
    const txPoint& second = geometry.local_points[left + 1];
    txPoint projected = InterpolatePoint(first, second, fraction);
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length = std::hypot(dx, dy);
    if (length <= kGeometryEpsilon) return PositionWorld();
    projected.x += offset * (-dy / length);
    projected.y += offset * (dx / length);
    double lon = projected.x;
    double lat = projected.y;
    coord_trans_api::mercator2lonlat(lon, lat);
    const double wgs84_heading = _ConnectorWgs84Heading(geometry, clamped_arc);
    return PositionWorld(lon, lat, projected.z, wgs84_heading + orientation.h,
                         orientation.p, orientation.r);
  }
  if (geometry.sdk_length <= kGeometryEpsilon ||
      geometry.sdk_arc_lengths.size() != geometry.local_points.size()) {
    return PositionWorld();
  }
  size_t left = 0;
  size_t right = 1;
  double fraction = 0.0;
  if (clamped_arc >= geometry.total_length) {
    right = geometry.arc_lengths.size() - 1;
    left = right - 1;
    fraction = 1.0;
  } else {
    auto it = std::upper_bound(geometry.arc_lengths.begin(), geometry.arc_lengths.end(), clamped_arc);
    right = static_cast<size_t>(it - geometry.arc_lengths.begin());
    if (right == 0) right = 1;
    if (right >= geometry.arc_lengths.size()) right = geometry.arc_lengths.size() - 1;
    left = right - 1;
    const double span = geometry.arc_lengths[right] - geometry.arc_lengths[left];
    fraction = span > kGeometryEpsilon ? Clamp((clamped_arc - geometry.arc_lengths[left]) / span, 0.0, 1.0)
                                       : 0.0;
  }
  const double sdk_s =
      geometry.sdk_arc_lengths[left] +
      fraction * (geometry.sdk_arc_lengths[right] - geometry.sdk_arc_lengths[left]);
  double x = 0.0;
  double y = 0.0;
  double yaw_degrees = 0.0;
  if (!geometry.link->getGeometry()->sl2xy(sdk_s, offset, x, y, yaw_degrees)) return PositionWorld();
  const txPoint point = geometry.link->getGeometry()->getPoint(sdk_s);
  const double heading = _InterpolateConnectorHeading(geometry, clamped_arc);
  return PositionWorld(x, y, point.z, heading + orientation.h, orientation.p, orientation.r);
}

bool Map::_WorldToConnectorLocal(const ConnectorGeometry& geometry, const PositionWorld& world,
                                 txPoint& local) const {
  if (geometry.local_points.size() < 2) return false;
  if (_HasGeoReference()) {
    local = _ProjectToCrs(txPoint(world.x, world.y, world.z), "world position");
    return true;
  }
  if (_use_nominal_station_distance) {
    double x = world.x;
    double y = world.y;
    coord_trans_api::lonlat2mercator(x, y);
    local = txPoint(x, y, world.z);
    return true;
  }
  double x = world.x;
  double y = world.y;
  double z = world.z;
  coord_trans_api::lonlat2enu(x, y, z, geometry.ref_lon, geometry.ref_lat, 0.0);
  local = txPoint(x, y, z);
  return true;
}

bool Map::_ProjectToConnector(const ConnectorGeometry& geometry, double x, double y, double& arc,
                              double& offset, double& heading, double& distance) const {
  if (geometry.local_points.size() < 2 ||
      geometry.arc_lengths.size() != geometry.local_points.size()) {
    return false;
  }
  double best_distance_squared = std::numeric_limits<double>::max();
  double best_arc = 0.0;
  double best_offset = 0.0;
  double best_x = 0.0;
  double best_y = 0.0;
  double best_dx = 0.0;
  double best_dy = 0.0;
  bool found = false;
  for (size_t i = 0; i + 1 < geometry.local_points.size(); ++i) {
    const txPoint& first = geometry.local_points[i];
    const txPoint& second = geometry.local_points[i + 1];
    const double dx = second.x - first.x;
    const double dy = second.y - first.y;
    const double length_squared = dx * dx + dy * dy;
    if (length_squared <= kGeometryEpsilon) continue;
    const double t =
        Clamp(((x - first.x) * dx + (y - first.y) * dy) / length_squared, 0.0, 1.0);
    const double closest_x = first.x + t * dx;
    const double closest_y = first.y + t * dy;
    const double d2 =
        (x - closest_x) * (x - closest_x) + (y - closest_y) * (y - closest_y);
    if (d2 < best_distance_squared) {
      best_distance_squared = d2;
      best_arc = geometry.arc_lengths[i] +
                 t * (geometry.arc_lengths[i + 1] - geometry.arc_lengths[i]);
      best_x = closest_x;
      best_y = closest_y;
      best_dx = dx;
      best_dy = dy;
      found = true;
    }
  }
  if (!found) return false;
  const double length = std::hypot(best_dx, best_dy);
  if (length <= kGeometryEpsilon) return false;
  const double left_x = -best_dy / length;
  const double left_y = best_dx / length;
  offset = (x - best_x) * left_x + (y - best_y) * left_y;
  arc = best_arc;
  heading = _InterpolateConnectorHeading(geometry, arc);
  distance = std::sqrt(best_distance_squared);
  return true;
}

PositionWorld Map::_ConvertConnectingLane2World(const PositionLane& lane) {
  ConnectorGeometry geometry;
  if (!_FindConnectorGeometry(lane.road_id, lane.lane_id, geometry)) return PositionWorld();
  if (!geometry.reliable) {
    throw std::runtime_error("Cannot convert connector lane position: " + geometry.reason);
  }
  if (lane.s < -1e-6 || lane.s > geometry.road_length + 1e-6) return PositionWorld();
  double arc = 0.0;
  if (!_ConnectorArcFromS(geometry, lane.s, arc)) {
    throw std::runtime_error(
        "Cannot convert connector lane position: s is outside the reliable original lane mapping");
  }
  PositionWorld world = _ConnectorWorldAtArc(geometry, arc, lane.offset, lane.orientation);
  if (!world.isPresent()) return PositionWorld();
  return world;
}

PositionWorld Map::_ConvertLane2World(const PositionLane& lane) {
  auto metadata = _road_metadata.find(lane.road_id);
  if (metadata != _road_metadata.end() && metadata->second.junction_id != JUNC_PKID_INVALID) {
    ConnectorGeometry geometry;
    if (_FindConnectorGeometry(lane.road_id, lane.lane_id, geometry)) {
      if (!geometry.reliable) {
        throw std::runtime_error("Cannot convert connector lane position: " + geometry.reason);
      }
      if (lane.s < -1e-6 || lane.s > geometry.road_length + 1e-6) return PositionWorld();
      double arc = 0.0;
      if (!_ConnectorArcFromS(geometry, lane.s, arc)) {
        throw std::runtime_error(
            "Cannot convert connector lane position: s is outside the reliable original lane mapping");
      }
      PositionWorld world = _ConnectorWorldAtArc(geometry, arc, lane.offset, lane.orientation);
      if (!world.isPresent()) return PositionWorld();
      return world;
    }
  }

  LaneState state;
  if (!_ResolveLaneAtS(lane.road_id, lane.lane_id, lane.s, state)) {
    return _ConvertConnectingLane2World(lane);
  }
  return _ConvertLaneState2World(lane, state);
}

PositionLane Map::_ConvertWorld2Lane(const PositionWorld& world) {
  struct Candidate {
    bool connector = false;
    double distance = 0.0;
    double ambiguity_distance = 0.0;
    LaneState state;
    double offset = 0.0;
    double yaw = 0.0;
    ConnectorGeometry geometry;
    double arc = 0.0;
    double heading = 0.0;
  };

  std::vector<Candidate> candidates;
  auto add_normal_candidate = [&](const txLanePtr& lane) {
    LaneState normal_state;
    double normal_offset = 0.0;
    double normal_yaw = 0.0;
    double projection_distance = -1.0;
    if (!_ResolveLaneAtWorldCandidate(lane, world, normal_state, normal_offset, normal_yaw,
                                      projection_distance)) {
      return;
    }
    const double geometry_length = std::max(normal_state.geometry_length, kGeometryEpsilon);
    double longitudinal_excess = 0.0;
    if (normal_state.lane_s < 0.0) {
      longitudinal_excess = -normal_state.lane_s;
    } else if (normal_state.lane_s > geometry_length) {
      longitudinal_excess = normal_state.lane_s - geometry_length;
    }
    Candidate candidate;
    candidate.connector = false;
    candidate.distance = std::hypot(normal_offset, longitudinal_excess);
    if (projection_distance >= 0.0) {
      candidate.distance = std::max(candidate.distance, projection_distance);
    }
    const double candidate_z = _LaneStateZAtGeometry(normal_state);
    candidate.ambiguity_distance = std::hypot(candidate.distance, world.z - candidate_z);
    candidate.state = normal_state;
    candidate.offset = normal_offset;
    candidate.yaw = normal_yaw;
    candidates.push_back(std::move(candidate));
  };

  if (_maphandler) {
    txLanes nearby_lanes;
    const PointVec lane_search_envelope =
        Wgs84Envelope(txPoint(world.x, world.y, world.z), kWorldLaneNearbyRadiusMeters);
    if (getLanes(_maphandler, lane_search_envelope, nearby_lanes) == TX_HADMAP_DATA_OK) {
      std::set<std::tuple<uint64_t, sectionpkid, int64_t>> seen;
      for (const auto& lane : nearby_lanes) {
        if (!lane) continue;
        const auto key =
            std::make_tuple(static_cast<uint64_t>(lane->getRoadId()),
                            lane->getSectionId(), static_cast<int64_t>(lane->getId()));
        if (!seen.insert(key).second) continue;
        add_normal_candidate(lane);
      }
    }
  }
  if (candidates.empty()) {
    add_normal_candidate(_GetNearestLane(world));
  }

  // The same ordinary lane can appear once per section in the spatial query.
  // Collapse those duplicates; at a section boundary prefer the later section
  // to match the half-open station convention.
  std::vector<Candidate> normal_candidates;
  for (auto& candidate : candidates) {
    bool merged = false;
    for (auto& existing : normal_candidates) {
      if (existing.state.lane->getRoadId() != candidate.state.lane->getRoadId() ||
          existing.state.lane->getId() != candidate.state.lane->getId()) {
        continue;
      }
      merged = true;
      if (candidate.distance + 1e-4 < existing.distance ||
          (std::fabs(candidate.distance - existing.distance) <= 1e-4 &&
           candidate.state.nominal_start > existing.state.nominal_start)) {
        existing = std::move(candidate);
      }
      break;
    }
    if (!merged) normal_candidates.push_back(std::move(candidate));
  }
  candidates = std::move(normal_candidates);

  if (_maphandler && _max_connector_length > 0.0) {
    const double search_radius_meters =
        _max_connector_length + kWorldLaneNearbyRadiusMeters;
    const PointVec envelope =
        Wgs84Envelope(txPoint(world.x, world.y, world.z), search_radius_meters);
    txLaneLinks links;
    if (getLaneLinks(_maphandler, envelope, links) == TX_HADMAP_DATA_OK) {
      std::set<lanelinkpkid> seen_links;
      for (const auto& link : links) {
        if (!link || !link->getGeometry() || !seen_links.insert(link->getId()).second) continue;
        auto road_metadata = _road_metadata.find(link->getOdrRoadId());
        if (road_metadata == _road_metadata.end() ||
            road_metadata->second.junction_id == JUNC_PKID_INVALID) {
          continue;
        }
        ConnectorGeometry geometry;
        _BuildConnectorGeometry(link, geometry);
        if (geometry.local_points.size() < 2) continue;
        txPoint local;
        if (!_WorldToConnectorLocal(geometry, world, local)) continue;
        double arc = 0.0;
        double offset = 0.0;
        double heading = 0.0;
        double distance = 0.0;
        if (!_ProjectToConnector(geometry, local.x, local.y, arc, offset, heading, distance)) {
          continue;
        }
        const double reference_heading =
            _HasGeoReference() ? _ConnectorWgs84Heading(geometry, arc) : heading;
        double candidate_z = 0.0;
        size_t z_left = 0;
        double z_fraction = 0.0;
        if (FindSegmentOnPolyline(geometry.local_points, geometry.arc_lengths, arc,
                                  z_left, z_fraction)) {
          candidate_z = InterpolatePoint(geometry.local_points[z_left],
                                         geometry.local_points[z_left + 1],
                                         z_fraction).z;
        }
        Candidate candidate;
        candidate.connector = true;
        candidate.distance = distance;
        candidate.ambiguity_distance = std::hypot(distance, world.z - candidate_z);
        candidate.geometry = std::move(geometry);
        candidate.arc = arc;
        candidate.offset = offset;
        candidate.heading = reference_heading;
        candidates.push_back(std::move(candidate));
      }
    }
  }

  if (candidates.empty()) {
    throw std::runtime_error(
        "Cannot convert world position to lane: no reliable lane candidate is available");
  }
  std::sort(candidates.begin(), candidates.end(),
            [](const Candidate& left, const Candidate& right) {
              if (left.ambiguity_distance != right.ambiguity_distance) {
                return left.ambiguity_distance < right.ambiguity_distance;
              }
              if (left.distance != right.distance) return left.distance < right.distance;
              return !left.connector && right.connector;
            });
  const Candidate& best = candidates.front();
  if (best.distance > kWorldLaneCorridor) {
    throw std::runtime_error(
        "Cannot convert world position to lane: no lane lies within the projection corridor");
  }
  for (size_t i = 1; i < candidates.size(); ++i) {
    if (candidates[i].ambiguity_distance - best.ambiguity_distance <
        kWorldLaneAmbiguityGap) {
      throw std::runtime_error(
          "Cannot convert world position to lane: multiple lane candidates are ambiguous");
    }
    break;
  }
  if (best.connector) {
    if (!best.geometry.reliable) {
      throw std::runtime_error(
          "Cannot convert world position to lane: connector road " +
          std::to_string(best.geometry.road_id) + " is unreliable: " + best.geometry.reason);
    }
    const double s = _ConnectorSAtArc(best.geometry, best.arc);
    return PositionLane(best.geometry.road_id, best.geometry.lane_id, best.offset, s,
                        Orientation(NormalizeAngle(world.h - best.heading), world.p, world.r));
  }

  const LaneState& state = best.state;
  double s = state.nominal_start;
  if (!state.projected.crs_points.empty()) {
    s = _LaneStationAtGeometryArc(state, state.geometry_s);
  } else {
    const double fraction = Clamp(state.geometry_s / state.geometry_length, 0.0, 1.0);
    s = state.nominal_start + fraction * (state.nominal_end - state.nominal_start);
  }
  return PositionLane(state.lane->getRoadId(), state.lane->getId(), best.offset, s,
                      Orientation(NormalizeAngle(world.h - best.yaw), world.p, world.r));
}

Position Map::ConvertPosition(const Position& position) {
  if (!position.world && !position.lane) {
    throw std::runtime_error("Neither world nor lane is in the position, must have one");
  }

  Position converted = position;
  if (!converted.lane.isPresent() && converted.world.isPresent()) {
    converted.lane = _ConvertWorld2Lane(converted.world);
    if (!converted.lane.isPresent()) {
      throw std::runtime_error(
          "Cannot convert world position to lane: no reliable lane position is available");
    }
  } else if (!converted.world.isPresent() && converted.lane.isPresent()) {
    converted.world = _ConvertLane2World(converted.lane);
    if (!converted.world.isPresent()) {
      throw std::runtime_error(
          "Cannot convert lane position to world: no reliable lane position is available");
    }
  }
  return converted;
}

Position Map::_AdvanceLane(const PositionLane& start, double distance, const std::string& direction) {
  if (!std::isfinite(distance)) {
    throw std::runtime_error("Cannot advance: distance must be finite");
  }
  if (std::fabs(distance) <= kBoundaryEpsilon) {
    PositionWorld world = _ConvertLane2World(start);
    if (!world.isPresent()) {
      throw std::runtime_error("Cannot advance: starting lane position is not on the map");
    }
    return Position(world, start);
  }

  const bool forward = distance > 0.0;
  double remaining = std::fabs(distance);
  const std::string wanted_direction = CanonicalDirection(direction);
  PositionLane current = start;

  enum class Mode { Unknown, Normal, Connector };
  Mode mode = Mode::Unknown;
  LaneState current_state;
  ConnectorGeometry connector_geometry;

  auto move_to_normal_from_link = [&](const txLaneId& destination,
                                      bool entry_at_travel_start) -> bool {
    std::vector<LaneState> states;
    if (destination.roadId != ROAD_PKID_INVALID && destination.laneId != 0 &&
        _BuildLaneStates(destination.roadId, destination.laneId, states)) {
      auto found = std::find_if(states.begin(), states.end(),
                                [&](const LaneState& candidate) {
                                  return destination.sectionId == SECT_PKID_INVALID ||
                                         candidate.section_id == destination.sectionId;
                                });
      if (found != states.end()) {
        current.road_id = destination.roadId;
        current.lane_id = destination.laneId;
        current.s = entry_at_travel_start
                        ? LaneTravelStartS(current.lane_id, found->nominal_start, found->nominal_end)
                        : LaneTravelEndS(current.lane_id, found->nominal_start, found->nominal_end);
        current_state = *found;
        _UpdateLaneState(current_state, current.s);
        mode = Mode::Normal;
        return true;
      }
    }
    auto metadata = _road_metadata.find(destination.roadId);
    if (metadata != _road_metadata.end() &&
        metadata->second.junction_id != JUNC_PKID_INVALID && metadata->second.length > 0.0) {
      current.road_id = destination.roadId;
      current.lane_id = destination.laneId;
      current.s = entry_at_travel_start
                      ? LaneTravelStartS(current.lane_id, 0.0, metadata->second.length)
                      : LaneTravelEndS(current.lane_id, 0.0, metadata->second.length);
      mode = Mode::Unknown;
      return true;
    }
    return false;
  };

  for (int iteration = 0; iteration < 20000 && remaining > kBoundaryEpsilon; ++iteration) {
    if (mode == Mode::Unknown) {
      auto metadata = _road_metadata.find(current.road_id);
      const bool connector_road =
          metadata != _road_metadata.end() &&
          metadata->second.junction_id != JUNC_PKID_INVALID;
      if (connector_road ||
          !_ResolveLaneAtS(current.road_id, current.lane_id, current.s, current_state)) {
        if (!_FindConnectorGeometry(current.road_id, current.lane_id, connector_geometry)) {
          throw std::runtime_error("Cannot advance: current lane position is not on the map");
        }
        if (!connector_geometry.reliable) {
          throw std::runtime_error("Cannot advance requested distance: " + connector_geometry.reason);
        }
        mode = Mode::Connector;
      } else {
        mode = Mode::Normal;
      }
    }

    if (mode == Mode::Connector) {
      if (!connector_geometry.reliable) {
        throw std::runtime_error("Cannot advance requested distance: " + connector_geometry.reason);
      }
      double link_arc = 0.0;
      if (!_ConnectorArcFromS(connector_geometry, current.s, link_arc)) {
        throw std::runtime_error(
            "Cannot advance: connector lane position is outside the reliable original lane mapping");
      }
      const double available =
          std::max(0.0, forward ? connector_geometry.total_length - link_arc : link_arc);
      if (remaining <= available + kBoundaryEpsilon) {
        const double target_arc =
            Clamp(forward ? link_arc + remaining : link_arc - remaining, 0.0,
                  connector_geometry.total_length);
        const double s_ref = _ConnectorSAtArc(connector_geometry, target_arc);
        PositionWorld world = _ConnectorWorldAtArc(connector_geometry, target_arc,
                                                   current.offset, current.orientation);
        if (!world.isPresent()) {
          throw std::runtime_error("Cannot advance: connector destination is invalid");
        }
        current.road_id = connector_geometry.road_id;
        current.lane_id = connector_geometry.lane_id;
        current.s = s_ref;
        return Position(world, current);
      }
      remaining -= available;
      const txLaneId destination =
          forward ? connector_geometry.link->toTxLaneId()
                  : connector_geometry.link->fromTxLaneId();
      if (!move_to_normal_from_link(destination, forward)) {
        throw std::runtime_error(
            "Cannot advance requested distance: connector has no reachable destination lane");
      }
      continue;
    }

    const bool station_mapped = !current_state.projected.crs_points.empty();
    const bool nominal = _use_nominal_station_distance && !station_mapped;
    const double travel_start_s =
        LaneTravelStartS(current.lane_id, current_state.nominal_start, current_state.nominal_end);
    const double travel_end_s =
        LaneTravelEndS(current.lane_id, current_state.nominal_start, current_state.nominal_end);
    double available = 0.0;
    if (nominal) {
      available = forward ? std::fabs(travel_end_s - current.s)
                          : std::fabs(current.s - travel_start_s);
    } else {
      available = forward ? current_state.geometry_length - current_state.lane_s
                          : current_state.lane_s;
    }
    available = std::max(0.0, available);

    if (remaining <= available + kBoundaryEpsilon) {
      double destination_s = current.s;
      const bool projected = station_mapped;
      if (nominal) {
        const double step = forward ? remaining : -remaining;
        destination_s = current.s + LaneDirectionSign(current.lane_id) * step;
      } else {
        const double destination_lane_s =
            Clamp(current_state.lane_s + (forward ? remaining : -remaining), 0.0,
                  current_state.geometry_length);
        const double geometry_s = current.lane_id > 0
                                      ? current_state.geometry_length - destination_lane_s
                                      : destination_lane_s;
        if (projected) {
          destination_s = _LaneStationAtGeometryArc(current_state, geometry_s);
        } else {
          const double fraction =
              Clamp(geometry_s / std::max(current_state.geometry_length, kGeometryEpsilon), 0.0, 1.0);
          destination_s = current_state.nominal_start +
                          fraction * (current_state.nominal_end - current_state.nominal_start);
        }
      }
      destination_s =
          Clamp(destination_s, current_state.nominal_start, current_state.nominal_end);
      LaneState final_state;
      if (!_ResolveLaneAtS(current.road_id, current.lane_id, destination_s, final_state)) {
        throw std::runtime_error("Cannot advance: destination is not a valid lane position");
      }
      current.s = destination_s;
      _UpdateLaneState(final_state, current.s);
      PositionWorld world = _ConvertLaneState2World(current, final_state);
      if (!world.isPresent()) {
        throw std::runtime_error("Cannot advance: destination is not a valid lane position");
      }
      return Position(world, current);
    }

    remaining -= available;

    std::vector<LaneState> road_states;
    if (_BuildLaneStates(current.road_id, current.lane_id, road_states) && !road_states.empty()) {
      int current_index = -1;
      for (size_t i = 0; i < road_states.size(); ++i) {
        if (road_states[i].section_id == current_state.section_id) {
          current_index = static_cast<int>(i);
          break;
        }
      }
      const int adjacent_index =
          current_index < 0
              ? -1
              : (forward ? (current.lane_id < 0 ? current_index + 1 : current_index - 1)
                         : (current.lane_id < 0 ? current_index - 1 : current_index + 1));
      if (adjacent_index >= 0 && adjacent_index < static_cast<int>(road_states.size())) {
        LaneState next_state = road_states[adjacent_index];
        current.lane_id = next_state.lane->getId();
        current.s = forward ? LaneTravelStartS(current.lane_id, next_state.nominal_start,
                                               next_state.nominal_end)
                            : LaneTravelEndS(current.lane_id, next_state.nominal_start,
                                             next_state.nominal_end);
        current_state = next_state;
        _UpdateLaneState(current_state, current.s);
        mode = Mode::Normal;
        continue;
      }
    }

    txLaneLinks links;
    const txLaneId query_lane(current.road_id, current_state.section_id, current.lane_id);
    const int link_status = forward ? getNextLaneLinks(_maphandler, query_lane, links)
                                    : getPrevLaneLinks(_maphandler, query_lane, links);
    if (link_status != TX_HADMAP_DATA_OK || links.empty()) {
      throw std::runtime_error(
          forward ? "Cannot advance requested distance: no reachable lane or junction link"
                  : "Cannot advance requested distance: no reachable predecessor lane or junction link");
    }
    std::sort(links.begin(), links.end(),
              [](const txLaneLinkPtr& left, const txLaneLinkPtr& right) {
                return left->getId() < right->getId();
              });
    std::vector<txLaneLinkPtr> matching_links;
    for (const auto& link : links) {
      if (!link || !link->getGeometry()) continue;
      if (LinkDirection(link) == wanted_direction) matching_links.push_back(link);
    }
    if (matching_links.empty()) {
      throw std::runtime_error(
          forward ? "Cannot advance requested distance: no outgoing lane link matches direction"
                  : "Cannot advance requested distance: no predecessor lane link matches direction");
    }
    if (!forward && matching_links.size() > 1) {
      throw std::runtime_error(
          "Cannot advance requested distance: multiple predecessor lane links match direction");
    }
    const txLaneLinkPtr& selected = matching_links.front();
    const bool built = _BuildConnectorGeometry(selected, connector_geometry);
    if (!built || !connector_geometry.reliable) {
      throw std::runtime_error("Cannot advance requested distance: " + connector_geometry.reason);
    }
    if (connector_geometry.local_points.size() < 2) {
      throw std::runtime_error(
          "Cannot advance requested distance: selected lane link has no usable geometry");
    }
    if (remaining <= connector_geometry.total_length + kBoundaryEpsilon) {
      const double target_arc =
          forward ? remaining : connector_geometry.total_length - remaining;
      const double s_ref = _ConnectorSAtArc(connector_geometry, target_arc);
      PositionWorld world = _ConnectorWorldAtArc(connector_geometry, target_arc, current.offset,
                                                 current.orientation);
      if (!world.isPresent()) {
        throw std::runtime_error("Cannot advance: connector destination is invalid");
      }
      current.road_id = connector_geometry.road_id;
      current.lane_id = connector_geometry.lane_id;
      current.s = s_ref;
      return Position(world, current);
    }
    remaining -= connector_geometry.total_length;
    const txLaneId destination =
        forward ? selected->toTxLaneId() : selected->fromTxLaneId();
    if (!move_to_normal_from_link(destination, forward)) {
      throw std::runtime_error(
          "Cannot advance requested distance: lane link has no reachable destination lane");
    }
  }

  if (remaining > kBoundaryEpsilon) {
    throw std::runtime_error("Cannot advance requested distance: topology traversal did not converge");
  }
  PositionWorld world = _ConvertLane2World(current);
  if (!world.isPresent()) {
    throw std::runtime_error("Cannot advance: final lane position is invalid");
  }
  return Position(world, current);
}

Position Map::Next(const Position& position, double distance, const std::string& direction) {
  PositionLane start = position.lane;
  if (!start.isPresent() && position.world.isPresent()) start = _ConvertWorld2Lane(position.world);
  if (!start) throw std::runtime_error("Cannot advance: waypoint has no lane position");
  return _AdvanceLane(start, distance, direction);
}

}  // namespace hadmap
