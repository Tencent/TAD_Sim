// Copyright 2024 Tencent Inc. All rights reserved.
//
// This file defines the class Map.

#pragma once

#include "hadmap_position.h"
#include "hadmap_waypoint.h"
#include "mapengine/engine_defs.h"
#include "mapengine/hadmap_engine.h"
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace hadmap {
class Map : public std::enable_shared_from_this<Map> {
 public:
  friend class Waypoint;

 public:
  Map();
  ~Map();

  /*! \~Chinese
   * @brief 等号运算符重载, 用于比较两个 Map 对象是否相等.
   *
   * @param[in] other another Map.
   * @return bool
   */
  bool operator==(const Map& other) const;

  /*! \~Chinese
   * @brief 从文件中加载地图.
   *
   * @param[in] fname 文件名.
   * @return bool
   */
  bool Load(const std::string& fname);

  /*! \~Chinese
   * @brief 释放地图资源.
   *
   * @return void
   */
  void Release();

  /*! \~Chinese
   * @brief 获取地图中的所有 Junctions.
   *
   * @return txJunctions
   */
  txJunctions GetAllJunctions();

  /*! \~Chinese
   * @brief 获取一个waypoint.
   *
   * @param[in] road_id 位置信息中的 road_id.
   * @param[in] lane_id 位置信息中的 lane_id.
   * @param[in] offset 与车道中心线的偏移量.
   * @param[in] s 从道路的起点沿道路参考线获取的 s 坐标.
   * @return std::shared_ptr<Waypoint>
   */
  std::shared_ptr<Waypoint> GetWaypoint(uint64_t road_id, int64_t lane_id, double offset, double s);

 private:
  struct ProjectedCurve {
    PointVec source_points;
    PointVec crs_points;
    std::vector<double> arc_lengths;
    std::vector<double> stations;
    double total_length = 0.0;
  };

  struct LaneState {
    txLanePtr lane;
    sectionpkid section_id = SECT_PKID_INVALID;
    double nominal_start = 0.0;
    double nominal_end = 0.0;
    double geometry_length = 0.0;
    double lane_s = 0.0;
    double geometry_s = 0.0;
    ProjectedCurve projected;
  };

  struct LaneWidthRecord {
    double s_offset = 0.0;
    double a = 0.0;
    double b = 0.0;
    double c = 0.0;
    double d = 0.0;
  };

  struct LaneMetadata {
    double center_offset = 0.0;
    bool reliable_center_offset = false;
    std::vector<LaneWidthRecord> widths;
  };

  enum class PlanViewType { Unknown, Line, Arc, Spiral, ParamPoly3 };

  struct PlanViewGeometry {
    PlanViewType type = PlanViewType::Unknown;
    double s = 0.0;
    double x = 0.0;
    double y = 0.0;
    double hdg = 0.0;
    double length = 0.0;
    double curvature = 0.0;
    double curv_start = 0.0;
    double curv_end = 0.0;
    double a_u = 0.0;
    double b_u = 0.0;
    double c_u = 0.0;
    double d_u = 0.0;
    double a_v = 0.0;
    double b_v = 0.0;
    double c_v = 0.0;
    double d_v = 0.0;
    bool normalized = true;
  };

  struct RoadMetadata {
    double length = 0.0;
    junctionpkid junction_id = JUNC_PKID_INVALID;
    bool level_elevation = true;
    bool reliable_lane_offset = true;
    double lane_offset = 0.0;
    std::vector<double> section_starts;
    std::vector<std::vector<int64_t>> lane_ids;
    std::vector<std::unordered_map<int64_t, LaneMetadata>> lane_metadata;
    std::vector<PlanViewGeometry> plan_view;
  };

  struct ConnectionMetadata {
    roadpkid incoming_road = ROAD_PKID_INVALID;
    roadpkid connecting_road = ROAD_PKID_INVALID;
    std::vector<std::pair<int64_t, int64_t>> lane_links;
  };

  struct ConnectorGeometry {
    txLaneLinkPtr link;
    roadpkid road_id = ROAD_PKID_INVALID;
    int64_t lane_id = 0;
    double road_length = 0.0;
    double center_offset = 0.0;
    double total_length = 0.0;
    double sdk_length = 0.0;
    double start_s = 0.0;
    double direction = 0.0;
    double ref_lon = 0.0;
    double ref_lat = 0.0;
    PointVec source_points;
    std::vector<txPoint> local_points;
    std::vector<double> station_values;
    std::vector<double> arc_lengths;
    std::vector<double> sdk_arc_lengths;
    std::vector<double> headings;
    bool reliable = false;
    std::string reason;
  };

  struct MapProjection;

  txMapHandle* _maphandler = nullptr;
  std::unordered_map<roadpkid, RoadMetadata> _road_metadata;
  std::vector<ConnectionMetadata> _connections;
  bool _use_nominal_station_distance = false;
  double _max_connector_length = 0.0;
  std::string _geo_reference;
  mutable std::unique_ptr<MapProjection> _projection;
  mutable std::mutex _projection_mutex;

 private:
  /*! \~Chinese
   * @brief 支持的地图类型.
   *
   */
  static std::map<std::string, MAP_DATA_TYPE> _kHadmapTypeDict;

  /*! \~Chinese
   * @brief 找到 world 位置点最近的 Lane
   *
   * @param[in] world
   * @return txLanePtr
   */
  txLanePtr _GetNearestLane(const PositionWorld& world);

  /*! \~Chinese
   * @brief 将 lane 坐标转换为 world 坐标.
   *
   * @param[in] world
   * @return PositionLane
   */
  PositionWorld _ConvertLane2World(const PositionLane& lane);

  /*! \~Chinese
   * @brief 将 world 坐标转换为 lane 坐标.
   *
   * @param[in] world
   * @return PositionLane
   */
  PositionLane _ConvertWorld2Lane(const PositionWorld& world);

  bool _LoadMapMetadata(const std::string& fname);
  void _ClearMapMetadata();
  bool _HasGeoReference() const;
  void _EnsureProjection() const;
  txPoint _ProjectToCrs(const txPoint& point, const char* source) const;
  txPoint _UnprojectFromCrs(const txPoint& point, const char* source) const;
  bool _BuildProjectedCurve(const txCurve* curve, ProjectedCurve& projected,
                            std::string& reason) const;
  bool _BuildProjectedLaneState(LaneState& state, std::string& reason) const;
  double _LaneGeometryArcAtStation(const LaneState& state, double s) const;
  double _LaneStationAtGeometryArc(const LaneState& state, double geometry_s) const;
  double _LaneWgs84TravelHeading(const LaneState& state, double geometry_s) const;
  double _ConnectorWgs84Heading(const ConnectorGeometry& geometry, double arc) const;
  bool _BuildLaneStates(roadpkid road_id, lanepkid lane_id, std::vector<LaneState>& states);
  bool _ResolveLaneAtS(roadpkid road_id, lanepkid lane_id, double s, LaneState& state);
  void _UpdateLaneState(LaneState& state, double s) const;
  PositionWorld _ConvertLaneState2World(const PositionLane& lane, const LaneState& state) const;
  bool _ResolveLaneAtWorld(const PositionWorld& world, LaneState& state, double& offset, double& yaw,
                           double& projection_distance);
  bool _ResolveLaneAtWorldCandidate(const txLanePtr& lane, const PositionWorld& world,
                                    LaneState& state, double& offset, double& yaw,
                                    double& projection_distance);
  double _LaneStateZAtGeometry(const LaneState& state) const;
  bool _ResolveConnectingIdentity(const txLaneLinkPtr& link, double& road_length, int64_t& lane_id,
                                  std::string& reason) const;
  bool _EvaluateConnectorLaneCenterOffset(const RoadMetadata& road, int64_t lane_id,
                                          double station, double& center_offset,
                                          std::string& reason) const;
  bool _BuildPlanViewSamples(const RoadMetadata& road, PointVec& points,
                             std::vector<double>& stations,
                             std::vector<double>& headings, std::string& reason) const;
  bool _BuildAnalyticLaneCurve(const RoadMetadata& road, int64_t lane_id, double start_s,
                               double end_s, ProjectedCurve& curve,
                               std::string& reason) const;
  bool _InferConnectorLaneIdentity(const txLaneLinkPtr& link, const PointVec& local_points,
                                   double& road_length, int64_t& lane_id,
                                   std::string& reason) const;
  bool _BuildConnectorGeometry(const txLaneLinkPtr& link, ConnectorGeometry& geometry) const;
  bool _FindConnectorGeometry(roadpkid road_id, lanepkid lane_id, ConnectorGeometry& geometry) const;
  double _InterpolateConnectorHeading(const ConnectorGeometry& geometry, double arc) const;
  double _ConnectorSAtArc(const ConnectorGeometry& geometry, double arc) const;
  bool _ConnectorArcFromS(const ConnectorGeometry& geometry, double s, double& arc) const;
  PositionWorld _ConnectorWorldAtArc(const ConnectorGeometry& geometry, double arc, double offset,
                                     const Orientation& orientation) const;
  bool _WorldToConnectorLocal(const ConnectorGeometry& geometry, const PositionWorld& world,
                              txPoint& local) const;
  bool _ProjectToConnector(const ConnectorGeometry& geometry, double x, double y, double& arc,
                           double& offset, double& heading, double& distance) const;
  PositionWorld _ConvertConnectingLane2World(const PositionLane& lane);
  Position _AdvanceLane(const PositionLane& lane, double distance, const std::string& direction);

 protected:
  /*! \~Chinese
   * @brief Position 转换函数, 实现 world 和 lane 相互转换.
   *
   * @param[in] position
   * @return Position
   */
  Position ConvertPosition(const Position& position);

  Position Next(const Position& position, double distance, const std::string& direction);
};

}  // namespace hadmap
