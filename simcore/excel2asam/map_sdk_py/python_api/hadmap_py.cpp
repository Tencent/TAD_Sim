// Copyright 2024 Tencent Inc. All rights reserved.
//
// Stable ABI bridge for the Python-facing hadmap_py wrapper.

#define Py_LIMITED_API 0x03090000
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "hadmap_map.h"
#include "hadmap_waypoint.h"
#include "structs/hadmap_junction.h"

using namespace hadmap;

namespace {

constexpr const char* kMapCapsule = "_hadmap_py.Map";
constexpr const char* kWaypointCapsule = "_hadmap_py.Waypoint";
constexpr const char* kJunctionCapsule = "_hadmap_py.Junction";

struct MapHandle {
  std::shared_ptr<Map> value;
};

struct WaypointHandle {
  std::shared_ptr<Waypoint> value;
};

struct JunctionHandle {
  txJunctionPtr value;
};

void DestroyMapHandle(PyObject* capsule) {
  auto* handle = static_cast<MapHandle*>(PyCapsule_GetPointer(capsule, kMapCapsule));
  if (!handle) {
    PyErr_Clear();
    return;
  }
  delete handle;
}

void DestroyWaypointHandle(PyObject* capsule) {
  auto* handle = static_cast<WaypointHandle*>(PyCapsule_GetPointer(capsule, kWaypointCapsule));
  if (!handle) {
    PyErr_Clear();
    return;
  }
  delete handle;
}

void DestroyJunctionHandle(PyObject* capsule) {
  auto* handle = static_cast<JunctionHandle*>(PyCapsule_GetPointer(capsule, kJunctionCapsule));
  if (!handle) {
    PyErr_Clear();
    return;
  }
  delete handle;
}

MapHandle* GetMapHandle(PyObject* capsule) {
  return static_cast<MapHandle*>(PyCapsule_GetPointer(capsule, kMapCapsule));
}

WaypointHandle* GetWaypointHandle(PyObject* capsule) {
  return static_cast<WaypointHandle*>(PyCapsule_GetPointer(capsule, kWaypointCapsule));
}

JunctionHandle* GetJunctionHandle(PyObject* capsule) {
  return static_cast<JunctionHandle*>(PyCapsule_GetPointer(capsule, kJunctionCapsule));
}

PyObject* MakeMapCapsule(const std::shared_ptr<Map>& map) {
  auto* handle = new MapHandle{map};
  PyObject* capsule = PyCapsule_New(handle, kMapCapsule, DestroyMapHandle);
  if (!capsule) delete handle;
  return capsule;
}

PyObject* MakeWaypointCapsule(const std::shared_ptr<Waypoint>& waypoint) {
  auto* handle = new WaypointHandle{waypoint};
  PyObject* capsule = PyCapsule_New(handle, kWaypointCapsule, DestroyWaypointHandle);
  if (!capsule) delete handle;
  return capsule;
}

PyObject* MakeJunctionCapsule(const txJunctionPtr& junction) {
  auto* handle = new JunctionHandle{junction};
  PyObject* capsule = PyCapsule_New(handle, kJunctionCapsule, DestroyJunctionHandle);
  if (!capsule) delete handle;
  return capsule;
}

template <typename Function>
PyObject* Guard(Function function) {
  try {
    return function();
  } catch (const std::invalid_argument& error) {
    PyErr_SetString(PyExc_ValueError, error.what());
  } catch (const std::runtime_error& error) {
    PyErr_SetString(PyExc_RuntimeError, error.what());
  } catch (const std::exception& error) {
    PyErr_SetString(PyExc_RuntimeError, error.what());
  }
  return nullptr;
}

bool RequireArgs(PyObject* args, Py_ssize_t count) {
  if (!args || !PyTuple_Check(args) || PyTuple_Size(args) != count) {
    PyErr_SetString(PyExc_TypeError, "invalid native argument count");
    return false;
  }
  return true;
}

PyObject* Arg(PyObject* args, Py_ssize_t index) {
  return PyTuple_GetItem(args, index);
}

bool ReadBool(PyObject* object, bool& value) {
  int result = PyObject_IsTrue(object);
  if (result < 0) return false;
  value = result != 0;
  return true;
}

bool ReadDouble(PyObject* object, double& value) {
  value = PyFloat_AsDouble(object);
  return !(value == -1.0 && PyErr_Occurred());
}

bool ReadUnsigned64(PyObject* object, uint64_t& value) {
  unsigned long long parsed = PyLong_AsUnsignedLongLong(object);
  if (parsed == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return false;
  value = static_cast<uint64_t>(parsed);
  return true;
}

bool ReadSigned64(PyObject* object, int64_t& value) {
  long long parsed = PyLong_AsLongLong(object);
  if (parsed == -1 && PyErr_Occurred()) return false;
  value = static_cast<int64_t>(parsed);
  return true;
}

bool ReadString(PyObject* object, std::string& value) {
  PyObject* encoded = nullptr;
  if (PyUnicode_Check(object)) {
    encoded = PyUnicode_AsEncodedString(object, "utf-8", "strict");
    if (!encoded) return false;
  } else if (PyBytes_Check(object)) {
    encoded = object;
  } else {
    PyErr_SetString(PyExc_TypeError, "expected str or bytes");
    return false;
  }
  char* parsed = nullptr;
  Py_ssize_t size = 0;
  const int result = PyBytes_AsStringAndSize(encoded, &parsed, &size);
  if (result == 0) value.assign(parsed, static_cast<size_t>(size));
  if (encoded != object) Py_DECREF(encoded);
  if (result != 0) return false;
  return true;
}

bool SetTupleItem(PyObject* tuple, Py_ssize_t index, PyObject* value) {
  if (!value) return false;
  if (PyTuple_SetItem(tuple, index, value) < 0) {
    Py_DECREF(value);
    return false;
  }
  return true;
}

PyObject* PackedPosition(const Position& position) {
  PyObject* packed = PyTuple_New(15);
  if (!packed) return nullptr;
  PositionWorld world = position.world;
  PositionLane lane = position.lane;
  if (!SetTupleItem(packed, 0, PyBool_FromLong(world.isPresent())) ||
      !SetTupleItem(packed, 1, PyFloat_FromDouble(world.x)) ||
      !SetTupleItem(packed, 2, PyFloat_FromDouble(world.y)) ||
      !SetTupleItem(packed, 3, PyFloat_FromDouble(world.z)) ||
      !SetTupleItem(packed, 4, PyFloat_FromDouble(world.h)) ||
      !SetTupleItem(packed, 5, PyFloat_FromDouble(world.p)) ||
      !SetTupleItem(packed, 6, PyFloat_FromDouble(world.r)) ||
      !SetTupleItem(packed, 7, PyBool_FromLong(lane.isPresent())) ||
      !SetTupleItem(packed, 8, PyLong_FromUnsignedLongLong(lane.road_id)) ||
      !SetTupleItem(packed, 9, PyLong_FromLongLong(lane.lane_id)) ||
      !SetTupleItem(packed, 10, PyFloat_FromDouble(lane.offset)) ||
      !SetTupleItem(packed, 11, PyFloat_FromDouble(lane.s)) ||
      !SetTupleItem(packed, 12, PyFloat_FromDouble(lane.orientation.h)) ||
      !SetTupleItem(packed, 13, PyFloat_FromDouble(lane.orientation.p)) ||
      !SetTupleItem(packed, 14, PyFloat_FromDouble(lane.orientation.r))) {
    Py_DECREF(packed);
    return nullptr;
  }
  return packed;
}

bool ReadPackedPosition(PyObject* packed, Position& position) {
  if (!packed || !PyTuple_Check(packed) || PyTuple_Size(packed) != 15) {
    PyErr_SetString(PyExc_TypeError, "invalid packed position");
    return false;
  }
  bool world_present = false;
  if (!ReadBool(Arg(packed, 0), world_present) ||
      !ReadDouble(Arg(packed, 1), position.world.x) ||
      !ReadDouble(Arg(packed, 2), position.world.y) ||
      !ReadDouble(Arg(packed, 3), position.world.z) ||
      !ReadDouble(Arg(packed, 4), position.world.h) ||
      !ReadDouble(Arg(packed, 5), position.world.p) ||
      !ReadDouble(Arg(packed, 6), position.world.r)) {
    return false;
  }
  if (world_present) position.world.markPresent();

  bool lane_present = false;
  if (!ReadBool(Arg(packed, 7), lane_present) ||
      !ReadUnsigned64(Arg(packed, 8), position.lane.road_id) ||
      !ReadSigned64(Arg(packed, 9), position.lane.lane_id) ||
      !ReadDouble(Arg(packed, 10), position.lane.offset) ||
      !ReadDouble(Arg(packed, 11), position.lane.s) ||
      !ReadDouble(Arg(packed, 12), position.lane.orientation.h) ||
      !ReadDouble(Arg(packed, 13), position.lane.orientation.p) ||
      !ReadDouble(Arg(packed, 14), position.lane.orientation.r)) {
    return false;
  }
  if (lane_present) position.lane.markPresent();
  return true;
}

bool ReadOptionalMap(PyObject* object, std::shared_ptr<Map>& map) {
  if (object == Py_None) {
    map.reset();
    return true;
  }
  MapHandle* handle = GetMapHandle(object);
  if (!handle) return false;
  map = handle->value;
  return true;
}

PyObject* MapNew(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 0)) return nullptr;
  return Guard([]() { return MakeMapCapsule(std::make_shared<Map>()); });
}

