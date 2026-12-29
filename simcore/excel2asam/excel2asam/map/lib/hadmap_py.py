#!/usr/bin/env python3
# Python-facing wrapper for the CPython 3.9 Stable ABI native bridge.
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from . import _hadmap_native as _native

ABI3_MIN_PYTHON = (3, 9)
NATIVE_EXTENSION_PATH = Path(_native.__file__).resolve()
_EPSILON = 1e-2
_UNSET = object()


def _almost_equal(left: float, right: float = 0.0) -> bool:
    return abs(left - right) < _EPSILON


class Orientation:
    __slots__ = ("h", "p", "r")

    def __init__(self, h: float = 0.0, p: float = 0.0, r: float = 0.0) -> None:
        self.h = float(h)
        self.p = float(p)
        self.r = float(r)

    def __copy__(self) -> Orientation:
        return Orientation(self.h, self.p, self.r)

    def assign(self, other: Orientation) -> Orientation:
        if not isinstance(other, Orientation):
            raise TypeError("assign expects Orientation")
        self.h, self.p, self.r = other.h, other.p, other.r
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Orientation):
            return NotImplemented
        return _almost_equal(self.h, other.h) and _almost_equal(self.p, other.p) and _almost_equal(self.r, other.r)

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def is_zero(self) -> bool:
        return _almost_equal(self.h) and _almost_equal(self.p) and _almost_equal(self.r)

    def __add__(self, other: Orientation) -> Orientation:
        if not isinstance(other, Orientation):
            return NotImplemented
        return Orientation(self.h + other.h, self.p + other.p, self.r + other.r)

    def __sub__(self, other: Orientation) -> Orientation:
        if not isinstance(other, Orientation):
            return NotImplemented
        return Orientation(self.h - other.h, self.p - other.p, self.r - other.r)

    def __mul__(self, value: float) -> Orientation:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        return Orientation(self.h * scalar, self.p * scalar, self.r * scalar)

    def __truediv__(self, value: float) -> Orientation:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        if _almost_equal(scalar):
            return copy.copy(self)
        return Orientation(self.h / scalar, self.p / scalar, self.r / scalar)

    def __repr__(self) -> str:
        return f"Orientation(h={self.h}, p={self.p}, r={self.r})"


class PositionWorld:
    __slots__ = ("x", "y", "z", "h", "p", "r", "_present")
    _FIELDS = ("x", "y", "z", "h", "p", "r")

    def __init__(
        self,
        x: Any = _UNSET,
        y: Any = _UNSET,
        z: Any = _UNSET,
        h: Any = _UNSET,
        p: Any = _UNSET,
        r: Any = _UNSET,
    ) -> None:
        object.__setattr__(self, "_present", False)
        for name in self._FIELDS:
            object.__setattr__(self, name, 0.0)
        if x is _UNSET and y is _UNSET and z is _UNSET and h is _UNSET and p is _UNSET and r is _UNSET:
            return
        if x is _UNSET or y is _UNSET or z is _UNSET:
            raise TypeError("PositionWorld requires x, y and z")
        object.__setattr__(self, "x", float(x))
        object.__setattr__(self, "y", float(y))
        object.__setattr__(self, "z", float(z))
        object.__setattr__(self, "h", 0.0 if h is _UNSET else float(h))
        object.__setattr__(self, "p", 0.0 if p is _UNSET else float(p))
        object.__setattr__(self, "r", 0.0 if r is _UNSET else float(r))
        object.__setattr__(self, "_present", True)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._FIELDS:
            object.__setattr__(self, name, float(value))
            object.__setattr__(self, "_present", True)
            return
        object.__setattr__(self, name, value)

    def _is_present(self) -> bool:
        return self._present or any(getattr(self, name) != 0.0 for name in self._FIELDS)

    def __copy__(self) -> PositionWorld:
        result = PositionWorld()
        for name in self._FIELDS:
            object.__setattr__(result, name, getattr(self, name))
        object.__setattr__(result, "_present", self._present)
        return result

    def assign(self, other: PositionWorld) -> PositionWorld:
        if not isinstance(other, PositionWorld):
            raise TypeError("assign expects PositionWorld")
        for name in self._FIELDS:
            object.__setattr__(self, name, getattr(other, name))
        object.__setattr__(self, "_present", other._present)
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PositionWorld):
            return NotImplemented
        return self._is_present() == other._is_present() and all(
            _almost_equal(getattr(self, name), getattr(other, name)) for name in self._FIELDS
        )

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def is_zero(self) -> bool:
        return not self._is_present()

    def __add__(self, other: PositionWorld) -> PositionWorld:
        if not isinstance(other, PositionWorld):
            return NotImplemented
        result = copy.copy(self)
        object.__setattr__(
            result,
            "_present",
            self._present or other._present,
        )
        for name in self._FIELDS:
            object.__setattr__(result, name, getattr(self, name) + getattr(other, name))
        return result

    def __sub__(self, other: PositionWorld) -> PositionWorld:
        if not isinstance(other, PositionWorld):
            return NotImplemented
        result = copy.copy(self)
        object.__setattr__(
            result,
            "_present",
            self._present or other._present,
        )
        for name in self._FIELDS:
            object.__setattr__(result, name, getattr(self, name) - getattr(other, name))
        return result

    def __mul__(self, value: float) -> PositionWorld:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        result = copy.copy(self)
        for name in self._FIELDS:
            object.__setattr__(result, name, getattr(self, name) * scalar)
        return result

    def __truediv__(self, value: float) -> PositionWorld:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        if _almost_equal(scalar):
            return copy.copy(self)
        return self * (1.0 / scalar)

    def __repr__(self) -> str:
        return f"PositionWorld(x={self.x}, y={self.y}, z={self.z}, h={self.h}, p={self.p}, r={self.r})"


