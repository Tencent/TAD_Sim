// Copyright 2024 Tencent Inc. All rights reserved.
//
// This file defines the class Waypoint.

#include "hadmap_waypoint.h"
#include <iostream>
#include <stdexcept>
#include "hadmap_map.h"
#include "utils.h"

namespace hadmap {
Waypoint::Waypoint() : map(nullptr), position(Position()), is_junction(false) {}

Waypoint::Waypoint(Position k_position) : map(nullptr), position(k_position), is_junction(false) {}

Waypoint::Waypoint(std::shared_ptr<Map> k_map, Position k_position)
    : map(k_map), position(k_position), is_junction(false) {
  position = k_map->ConvertPosition(k_position);
}

Waypoint::Waypoint(std::shared_ptr<Map> k_map, Position k_position, bool k_is_junction)
    : map(k_map), position(k_position), is_junction(k_is_junction) {
  position = k_map->ConvertPosition(k_position);
}

Waypoint::Waypoint(const Waypoint& other) : map(other.map), position(other.position), is_junction(other.is_junction) {}

Waypoint& Waypoint::operator=(const Waypoint& k) {
  if (this != &k) {
    map = k.map;
    position = k.position;
    is_junction = k.is_junction;
  }
  return *this;
}

bool Waypoint::operator==(const Waypoint& other) const {
  return map == other.map && position == other.position && is_junction == other.is_junction;
}

bool Waypoint::operator!() const { return !map && !is_junction && !position; }

const Waypoint Waypoint::operator+(const Waypoint& waypoint) const {
  Waypoint ret = *this;

  ret.position = this->position + waypoint.position;
  ret.is_junction = waypoint.is_junction;

  return ret;
}

const Waypoint Waypoint::operator-(const Waypoint& waypoint) const {
  Waypoint ret = *this;

  ret.position = this->position - waypoint.position;
  ret.is_junction = waypoint.is_junction;

  return ret;
}

const Waypoint Waypoint::operator*(const double d) const {
  Waypoint ret = *this;

  ret.position = this->position * d;

  return ret;
}

const Waypoint Waypoint::operator/(const double d) const {
  if (AlmostEqual(d)) {
    return *this;
  }

  Waypoint ret = *this;
  ret.position = this->position / d;
  return ret;
}

Waypoint& Waypoint::Update(uint64_t road_id, int64_t lane_id, double offset, double s, double x, double y, double z,
                           double h, double p, double r) {
  const bool lane_position_edit = road_id != 0 || lane_id != 0 || offset != 0.0 || s != 0.0;
  const bool world_position_edit = x != 0.0 || y != 0.0 || z != 0.0;
  const bool orientation_edit = h != 0.0 || p != 0.0 || r != 0.0;

  if (!map) {
    if (lane_position_edit || orientation_edit) {
      position.lane.road_id += road_id;
      position.lane.lane_id += lane_id;
      position.lane.offset += offset;
      position.lane.s += s;
      position.lane.orientation.h += h;
      position.lane.orientation.p += p;
      position.lane.orientation.r += r;
      position.lane.markPresent();
    }
    if (world_position_edit || orientation_edit) {
      position.world.x += x;
      position.world.y += y;
      position.world.z += z;
      position.world.h += h;
      position.world.p += p;
      position.world.r += r;
      position.world.markPresent();
    }
    return *this;
  }

  if (lane_position_edit && world_position_edit) {
    throw std::invalid_argument("update cannot modify both lane and world coordinates in one call");
  }

  if (!lane_position_edit && !world_position_edit) {
    if (orientation_edit && position.lane.isPresent()) {
      position.lane.orientation.h += h;
      position.lane.orientation.p += p;
      position.lane.orientation.r += r;
    }
    if (orientation_edit && position.world.isPresent()) {
      position.world.h += h;
      position.world.p += p;
      position.world.r += r;
    }
    return *this;
  }

  if (lane_position_edit) {
    if (!position.lane) {
      throw std::runtime_error("update cannot edit lane coordinates without a lane position");
    }
    Position candidate = position;
    candidate.lane.road_id += road_id;
    candidate.lane.lane_id += lane_id;
    candidate.lane.offset += offset;
    candidate.lane.s += s;
    candidate.lane.orientation.h += h;
    candidate.lane.orientation.p += p;
    candidate.lane.orientation.r += r;
    PositionWorld world = map->_ConvertLane2World(candidate.lane);
    if (!world) {
      throw std::runtime_error("update could not recompute world coordinates from the updated lane position");
    }
    candidate.world = world;
    position = candidate;
    return *this;
  }

  if (!position.world) {
    throw std::runtime_error("update cannot edit world coordinates without a world position");
  }
  Position candidate = position;
  candidate.world.x += x;
  candidate.world.y += y;
  candidate.world.z += z;
  candidate.world.h += h;
  candidate.world.p += p;
  candidate.world.r += r;
  PositionLane lane = map->_ConvertWorld2Lane(candidate.world);
  if (!lane) {
    throw std::runtime_error("update could not inverse-project the updated world position to a lane");
  }
  candidate.lane = lane;
  position = candidate;
  return *this;
}

Waypoint Waypoint::Next(double distance, std::string direction) const {
  if (!map) {
    return *this;
  }
  return Waypoint(map, map->Next(position, distance, direction));
}

}  // namespace hadmap