PyObject* MapLoad(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 2)) return nullptr;
  return Guard([&]() {
    MapHandle* handle = GetMapHandle(Arg(args, 0));
    std::string filename;
    if (!handle || !ReadString(Arg(args, 1), filename)) return static_cast<PyObject*>(nullptr);
    return PyBool_FromLong(handle->value->Load(filename));
  });
}

PyObject* MapRelease(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    MapHandle* handle = GetMapHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    handle->value->Release();
    Py_RETURN_NONE;
  });
}

PyObject* MapGetWaypoint(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 5)) return nullptr;
  return Guard([&]() {
    MapHandle* handle = GetMapHandle(Arg(args, 0));
    uint64_t road_id = 0;
    int64_t lane_id = 0;
    double offset = 0.0;
    double station = 0.0;
    if (!handle || !ReadUnsigned64(Arg(args, 1), road_id) ||
        !ReadSigned64(Arg(args, 2), lane_id) ||
        !ReadDouble(Arg(args, 3), offset) ||
        !ReadDouble(Arg(args, 4), station)) {
      return static_cast<PyObject*>(nullptr);
    }
    return MakeWaypointCapsule(handle->value->GetWaypoint(road_id, lane_id, offset, station));
  });
}

PyObject* MapGetJunctions(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    MapHandle* handle = GetMapHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    txJunctions junctions = handle->value->GetAllJunctions();
    PyObject* result = PyList_New(static_cast<Py_ssize_t>(junctions.size()));
    if (!result) return static_cast<PyObject*>(nullptr);
    for (size_t i = 0; i < junctions.size(); ++i) {
      PyObject* capsule = MakeJunctionCapsule(junctions[i]);
      if (!capsule) {
        Py_DECREF(result);
        return static_cast<PyObject*>(nullptr);
      }
      if (PyList_SetItem(result, static_cast<Py_ssize_t>(i), capsule) < 0) {
        Py_DECREF(capsule);
        Py_DECREF(result);
        return static_cast<PyObject*>(nullptr);
      }
    }
    return result;
  });
}