class PositionLane:
    __slots__ = ("road_id", "lane_id", "offset", "s", "orientation", "_present")

    def __init__(
        self,
        road_id: Any = _UNSET,
        lane_id: Any = _UNSET,
        offset: Any = _UNSET,
        s: Any = _UNSET,
        orientation: Orientation | None = None,
    ) -> None:
        object.__setattr__(self, "_present", False)
        object.__setattr__(self, "road_id", 0)
        object.__setattr__(self, "lane_id", 0)
        object.__setattr__(self, "offset", 0.0)
        object.__setattr__(self, "s", 0.0)
        object.__setattr__(self, "orientation", Orientation())
        values = (road_id, lane_id, offset, s)
        if all(value is _UNSET for value in values):
            if orientation is not None:
                raise TypeError("orientation requires a lane position")
            return
        if any(value is _UNSET for value in values):
            raise TypeError("PositionLane requires road_id, lane_id, offset and s")
        object.__setattr__(self, "road_id", int(road_id))
        object.__setattr__(self, "lane_id", int(lane_id))
        object.__setattr__(self, "offset", float(offset))
        object.__setattr__(self, "s", float(s))
        if orientation is not None:
            if not isinstance(orientation, Orientation):
                raise TypeError("orientation must be Orientation")
            object.__setattr__(self, "orientation", copy.copy(orientation))
        object.__setattr__(self, "_present", True)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("road_id", "lane_id"):
            object.__setattr__(self, name, int(value))
            object.__setattr__(self, "_present", True)
            return
        if name in ("offset", "s"):
            object.__setattr__(self, name, float(value))
            object.__setattr__(self, "_present", True)
            return
        if name == "orientation":
            if not isinstance(value, Orientation):
                raise TypeError("orientation must be Orientation")
            object.__setattr__(self, "orientation", copy.copy(value))
            object.__setattr__(self, "_present", True)
            return
        object.__setattr__(self, name, value)

    def _is_present(self) -> bool:
        return (
            self._present
            or self.road_id != 0
            or self.lane_id != 0
            or self.offset != 0.0
            or self.s != 0.0
            or not self.orientation.is_zero()
        )

    def __copy__(self) -> PositionLane:
        result = PositionLane()
        for name in ("road_id", "lane_id", "offset", "s", "orientation"):
            value = getattr(self, name)
            object.__setattr__(result, name, copy.copy(value) if name == "orientation" else value)
        object.__setattr__(result, "_present", self._present)
        return result

    def assign(self, other: PositionLane) -> PositionLane:
        if not isinstance(other, PositionLane):
            raise TypeError("assign expects PositionLane")
        for name in ("road_id", "lane_id", "offset", "s"):
            object.__setattr__(self, name, getattr(other, name))
        object.__setattr__(self, "orientation", copy.copy(other.orientation))
        object.__setattr__(self, "_present", other._present)
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PositionLane):
            return NotImplemented
        return (
            self._is_present() == other._is_present()
            and self.road_id == other.road_id
            and self.lane_id == other.lane_id
            and _almost_equal(self.offset, other.offset)
            and _almost_equal(self.s, other.s)
            and self.orientation == other.orientation
        )

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def is_zero(self) -> bool:
        return not self._is_present()

    def __add__(self, other: PositionLane) -> PositionLane:
        if not isinstance(other, PositionLane):
            return NotImplemented
        result = copy.copy(self)
        object.__setattr__(result, "_present", self._present or other._present)
        object.__setattr__(result, "road_id", self.road_id + other.road_id)
        object.__setattr__(result, "lane_id", self.lane_id + other.lane_id)
        object.__setattr__(result, "offset", self.offset + other.offset)
        object.__setattr__(result, "s", self.s + other.s)
        object.__setattr__(result, "orientation", self.orientation + other.orientation)
        return result

    def __sub__(self, other: PositionLane) -> PositionLane:
        if not isinstance(other, PositionLane):
            return NotImplemented
        result = copy.copy(self)
        object.__setattr__(result, "_present", self._present or other._present)
        object.__setattr__(result, "road_id", self.road_id - other.road_id)
        object.__setattr__(result, "lane_id", self.lane_id - other.lane_id)
        object.__setattr__(result, "offset", self.offset - other.offset)
        object.__setattr__(result, "s", self.s - other.s)
        object.__setattr__(result, "orientation", self.orientation - other.orientation)
        return result

    def __mul__(self, value: float) -> PositionLane:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        result = copy.copy(self)
        object.__setattr__(result, "road_id", int(self.road_id * scalar))
        object.__setattr__(result, "lane_id", int(self.lane_id * scalar))
        object.__setattr__(result, "offset", self.offset * scalar)
        object.__setattr__(result, "s", self.s * scalar)
        object.__setattr__(result, "orientation", self.orientation * scalar)
        return result

    def __truediv__(self, value: float) -> PositionLane:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        if _almost_equal(scalar):
            return copy.copy(self)
        return self * (1.0 / scalar)

    def __repr__(self) -> str:
        return (
            f"PositionLane(road_id={self.road_id}, lane_id={self.lane_id}, "
            f"offset={self.offset}, s={self.s}, orientation={self.orientation!r})"
        )


class Position:
    __slots__ = ("world", "lane")

    def __init__(
        self,
        world: PositionWorld | PositionLane | None = None,
        lane: PositionLane | None = None,
    ) -> None:
        if isinstance(world, PositionLane):
            if lane is not None:
                raise TypeError("Position cannot accept two lane positions")
            lane = world
            world = None
        if world is not None and not isinstance(world, PositionWorld):
            raise TypeError("world must be PositionWorld")
        if lane is not None and not isinstance(lane, PositionLane):
            raise TypeError("lane must be PositionLane")
        object.__setattr__(self, "world", copy.copy(world) if world is not None else PositionWorld())
        object.__setattr__(self, "lane", copy.copy(lane) if lane is not None else PositionLane())

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "world":
            if not isinstance(value, PositionWorld):
                raise TypeError("world must be PositionWorld")
            object.__setattr__(self, name, copy.copy(value))
            return
        if name == "lane":
            if not isinstance(value, PositionLane):
                raise TypeError("lane must be PositionLane")
            object.__setattr__(self, name, copy.copy(value))
            return
        object.__setattr__(self, name, value)

    def __copy__(self) -> Position:
        return Position(copy.copy(self.world), copy.copy(self.lane))

    def assign(self, other: Position) -> Position:
        if not isinstance(other, Position):
            raise TypeError("assign expects Position")
        object.__setattr__(self, "world", copy.copy(other.world))
        object.__setattr__(self, "lane", copy.copy(other.lane))
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Position):
            return NotImplemented
        return self.world == other.world and self.lane == other.lane

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def is_zero(self) -> bool:
        return self.world.is_zero() and self.lane.is_zero()

    def __add__(self, other: Position) -> Position:
        if not isinstance(other, Position):
            return NotImplemented
        return Position(self.world + other.world, self.lane + other.lane)

    def __sub__(self, other: Position) -> Position:
        if not isinstance(other, Position):
            return NotImplemented
        return Position(self.world - other.world, self.lane - other.lane)

    def __mul__(self, value: float) -> Position:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        return Position(self.world * scalar, self.lane * scalar)

    def __truediv__(self, value: float) -> Position:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        if _almost_equal(scalar):
            return copy.copy(self)
        return Position(self.world / scalar, self.lane / scalar)

    def __repr__(self) -> str:
        return f"Position(world={self.world!r}, lane={self.lane!r})"