PyObject* WaypointNew(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 3)) return nullptr;
  return Guard([&]() {
    Position position;
    bool is_junction = false;
    if (!ReadPackedPosition(Arg(args, 0), position) ||
        !ReadBool(Arg(args, 1), is_junction)) {
      return static_cast<PyObject*>(nullptr);
    }
    std::shared_ptr<Map> map;
    if (!ReadOptionalMap(Arg(args, 2), map)) return static_cast<PyObject*>(nullptr);
    std::shared_ptr<Waypoint> waypoint;
    if (map) {
      waypoint = std::make_shared<Waypoint>(map, position, is_junction);
    } else {
      waypoint = std::make_shared<Waypoint>(position);
      waypoint->is_junction = is_junction;
    }
    return MakeWaypointCapsule(waypoint);
  });
}

PyObject* WaypointGetState(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    PyObject* packed = PackedPosition(handle->value->position);
    if (!packed) return static_cast<PyObject*>(nullptr);
    PyObject* result = PyTuple_New(2);
    if (!result) {
      Py_DECREF(packed);
      return static_cast<PyObject*>(nullptr);
    }
    if (!SetTupleItem(result, 0, packed) ||
        !SetTupleItem(result, 1, PyBool_FromLong(handle->value->is_junction))) {
      Py_DECREF(result);
      return static_cast<PyObject*>(nullptr);
    }
    return result;
  });
}