def _pack_position(position: Position) -> tuple:
    world = position.world
    lane = position.lane
    orientation = lane.orientation
    return (
        bool(world._is_present()),
        float(world.x),
        float(world.y),
        float(world.z),
        float(world.h),
        float(world.p),
        float(world.r),
        bool(lane._is_present()),
        int(lane.road_id),
        int(lane.lane_id),
        float(lane.offset),
        float(lane.s),
        float(orientation.h),
        float(orientation.p),
        float(orientation.r),
    )


def _unpack_position(values: tuple) -> Position:
    world = PositionWorld()
    for index, name in enumerate(("x", "y", "z", "h", "p", "r"), start=1):
        object.__setattr__(world, name, float(values[index]))
    object.__setattr__(world, "_present", bool(values[0]))

    lane = PositionLane()
    object.__setattr__(lane, "road_id", int(values[8]))
    object.__setattr__(lane, "lane_id", int(values[9]))
    object.__setattr__(lane, "offset", float(values[10]))
    object.__setattr__(lane, "s", float(values[11]))
    orientation = Orientation(float(values[12]), float(values[13]), float(values[14]))
    object.__setattr__(lane, "orientation", orientation)
    object.__setattr__(lane, "_present", bool(values[7]))
    return Position(world, lane)


class Map:
    __slots__ = ("_capsule",)

    def __init__(self) -> None:
        self._capsule = _native.map_new()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Map):
            return NotImplemented
        return self is other

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def load(self, filename: str | os.PathLike) -> bool:
        return bool(_native.map_load(self._capsule, os.fspath(filename)))

    def release(self) -> None:
        _native.map_release(self._capsule)

    def get_all_junctions(self) -> list:
        return [txJunction._from_capsule(capsule) for capsule in _native.map_get_junctions(self._capsule)]

    def get_waypoint(self, road_id: int, lane_id: int, offset: float, s: float) -> Waypoint:
        capsule = _native.map_get_waypoint(self._capsule, int(road_id), int(lane_id), float(offset), float(s))
        return Waypoint._from_native(capsule, self)

    def __repr__(self) -> str:
        return f"<Map at {hex(id(self))}>"