PyObject* WaypointSetState(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 4)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    Position position;
    bool is_junction = false;
    std::shared_ptr<Map> map;
    if (!handle || !ReadPackedPosition(Arg(args, 1), position) ||
        !ReadBool(Arg(args, 2), is_junction) ||
        !ReadOptionalMap(Arg(args, 3), map)) {
      return static_cast<PyObject*>(nullptr);
    }
    handle->value->position = position;
    handle->value->is_junction = is_junction;
    handle->value->map = map;
    Py_RETURN_NONE;
  });
}

PyObject* WaypointCopy(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    return MakeWaypointCapsule(std::make_shared<Waypoint>(*handle->value));
  });
}

PyObject* WaypointBinary(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 3)) return nullptr;
  return Guard([&]() {
    WaypointHandle* left = GetWaypointHandle(Arg(args, 0));
    WaypointHandle* right = GetWaypointHandle(Arg(args, 1));
    int64_t operation = 0;
    if (!left || !right || !ReadSigned64(Arg(args, 2), operation)) {
      return static_cast<PyObject*>(nullptr);
    }
    std::shared_ptr<Waypoint> result;
    if (operation == 0) {
      result = std::make_shared<Waypoint>(*left->value + *right->value);
    } else if (operation == 1) {
      result = std::make_shared<Waypoint>(*left->value - *right->value);
    } else {
      PyErr_SetString(PyExc_ValueError, "invalid waypoint binary operation");
      return static_cast<PyObject*>(nullptr);
    }
    return MakeWaypointCapsule(result);
  });
}

PyObject* WaypointScale(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 3)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    double scalar = 0.0;
    bool divide = false;
    if (!handle || !ReadDouble(Arg(args, 1), scalar) ||
        !ReadBool(Arg(args, 2), divide)) {
      return static_cast<PyObject*>(nullptr);
    }
    std::shared_ptr<Waypoint> result = divide
                                           ? std::make_shared<Waypoint>(*handle->value / scalar)
                                           : std::make_shared<Waypoint>(*handle->value * scalar);
    return MakeWaypointCapsule(result);
  });
}

PyObject* WaypointUpdate(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 11)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    uint64_t road_id = 0;
    int64_t lane_id = 0;
    double offset = 0.0;
    double station = 0.0;
    double x = 0.0;
    double y = 0.0;
    double z = 0.0;
    double h = 0.0;
    double p = 0.0;
    double r = 0.0;
    if (!handle || !ReadUnsigned64(Arg(args, 1), road_id) ||
        !ReadSigned64(Arg(args, 2), lane_id) ||
        !ReadDouble(Arg(args, 3), offset) ||
        !ReadDouble(Arg(args, 4), station) ||
        !ReadDouble(Arg(args, 5), x) ||
        !ReadDouble(Arg(args, 6), y) ||
        !ReadDouble(Arg(args, 7), z) ||
        !ReadDouble(Arg(args, 8), h) ||
        !ReadDouble(Arg(args, 9), p) ||
        !ReadDouble(Arg(args, 10), r)) {
      return static_cast<PyObject*>(nullptr);
    }
    handle->value->Update(road_id, lane_id, offset, station, x, y, z, h, p, r);
    Py_RETURN_NONE;
  });
}