class Waypoint:
    __slots__ = ("_capsule", "_map", "_position", "_is_junction")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        allowed = {"map", "position", "is_junction"}
        unknown = set(kwargs) - allowed
        if unknown:
            raise TypeError(f"unexpected keyword argument: {sorted(unknown)[0]}")
        map_object = kwargs.get("map")
        position = kwargs.get("position")
        is_junction = kwargs.get("is_junction", False)

        if len(args) == 1:
            if map_object is not None or position is not None or "is_junction" in kwargs:
                raise TypeError("invalid Waypoint constructor arguments")
            position = args[0]
        elif len(args) == 2:
            if "map" in kwargs or "position" in kwargs:
                raise TypeError("invalid Waypoint constructor arguments")
            map_object, position = args
        elif len(args) == 3:
            if "map" in kwargs or "position" in kwargs or "is_junction" in kwargs:
                raise TypeError("invalid Waypoint constructor arguments")
            map_object, position, is_junction = args
        elif args:
            raise TypeError("invalid Waypoint constructor arguments")

        if position is None:
            position = Position()
        if not isinstance(position, Position):
            raise TypeError("position must be Position")
        if map_object is not None and not isinstance(map_object, Map):
            raise TypeError("map must be Map")

        self._map = map_object
        self._position = position
        self._is_junction = bool(is_junction)
        if map_object is None:
            self._capsule = None
        else:
            self._capsule = _native.waypoint_new(
                _pack_position(position),
                self._is_junction,
                map_object._capsule,
            )
            self._refresh_from_native()

    @classmethod
    def from_lane_values(
        cls,
        road_id: int,
        lane_id: int,
        offset: float,
        s: float,
        h: float = 0.0,
    ) -> Waypoint:
        """Build a map-less lane waypoint without native round-trips."""
        orientation = Orientation.__new__(Orientation)
        object.__setattr__(orientation, "h", float(h))
        object.__setattr__(orientation, "p", 0.0)
        object.__setattr__(orientation, "r", 0.0)

        lane = PositionLane.__new__(PositionLane)
        object.__setattr__(lane, "road_id", int(road_id))
        object.__setattr__(lane, "lane_id", int(lane_id))
        object.__setattr__(lane, "offset", float(offset))
        object.__setattr__(lane, "s", float(s))
        object.__setattr__(lane, "orientation", orientation)
        object.__setattr__(lane, "_present", True)

        position = Position.__new__(Position)
        object.__setattr__(position, "world", PositionWorld())
        object.__setattr__(position, "lane", lane)

        result = cls.__new__(cls)
        result._capsule = None
        result._map = None
        result._position = position
        result._is_junction = False
        return result

    @classmethod
    def _from_native(cls, capsule: Any, map_object: Map | None) -> Waypoint:
        result = cls.__new__(cls)
        result._capsule = capsule
        result._map = map_object
        result._position = Position()
        result._is_junction = False
        result._refresh_from_native()
        return result

    def _sync_native(self) -> None:
        if self._capsule is None:
            self._capsule = _native.waypoint_new(
                _pack_position(self._position),
                self._is_junction,
                self._map._capsule if self._map is not None else None,
            )
        _native.waypoint_set_state(
            self._capsule,
            _pack_position(self._position),
            self._is_junction,
            self._map._capsule if self._map is not None else None,
        )

    def _refresh_from_native(self) -> None:
        if self._capsule is None:
            return
        packed, is_junction = _native.waypoint_get_state(self._capsule)
        self._position = _unpack_position(packed)
        self._is_junction = bool(is_junction)

    @property
    def map(self) -> Map | None:
        return self._map

    @map.setter
    def map(self, value: Map | None) -> None:
        if value is not None and not isinstance(value, Map):
            raise TypeError("map must be Map or None")
        self._map = value
        if self._capsule is not None:
            self._sync_native()

    @property
    def position(self) -> Position:
        return self._position

    @position.setter
    def position(self, value: Position) -> None:
        if not isinstance(value, Position):
            raise TypeError("position must be Position")
        self._position = value
        if self._capsule is not None:
            self._sync_native()

    @property
    def is_junction(self) -> bool:
        return self._is_junction

    @is_junction.setter
    def is_junction(self, value: Any) -> None:
        self._is_junction = bool(value)
        if self._capsule is not None:
            self._sync_native()

    def __copy__(self) -> Waypoint:
        if self._capsule is None:
            return Waypoint(position=copy.copy(self._position), is_junction=self._is_junction)
        self._sync_native()
        return self._from_native(_native.waypoint_copy(self._capsule), self._map)

    def assign(self, other: Waypoint) -> Waypoint:
        if not isinstance(other, Waypoint):
            raise TypeError("assign expects Waypoint")
        self._map = other._map
        self._position = copy.copy(other._position)
        self._is_junction = other._is_junction
        if self._capsule is not None:
            self._sync_native()
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Waypoint):
            return NotImplemented
        return self._map == other._map and self._position == other._position and self._is_junction == other._is_junction

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def is_zero(self) -> bool:
        return self._map is None and not self._is_junction and self._position.is_zero()

    def __add__(self, other: Waypoint) -> Waypoint:
        if not isinstance(other, Waypoint):
            return NotImplemented
        self._sync_native()
        other._sync_native()
        capsule = _native.waypoint_binary(self._capsule, other._capsule, 0)
        return self._from_native(capsule, self._map)

    def __sub__(self, other: Waypoint) -> Waypoint:
        if not isinstance(other, Waypoint):
            return NotImplemented
        self._sync_native()
        other._sync_native()
        capsule = _native.waypoint_binary(self._capsule, other._capsule, 1)
        return self._from_native(capsule, self._map)

    def __mul__(self, value: float) -> Waypoint:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        self._sync_native()
        capsule = _native.waypoint_scale(self._capsule, scalar, False)
        return self._from_native(capsule, self._map)

    def __truediv__(self, value: float) -> Waypoint:
        try:
            scalar = float(value)
        except (TypeError, ValueError):
            return NotImplemented
        self._sync_native()
        capsule = _native.waypoint_scale(self._capsule, scalar, True)
        return self._from_native(capsule, self._map)

    def update(
        self,
        road_id: int = 0,
        lane_id: int = 0,
        offset: float = 0.0,
        s: float = 0.0,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        h: float = 0.0,
        p: float = 0.0,
        r: float = 0.0,
    ) -> Waypoint:
        self._sync_native()
        _native.waypoint_update(
            self._capsule,
            int(road_id),
            int(lane_id),
            float(offset),
            float(s),
            float(x),
            float(y),
            float(z),
            float(h),
            float(p),
            float(r),
        )
        self._refresh_from_native()
        return self

    def next(self, distance: float = 0.0, direction: str = "T") -> Waypoint:
        self._sync_native()
        capsule = _native.waypoint_next(self._capsule, float(distance), str(direction))
        return self._from_native(capsule, self._map)

    def __repr__(self) -> str:
        return f"Waypoint(map={self._map!r}, position={self._position!r}, is_junction={self._is_junction})"