PyObject* WaypointNext(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 3)) return nullptr;
  return Guard([&]() {
    WaypointHandle* handle = GetWaypointHandle(Arg(args, 0));
    double distance = 0.0;
    std::string direction;
    if (!handle || !ReadDouble(Arg(args, 1), distance) ||
        !ReadString(Arg(args, 2), direction)) {
      return static_cast<PyObject*>(nullptr);
    }
    return MakeWaypointCapsule(std::make_shared<Waypoint>(handle->value->Next(distance, direction)));
  });
}

PyObject* UnsignedList(const std::vector<uint64_t>& values) {
  PyObject* result = PyList_New(static_cast<Py_ssize_t>(values.size()));
  if (!result) return nullptr;
  for (size_t i = 0; i < values.size(); ++i) {
    PyObject* value = PyLong_FromUnsignedLongLong(values[i]);
    if (!value) {
      Py_DECREF(result);
      return nullptr;
    }
    if (PyList_SetItem(result, static_cast<Py_ssize_t>(i), value) < 0) {
      Py_DECREF(value);
      Py_DECREF(result);
      return nullptr;
    }
  }
  return result;
}

PyObject* JunctionGetId(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    JunctionHandle* handle = GetJunctionHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    return PyLong_FromUnsignedLongLong(handle->value->getId());
  });
}

PyObject* JunctionGetLaneLinkIds(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    JunctionHandle* handle = GetJunctionHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    std::vector<lanelinkpkid> values;
    handle->value->getLaneLink(values);
    std::vector<uint64_t> converted(values.begin(), values.end());
    return UnsignedList(converted);
  });
}

PyObject* JunctionGetEntranceRoadIds(PyObject*, PyObject* args) {
  if (!RequireArgs(args, 1)) return nullptr;
  return Guard([&]() {
    JunctionHandle* handle = GetJunctionHandle(Arg(args, 0));
    if (!handle) return static_cast<PyObject*>(nullptr);
    txJunction copy(*handle->value);
    std::vector<roadpkid> values;
    copy.getEntranceRoads(values);
    std::vector<uint64_t> converted(values.begin(), values.end());
    return UnsignedList(converted);
  });
}

PyMethodDef kMethods[] = {
    {"map_new", MapNew, METH_VARARGS, "Create a map handle."},
    {"map_load", MapLoad, METH_VARARGS, "Load a map."},
    {"map_release", MapRelease, METH_VARARGS, "Release map resources."},
    {"map_get_waypoint", MapGetWaypoint, METH_VARARGS, "Create a waypoint on a map."},
    {"map_get_junctions", MapGetJunctions, METH_VARARGS, "Get all junctions."},
    {"waypoint_new", WaypointNew, METH_VARARGS, "Create a waypoint."},
    {"waypoint_get_state", WaypointGetState, METH_VARARGS, "Get a waypoint state."},
    {"waypoint_set_state", WaypointSetState, METH_VARARGS, "Set a waypoint state."},
    {"waypoint_copy", WaypointCopy, METH_VARARGS, "Copy a waypoint."},
    {"waypoint_binary", WaypointBinary, METH_VARARGS, "Combine two waypoints."},
    {"waypoint_scale", WaypointScale, METH_VARARGS, "Scale a waypoint."},
    {"waypoint_update", WaypointUpdate, METH_VARARGS, "Update a waypoint."},
    {"waypoint_next", WaypointNext, METH_VARARGS, "Advance a waypoint."},
    {"junction_get_id", JunctionGetId, METH_VARARGS, "Get a junction id."},
    {"junction_get_lanelink_ids", JunctionGetLaneLinkIds, METH_VARARGS, "Get junction lane links."},
    {"junction_get_entrance_road_ids", JunctionGetEntranceRoadIds, METH_VARARGS,
     "Get junction entrance roads."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef kModule = {
    PyModuleDef_HEAD_INIT,
    "_hadmap_native",
    "Stable ABI native bridge for hadmap_py.",
    -1,
    kMethods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace

PyMODINIT_FUNC PyInit__hadmap_native(void) { return PyModule_Create(&kModule); }