class txRoad:
    __slots__ = ("_id", "_name")

    def __init__(self, *args: Any) -> None:
        if not args:
            self._id = 0
            self._name = ""
        elif len(args) == 1 and isinstance(args[0], txRoad):
            self._id = args[0]._id
            self._name = args[0]._name
        elif len(args) == 2:
            self._id = int(args[0])
            self._name = str(args[1])
        else:
            raise TypeError("txRoad expects (), (id, name), or another txRoad")

    def get_id(self) -> int:
        return self._id

    def __repr__(self) -> str:
        return f"<txRoad with ID: {self._id}>"


class txJunction:
    __slots__ = ("_capsule", "_id")

    def __init__(self, value: Any = 0) -> None:
        if isinstance(value, txJunction):
            self._capsule = value._capsule
            self._id = value._id
        else:
            self._capsule = None
            self._id = int(value)

    @classmethod
    def _from_capsule(cls, capsule: Any) -> txJunction:
        result = cls.__new__(cls)
        result._capsule = capsule
        result._id = _native.junction_get_id(capsule)
        return result

    def get_id(self) -> int:
        return self._id

    def get_lanelink_ids(self) -> list:
        if self._capsule is None:
            return []
        return list(_native.junction_get_lanelink_ids(self._capsule))

    def get_entrance_road_ids(self) -> list:
        if self._capsule is None:
            return []
        return list(_native.junction_get_entrance_road_ids(self._capsule))

    def __repr__(self) -> str:
        return f"<txJunction with ID: {self._id}>"


class txLaneLink:
    __slots__ = ("_id", "_junction_id")

    def __init__(self, other: txLaneLink | None = None) -> None:
        self._id = 0 if other is None else other._id
        self._junction_id = 0 if other is None else other._junction_id

    def get_id(self) -> int:
        return self._id

    def from_road_id(self) -> int:
        return 0

    def set_junction_id(self, value: int) -> txLaneLink:
        self._junction_id = int(value)
        return self

    def __repr__(self) -> str:
        return f"<txLaneLink with ID: {self._id}>"


__all__ = [
    "ABI3_MIN_PYTHON",
    "NATIVE_EXTENSION_PATH",
    "Map",
    "Orientation",
    "Position",
    "PositionLane",
    "PositionWorld",
    "Waypoint",
    "txJunction",
    "txLaneLink",
    "txRoad",
]
