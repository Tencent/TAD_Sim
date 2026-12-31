from __future__ import annotations

import bisect
import copy
import hashlib
import math
import os
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path

import hadmap_py
import pytest

HERE = Path(__file__).resolve().parent
MAPS = HERE / "maps"
REPO_ROOT = HERE.parents[3]
CROSSROAD = MAPS / "crossroad_signals.xodr"
MULTISECTION = MAPS / "multisection.xodr"
UTM_NEAR_ORIGIN = MAPS / "utm_near_origin.xodr"
UNRELIABLE_CONNECTOR = MAPS / "unreliable_connector.xodr"
VARIABLE_WIDTH_CONNECTOR = MAPS / "variable_width_connector.xodr"
MISSING_WIDTH_CONNECTOR = MAPS / "missing_width_connector.xodr"
CURVED_NO_GEO = MAPS / "curved_no_geo.xodr"
OBJECT_METADATA = MAPS / "object_metadata.xodr"
CIRCLE_CROSS = REPO_ROOT / "simcore" / "map_server" / "opendrive_io" / "test_data" / "circle_cross.xodr"

WGS84_RADIUS_M = 6378137.0


@contextmanager
def loaded_map(path: Path):
    path = Path(path)
    if not path.is_file():
        pytest.skip(f"fixture unavailable: {path}")
    mapper = hadmap_py.Map()
    assert mapper.load(str(path))
    try:
        yield mapper
    finally:
        mapper.release()


def wrap(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def lon_delta_m(left: float, right: float) -> float:
    return math.radians(right - left) * WGS84_RADIUS_M


def lat_delta_m(lower: float, upper: float) -> float:
    return math.radians(upper - lower) * WGS84_RADIUS_M


def world_delta_m(first, second) -> float:
    return math.hypot(
        lon_delta_m(first.x, second.x),
        lat_delta_m(first.y, second.y),
    )


def world_local_m(world) -> tuple[float, float]:
    meters_per_degree = 2.0 * math.pi * WGS84_RADIUS_M / 360.0
    return world.x * meters_per_degree, world.y * meters_per_degree


def c5_local_world(x_m: float, y_m: float, z_m: float = 0.0):
    meters_per_degree = 2.0 * math.pi * WGS84_RADIUS_M / 360.0
    return hadmap_py.PositionWorld(x_m / meters_per_degree, y_m / meters_per_degree, z_m)


def road1_normalized_s(lane, connector_road: int = 101, connector_end_s: float = 2000.0):
    if lane.road_id == 1:
        return lane.s
    if lane.road_id == connector_road:
        return connector_end_s - lane.s
    raise AssertionError(f"unexpected lane road identity: road={lane.road_id}")


def lane_center_samples(path: Path, road_id: int, lane_id: int, steps: int = 2000):
    """Independent OpenDRIVE lane-center sampling for curve expectations."""
    root = ET.parse(path).getroot()
    road = next(item for item in root.findall("road") if int(item.get("id")) == road_id)
    sections = road.findall("./lanes/laneSection")
    assert len(sections) == 1
    section = sections[0]
    lane_offset_el = road.find("./lanes/laneOffset")
    lane_offset = float(lane_offset_el.get("a", "0")) if lane_offset_el is not None else 0.0
    widths = {}
    for side in ("left", "right"):
        for lane in section.findall(f"./{side}/lane"):
            width_el = lane.find("width")
            widths[int(lane.get("id"))] = float(width_el.get("a"))
    center = 0.0
    if lane_id < 0:
        cursor = lane_offset
        for lid in sorted((lid for lid in widths if lid < 0), reverse=True):
            cursor -= widths[lid] / 2.0
            if lid == lane_id:
                center = cursor
            cursor -= widths[lid] / 2.0
    else:
        cursor = lane_offset
        for lid in sorted(lid for lid in widths if lid > 0):
            cursor += widths[lid] / 2.0
            if lid == lane_id:
                center = cursor
            cursor += widths[lid] / 2.0

    geometries = road.findall("./planView/geometry")
    first = geometries[0]
    x = float(first.get("x"))
    y = float(first.get("y"))
    psi = float(first.get("hdg"))
    ref_s = 0.0
    arc = 0.0

    def lane_point(px: float, py: float, heading: float) -> tuple[float, float]:
        return px - center * math.sin(heading), py + center * math.cos(heading)

    lx, ly = lane_point(x, y, psi)
    samples = [(arc, ref_s, lx, ly, psi)]
    for geometry in geometries:
        length = float(geometry.get("length"))
        if geometry.find("line") is not None:
            k0 = k1 = 0.0
        elif geometry.find("arc") is not None:
            k0 = k1 = float(geometry.find("arc").get("curvature"))
        else:
            spiral = geometry.find("spiral")
            k0 = float(spiral.get("curvStart"))
            k1 = float(spiral.get("curvEnd"))
        ds = length / steps
        for i in range(steps):
            mid_k = k0 + (k1 - k0) * ((i + 0.5) / steps)
            mid_psi = psi + 0.5 * mid_k * ds
            x += math.cos(mid_psi) * ds
            y += math.sin(mid_psi) * ds
            psi += mid_k * ds
            ref_s += ds
            nlx, nly = lane_point(x, y, psi)
            arc += math.hypot(nlx - lx, nly - ly)
            lx, ly = nlx, nly
            samples.append((arc, ref_s, lx, ly, psi))
    return samples


def lane_center_at_arc(samples, target_arc: float):
    arcs = [item[0] for item in samples]
    index = bisect.bisect_left(arcs, target_arc)
    index = max(1, min(index, len(samples) - 1))
    before, after = samples[index - 1], samples[index]
    fraction = (target_arc - before[0]) / (after[0] - before[0])
    return tuple(before[field] + fraction * (after[field] - before[field]) for field in range(1, 5))


def lane_center_at_x(samples, target_x: float) -> tuple[float, float]:
    for first, second in zip(samples, samples[1:]):
        if (first[2] - target_x) * (second[2] - target_x) <= 0.0:
            if second[2] == first[2]:
                return target_x, first[3]
            fraction = (target_x - first[2]) / (second[2] - first[2])
            return target_x, first[3] + fraction * (second[3] - first[3])
    raise AssertionError(f"lane center never reaches x={target_x}")


def lane_center_at_ref_s(samples, target_s: float):
    ref_values = [item[1] for item in samples]
    index = bisect.bisect_left(ref_values, target_s)
    index = max(1, min(index, len(samples) - 1))
    before, after = samples[index - 1], samples[index]
    fraction = (target_s - before[1]) / (after[1] - before[1])
    return tuple(before[field] + fraction * (after[field] - before[field]) for field in range(2, 5))


def param_poly3_lane_center_samples(path: Path, road_id: int, lane_id: int, steps: int = 8000):
    """Independent normalized paramPoly3 reference plus constant-offset lane sampler."""
    root = ET.parse(path).getroot()
    road = next(item for item in root.findall("road") if int(item.get("id")) == road_id)
    sections = road.findall("./lanes/laneSection")
    assert len(sections) == 1
    widths = {}
    for side in ("left", "right"):
        for lane in sections[0].findall(f"./{side}/lane"):
            widths[int(lane.get("id"))] = float(lane.find("width").get("a"))
    center = 0.0
    if lane_id < 0:
        cursor = 0.0
        for lid in sorted((lid for lid in widths if lid < 0), reverse=True):
            cursor -= widths[lid] / 2.0
            if lid == lane_id:
                center = cursor
            cursor -= widths[lid] / 2.0
    else:
        cursor = 0.0
        for lid in sorted(lid for lid in widths if lid > 0):
            cursor += widths[lid] / 2.0
            if lid == lane_id:
                center = cursor
            cursor += widths[lid] / 2.0

    geometry = road.find("./planView/geometry")
    pp = geometry.find("paramPoly3")
    assert pp is not None
    assert pp.get("pRange", "normalized") == "normalized"
    x0, y0 = float(geometry.get("x")), float(geometry.get("y"))
    hdg0 = float(geometry.get("hdg"))
    length = float(geometry.get("length"))
    a_u, b_u, c_u, d_u = (float(pp.get(key)) for key in ("aU", "bU", "cU", "dU"))
    a_v, b_v, c_v, d_v = (float(pp.get(key)) for key in ("aV", "bV", "cV", "dV"))
    cos_h0, sin_h0 = math.cos(hdg0), math.sin(hdg0)
    raw = []
    for i in range(steps + 1):
        p = i / steps
        u = a_u + b_u * p + c_u * p**2 + d_u * p**3
        v = a_v + b_v * p + c_v * p**2 + d_v * p**3
        du = b_u + 2.0 * c_u * p + 3.0 * d_u * p**2
        dv = b_v + 2.0 * c_v * p + 3.0 * d_v * p**2
        x = x0 + u * cos_h0 - v * sin_h0
        y = y0 + u * sin_h0 + v * cos_h0
        dx = du * cos_h0 - dv * sin_h0
        dy = du * sin_h0 + dv * cos_h0
        heading = math.atan2(dy, dx)
        lane_x = x - center * math.sin(heading)
        lane_y = y + center * math.cos(heading)
        raw.append((x, y, lane_x, lane_y, heading))

    ref_arcs = [0.0]
    lane_arcs = [0.0]
    for previous, current in zip(raw, raw[1:]):
        ref_arcs.append(ref_arcs[-1] + math.hypot(current[0] - previous[0], current[1] - previous[1]))
        lane_arcs.append(lane_arcs[-1] + math.hypot(current[2] - previous[2], current[3] - previous[3]))
    ref_scale = length / ref_arcs[-1]
    return [(ref_arcs[i] * ref_scale, lane_arcs[i], raw[i][2], raw[i][3], raw[i][4]) for i in range(len(raw))]


def param_poly3_lane_at_ref_s(samples, target_s: float):
    refs = [item[0] for item in samples]
    index = bisect.bisect_left(refs, target_s)
    index = max(1, min(index, len(samples) - 1))
    before, after = samples[index - 1], samples[index]
    fraction = (target_s - before[0]) / (after[0] - before[0])
    return tuple(before[field] + fraction * (after[field] - before[field]) for field in range(1, 5))


def param_poly3_ref_s_at_lane_arc(samples, start_s: float, distance: float):
    target_lane_arc = param_poly3_lane_at_ref_s(samples, start_s)[0] + distance
    lane_arcs = [item[1] for item in samples]
    index = bisect.bisect_left(lane_arcs, target_lane_arc)
    assert 0 < index < len(samples)
    before, after = samples[index - 1], samples[index]
    fraction = (target_lane_arc - before[1]) / (after[1] - before[1])
    return before[0] + fraction * (after[0] - before[0])


def zero(value: float, tolerance: float = 1e-9) -> None:
    assert value == pytest.approx(0.0, abs=tolerance)


def world_values(position) -> tuple[float, ...]:
    world = position.world if hasattr(position, "world") else position
    return world.x, world.y, world.z, world.h, world.p, world.r


def projected_enu(path: Path):
    pyproj = pytest.importorskip("pyproj")
    root = ET.parse(path).getroot()
    geo_reference = root.findtext("./header/geoReference")
    assert geo_reference
    crs = pyproj.CRS.from_user_input(geo_reference.strip())
    return pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True)


def test_bld001_stable_abi_native_identity():
    native = hadmap_py.NATIVE_EXTENSION_PATH
    assert native.is_file()
    assert "cp311" not in native.name and "cp312" not in native.name
    assert native.name.endswith((".pyd", ".abi3.so"))

    explicit = os.environ.get("HADMAP_PY_EXTENSION")
    if not explicit:
        return
    extension = Path(explicit).resolve()
    assert native == extension
    digest = hashlib.sha256(extension.read_bytes()).hexdigest()
    expected = os.environ.get("HADMAP_PY_EXPECTED_SHA256")
    if expected:
        assert digest == expected.lower()


def test_upd001_update_h_does_not_change_world_position():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        before = copy.copy(waypoint.position)
        waypoint.update(h=0.25)
        after = waypoint.position
        assert after.world.x == pytest.approx(before.world.x, abs=1e-12)
        assert after.world.y == pytest.approx(before.world.y, abs=1e-12)
        assert after.world.z == pytest.approx(before.world.z, abs=1e-12)
        assert after.lane.offset == pytest.approx(before.lane.offset, abs=1e-12)
        assert after.lane.s == pytest.approx(before.lane.s, abs=1e-12)
        assert after.world.h == pytest.approx(before.world.h + 0.25, abs=1e-9)
        assert after.lane.orientation.h == pytest.approx(before.lane.orientation.h + 0.25, abs=1e-9)
        assert after.world.p == pytest.approx(before.world.p, abs=1e-12)
        assert after.world.r == pytest.approx(before.world.r, abs=1e-12)


def test_upd002_position_world_six_parameters_copy_and_pose_independence():
    original = hadmap_py.PositionWorld(1.0, 2.0, 3.0, 0.5, 0.2, 0.1)
    assert world_values(original) == pytest.approx((1.0, 2.0, 3.0, 0.5, 0.2, 0.1))
    copied = copy.copy(original)
    assert world_values(copied) == pytest.approx(world_values(original))

    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        before = copy.copy(waypoint.position)
        waypoint.update(p=0.2)
        assert waypoint.position.world.p == pytest.approx(before.world.p + 0.2, abs=1e-9)
        assert waypoint.position.lane.orientation.p == pytest.approx(before.lane.orientation.p + 0.2, abs=1e-9)
        assert waypoint.position.world.h == pytest.approx(before.world.h, abs=1e-9)
        assert waypoint.position.world.r == pytest.approx(before.world.r, abs=1e-9)
        waypoint.update(r=-0.1)
        assert waypoint.position.world.r == pytest.approx(before.world.r - 0.1, abs=1e-9)
        assert waypoint.position.lane.orientation.r == pytest.approx(before.lane.orientation.r - 0.1, abs=1e-9)
        assert waypoint.position.world.p == pytest.approx(before.world.p + 0.2, abs=1e-9)


def test_upd003_update_h_and_p_stay_independent():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        before = copy.copy(waypoint.position)
        waypoint.update(h=0.5, p=0.2)
        after = waypoint.position
        assert after.world.x == pytest.approx(before.world.x, abs=1e-12)
        assert after.world.h == pytest.approx(before.world.h + 0.5, abs=1e-9)
        assert after.world.p == pytest.approx(before.world.p + 0.2, abs=1e-9)
        assert after.lane.orientation.h == pytest.approx(before.lane.orientation.h + 0.5, abs=1e-9)
        assert after.lane.orientation.p == pytest.approx(before.lane.orientation.p + 0.2, abs=1e-9)


def test_upd004_no_map_update_fields_remain_independent():
    def fresh():
        return hadmap_py.Waypoint(
            position=hadmap_py.Position(
                world=hadmap_py.PositionWorld(1.0, 2.0, 3.0, 0.1, 0.2, 0.3),
                lane=hadmap_py.PositionLane(1, -2, 0.4, 5.0, hadmap_py.Orientation(0.1, 0.2, 0.3)),
            )
        )

    waypoint = fresh()
    waypoint.update(x=1.0)
    assert waypoint.position.world.x == pytest.approx(2.0)
    assert waypoint.position.lane.s == pytest.approx(5.0)

    waypoint = fresh()
    waypoint.update(s=10.0)
    assert waypoint.position.lane.s == pytest.approx(15.0)
    assert waypoint.position.world.x == pytest.approx(1.0)

    waypoint = fresh()
    waypoint.update(offset=0.5)
    assert waypoint.position.lane.offset == pytest.approx(0.9)
    assert waypoint.position.world.y == pytest.approx(2.0)

    waypoint = fresh()
    waypoint.update(h=0.25)
    assert waypoint.position.world.h == pytest.approx(0.35)
    assert waypoint.position.lane.orientation.h == pytest.approx(0.35)
    assert waypoint.position.world.x == pytest.approx(1.0)
    assert waypoint.position.lane.s == pytest.approx(5.0)


def test_upd005_mapper_sequence_on_real_map_links_coordinates():
    with loaded_map(CROSSROAD) as mapper:
        position = hadmap_py.Position(
            lane=hadmap_py.PositionLane(1, -2, 0.0, 1500.0, hadmap_py.Orientation(0.05, 0.02, -0.01))
        )
        waypoint = hadmap_py.Waypoint(map=mapper, position=position)
        returned = waypoint.update(offset=0.5, h=0.1)
        assert returned is waypoint
        assert waypoint.position.lane.offset == pytest.approx(0.5)
        assert waypoint.position.lane.s == pytest.approx(1500.0)
        assert waypoint.position.lane.orientation.h == pytest.approx(0.15)

        expected_world = mapper.get_waypoint(1, -2, 0.5, 1500.0).position.world
        assert waypoint.position.world.x == pytest.approx(expected_world.x, abs=1e-12)
        assert waypoint.position.world.y == pytest.approx(expected_world.y, abs=1e-12)
        assert wrap(waypoint.position.world.h) == pytest.approx(0.15, abs=1e-9)
        assert waypoint.position.world.p == pytest.approx(0.02, abs=1e-9)
        assert waypoint.position.world.r == pytest.approx(-0.01, abs=1e-9)


def test_upd006_update_is_additive_and_recomputes_after_each_edit():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        waypoint.update(h=0.1)
        waypoint.update(h=0.15)
        waypoint.update(offset=0.2)
        waypoint.update(offset=0.3)
        assert waypoint.position.lane.orientation.h == pytest.approx(0.25)
        assert waypoint.position.lane.offset == pytest.approx(0.5)
        expected_world = mapper.get_waypoint(1, -2, 0.5, 1500.0).position.world
        assert waypoint.position.world.x == pytest.approx(expected_world.x, abs=1e-12)
        assert waypoint.position.world.y == pytest.approx(expected_world.y, abs=1e-12)
        assert wrap(waypoint.position.world.h) == pytest.approx(0.25)


def test_map_update_world_delta_inverse_projects_small_lane_move():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        dx = math.degrees(1.0 / WGS84_RADIUS_M)
        dy = math.degrees(0.5 / WGS84_RADIUS_M)
        waypoint.update(x=dx)
        assert waypoint.position.lane.s == pytest.approx(1501.0, abs=0.05)
        assert waypoint.position.lane.offset == pytest.approx(0.0, abs=0.01)
        waypoint.update(y=dy)
        assert waypoint.position.lane.s == pytest.approx(1501.0, abs=0.05)
        assert waypoint.position.lane.offset == pytest.approx(0.5, abs=0.02)


def test_map_update_rejects_simultaneous_lane_and_world_coordinate_edits():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        before = copy.copy(waypoint.position)
        with pytest.raises(ValueError, match="both lane and world"):
            waypoint.update(s=1.0, x=1e-7)
        assert waypoint.position.lane.s == pytest.approx(before.lane.s, abs=1e-12)
        assert waypoint.position.lane.offset == pytest.approx(before.lane.offset, abs=1e-12)
        assert waypoint.position.world.x == pytest.approx(before.world.x, abs=1e-12)
        assert waypoint.position.world.y == pytest.approx(before.world.y, abs=1e-12)
        with pytest.raises(ValueError, match="both lane and world"):
            waypoint.update(offset=0.1, y=1e-7)
        assert waypoint.position.lane.s == pytest.approx(before.lane.s, abs=1e-12)
        assert waypoint.position.lane.offset == pytest.approx(before.lane.offset, abs=1e-12)
        assert waypoint.position.world.x == pytest.approx(before.world.x, abs=1e-12)
        assert waypoint.position.world.y == pytest.approx(before.world.y, abs=1e-12)


def test_constructing_with_both_positions_preserves_inputs_and_update_uses_edited_side():
    with loaded_map(CROSSROAD) as mapper:
        world = hadmap_py.PositionWorld(
            math.degrees(1450.0 / WGS84_RADIUS_M),
            math.degrees(-4.95 / WGS84_RADIUS_M),
            0.0,
            0.42,
            0.12,
            -0.07,
        )
        lane = hadmap_py.PositionLane(1, -2, 0.3, 1450.0, hadmap_py.Orientation(0.2, 0.1, -0.05))
        waypoint = hadmap_py.Waypoint(mapper, hadmap_py.Position(world, lane))
        assert waypoint.position.world.x == pytest.approx(world.x, abs=1e-12)
        assert waypoint.position.world.h == pytest.approx(0.42, abs=1e-12)
        assert waypoint.position.lane.s == pytest.approx(1450.0, abs=1e-12)
        assert waypoint.position.lane.orientation.h == pytest.approx(0.2, abs=1e-12)

        waypoint.update(s=50.0)
        expected = mapper.get_waypoint(1, -2, 0.3, 1500.0).position.world
        assert waypoint.position.world.x == pytest.approx(expected.x, abs=1e-12)
        assert waypoint.position.world.y == pytest.approx(expected.y, abs=1e-12)
        assert wrap(waypoint.position.world.h) == pytest.approx(0.2)
        assert waypoint.position.world.p == pytest.approx(0.1)
        assert waypoint.position.world.r == pytest.approx(-0.05)

        other = hadmap_py.Waypoint(mapper, hadmap_py.Position(world, lane))
        other.update(x=math.degrees(0.5 / WGS84_RADIUS_M))
        assert other.position.lane.s == pytest.approx(1450.5, abs=0.05)
        assert wrap(other.position.lane.orientation.h) == pytest.approx(0.42, abs=0.01)
        assert other.position.lane.orientation.p == pytest.approx(0.12, abs=1e-9)
        assert other.position.lane.orientation.r == pytest.approx(-0.07, abs=1e-9)


def test_position_field_assignment_marks_present():
    orientation_only = hadmap_py.PositionLane()
    orientation_only.orientation.h = 0.3
    assert not orientation_only.is_zero()

    with loaded_map(CROSSROAD) as mapper:
        lane = hadmap_py.PositionLane()
        lane.road_id = 1
        lane.lane_id = -2
        lane.s = 1500.0
        assert not lane.is_zero()

        lane_waypoint = hadmap_py.Waypoint(mapper, hadmap_py.Position(lane=lane)).position
        expected = mapper.get_waypoint(1, -2, 0.0, 1500.0).position.world
        assert lane_waypoint.world.x == pytest.approx(expected.x, abs=1e-12)
        assert lane_waypoint.world.y == pytest.approx(expected.y, abs=1e-12)

        world = hadmap_py.PositionWorld()
        world.x = expected.x
        world.y = expected.y
        world.z = expected.z
        assert not world.is_zero()

        world_waypoint = hadmap_py.Waypoint(mapper, hadmap_py.Position(world=world)).position
        assert world_waypoint.lane.road_id == 1
        assert world_waypoint.lane.lane_id == -2
        assert world_waypoint.lane.s == pytest.approx(1500.0, abs=0.05)


def test_pos001_negative_lane_moves_in_increasing_reference_s():
    with loaded_map(CROSSROAD) as mapper:
        first = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        second = first.next(300.0, "T")
        assert second.position.lane.road_id == 1
        assert second.position.lane.lane_id == -2
        assert second.position.lane.s == pytest.approx(1800.0, abs=1e-5)
        assert second.position.lane.offset == pytest.approx(0.0)
        assert lon_delta_m(first.position.world.x, second.position.world.x) == pytest.approx(300.0, abs=0.05)
        assert wrap(second.position.world.h) == pytest.approx(0.0, abs=0.01)
        zero(second.position.world.p)
        zero(second.position.world.r)


def test_pos002_positive_lane_moves_in_decreasing_reference_s():
    with loaded_map(CROSSROAD) as mapper:
        first = mapper.get_waypoint(1, 1, 0.0, 1500.0)
        second = first.next(300.0, "T")
        assert second.position.lane.road_id == 1
        assert second.position.lane.lane_id == 1
        assert second.position.lane.s == pytest.approx(1200.0, abs=1e-5)
        assert second.position.lane.offset == pytest.approx(0.0)
        assert lon_delta_m(first.position.world.x, second.position.world.x) == pytest.approx(-300.0, abs=0.05)
        assert wrap(second.position.world.h - math.pi) == pytest.approx(0.0, abs=0.01)


def test_pos003_positive_and_negative_lanes_share_reference_station_and_lateral_geometry():
    with loaded_map(CROSSROAD) as mapper:
        negative = mapper.get_waypoint(1, -2, 0.0, 1500.0).position.world
        positive = mapper.get_waypoint(1, 1, 0.0, 1500.0).position.world
        assert lon_delta_m(negative.x, positive.x) == pytest.approx(0.0, abs=0.05)
        assert lat_delta_m(negative.y, positive.y) == pytest.approx(7.0, abs=0.05)
        assert negative.y < 0.0 < positive.y


def test_pos004_update_offset_and_heading_keeps_dual_coordinates_consistent():
    with loaded_map(CROSSROAD) as mapper:
        origin = copy.copy(mapper.get_waypoint(1, -2, 0.0, 0.0).position.world)
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        waypoint.update(offset=0.5, h=0.1)
        assert lon_delta_m(origin.x, waypoint.position.world.x) == pytest.approx(1500.0, abs=0.05)
        assert lat_delta_m(0.0, waypoint.position.world.y) == pytest.approx(-4.75, abs=0.05)
        assert wrap(waypoint.position.world.h) == pytest.approx(0.1, abs=1e-9)
        assert waypoint.position.lane.orientation.h == pytest.approx(0.1, abs=1e-9)
        assert waypoint.position.lane.offset == pytest.approx(0.5)
        assert waypoint.position.lane.s == pytest.approx(1500.0)


def test_pos005_lane_positions_at_road_origin_are_valid_and_movable():
    with loaded_map(CROSSROAD) as mapper:
        for start_s in (0.0, 0.01):
            start = mapper.get_waypoint(1, -1, 0.0, start_s)
            assert start.position.lane.s == pytest.approx(start_s)
            moved = start.next(50.0, "T")
            assert moved.position.lane.s == pytest.approx(start_s + 50.0, abs=1e-5)
            assert world_delta_m(start.position.world, moved.position.world) == pytest.approx(50.0, abs=0.05)


def test_lane_offset_positive_is_left_of_each_lane_travel_direction():
    with loaded_map(CROSSROAD) as mapper:
        negative_center = copy.copy(mapper.get_waypoint(1, -2, 0.0, 1500.0).position.world)
        negative_offset = copy.copy(mapper.get_waypoint(1, -2, 0.5, 1500.0).position.world)
        assert lat_delta_m(negative_center.y, negative_offset.y) == pytest.approx(0.5, abs=0.02)

        positive_center = copy.copy(mapper.get_waypoint(1, 1, 0.0, 1500.0).position.world)
        positive_offset = copy.copy(mapper.get_waypoint(1, 1, 0.5, 1500.0).position.world)
        assert lat_delta_m(positive_center.y, positive_offset.y) == pytest.approx(-0.5, abs=0.02)


def test_pos006_near_zero_world_only_and_exact_zero_with_both_coordinates():
    with loaded_map(UTM_NEAR_ORIGIN) as mapper:
        pyproj = pytest.importorskip("pyproj")
        transformer = projected_enu(UTM_NEAR_ORIGIN)
        inverse = pyproj.Transformer.from_crs(transformer.target_crs, "EPSG:4326", always_xy=True)
        lon, lat = inverse.transform(166021.4431, -1.75)
        assert abs(lon) < 0.01
        assert abs(lat) < 0.01

        world_waypoint = hadmap_py.Waypoint(mapper, hadmap_py.Position(world=hadmap_py.PositionWorld(lon, lat, 0.0)))
        assert world_waypoint.position.world.x == pytest.approx(lon, abs=1e-9)
        assert world_waypoint.position.lane.road_id == 1
        assert world_waypoint.position.lane.lane_id == -1
        assert world_waypoint.position.lane.s == pytest.approx(0.0, abs=0.05)
        moved = world_waypoint.next(10.0, "T")
        easting, northing = transformer.transform(moved.position.world.x, moved.position.world.y)
        assert math.hypot(easting - 166021.4431, northing + 1.75) == pytest.approx(10.0, abs=0.05)

        explicit = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                hadmap_py.PositionWorld(0.0, 0.0, 0.0),
                hadmap_py.PositionLane(1, -1, 1.75, 0.0),
            ),
        )
        assert explicit.position.lane.road_id == 1
        assert explicit.position.lane.s == pytest.approx(0.0)
        explicit_moved = explicit.next(50.0, "T")
        start_lon, start_lat = inverse.transform(166021.4431, 0.0)
        geod = pyproj.Geod(ellps="WGS84")
        _, _, distance_m = geod.inv(
            start_lon,
            start_lat,
            explicit_moved.position.world.x,
            explicit_moved.position.world.y,
        )
        assert distance_m == pytest.approx(50.0, abs=0.05)


def test_new001_next_after_offset_and_heading_update_preserves_lane_offset_and_heading():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        waypoint.update(offset=0.5, h=0.1)
        moved = waypoint.next(100.0, "T")
        assert moved.position.lane.s == pytest.approx(1600.0, abs=1e-5)
        assert moved.position.lane.offset == pytest.approx(0.5)
        assert moved.position.lane.orientation.h == pytest.approx(0.1, abs=1e-9)
        assert wrap(moved.position.world.h) == pytest.approx(0.1, abs=1e-9)


def test_mapmanager_next_then_lane_delta_update_keeps_real_map_coordinates():
    with loaded_map(CROSSROAD) as mapper:
        reference = mapper.get_waypoint(1, -2, 0.0, 1500.0)
        relative = reference.next(distance=100.0, direction="T")
        returned = relative.update(lane_id=3, offset=0.4, h=0.2)
        assert returned is relative
        assert relative.position.lane.road_id == 1
        assert relative.position.lane.lane_id == 1
        assert relative.position.lane.s == pytest.approx(1600.0, abs=1e-5)
        assert relative.position.lane.offset == pytest.approx(0.4)
        assert relative.position.lane.orientation.h == pytest.approx(0.2)

        expected = copy.copy(mapper.get_waypoint(1, 1, 0.4, 1600.0).position.world)
        assert relative.position.world.x == pytest.approx(expected.x, abs=1e-12)
        assert relative.position.world.y == pytest.approx(expected.y, abs=1e-12)
        assert wrap(relative.position.world.h - (math.pi + 0.2)) == pytest.approx(0.0, abs=1e-9)

        moved_again = relative.next(distance=50.0, direction="T")
        assert moved_again.position.lane.lane_id == 1
        assert moved_again.position.lane.s == pytest.approx(1550.0, abs=1e-5)
        assert moved_again.position.lane.offset == pytest.approx(0.4)
        assert moved_again.position.lane.orientation.h == pytest.approx(0.2)


def test_new002_multisection_move_crosses_boundary_in_both_directions():
    with loaded_map(MULTISECTION) as mapper:
        negative = mapper.get_waypoint(1, -1, 0.2, 40.0)
        negative_moved = negative.next(20.0, "T")
        assert negative_moved.position.lane.s == pytest.approx(60.0, abs=1e-5)
        assert negative_moved.position.lane.offset == pytest.approx(0.2)
        assert world_delta_m(negative.position.world, negative_moved.position.world) == pytest.approx(20.0, abs=0.05)

        positive = mapper.get_waypoint(1, 1, 0.2, 60.0)
        positive_moved = positive.next(20.0, "T")
        assert positive_moved.position.lane.s == pytest.approx(40.0, abs=1e-5)
        assert positive_moved.position.lane.offset == pytest.approx(0.2)
        assert world_delta_m(positive.position.world, positive_moved.position.world) == pytest.approx(20.0, abs=0.05)


def test_new003_multisection_boundary_has_no_position_jump():
    with loaded_map(MULTISECTION) as mapper:
        before = mapper.get_waypoint(1, -1, 0.0, 50.0 - 1e-7).position.world
        at = mapper.get_waypoint(1, -1, 0.0, 50.0).position.world
        after = mapper.get_waypoint(1, -1, 0.0, 50.0 + 1e-7).position.world
        assert world_delta_m(before, at) <= 1e-4
        assert world_delta_m(at, after) <= 1e-4
        roundtrip = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(world=hadmap_py.PositionWorld(at.x, at.y, at.z, at.h, at.p, at.r)),
        )
        assert roundtrip.position.lane.s == pytest.approx(50.0, abs=1e-5)


@pytest.mark.parametrize("lane_id,center_t,heading", [(-2, -5.25, 0.0), (1, 1.75, math.pi)])
@pytest.mark.parametrize("s", [25.0, 50.0, 75.0, 100.0])
def test_utm_multisection_explicit_projection_and_roundtrip(lane_id, center_t, heading, s):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    transformer = projected_enu(OBJECT_METADATA)
    with loaded_map(OBJECT_METADATA) as mapper:
        waypoint = mapper.get_waypoint(10, lane_id, 0.0, s)
        easting, northing = transformer.transform(waypoint.position.world.x, waypoint.position.world.y)
        assert easting == pytest.approx(s, abs=0.05)
        assert northing == pytest.approx(center_t, abs=0.05)
        assert waypoint.position.lane.road_id == 10
        assert waypoint.position.lane.lane_id == lane_id
        assert waypoint.position.lane.s == pytest.approx(s, abs=1e-5)
        assert wrap(waypoint.position.world.h - heading) == pytest.approx(0.0, abs=0.02)
        zero(waypoint.position.world.p)
        zero(waypoint.position.world.r)

        roundtrip = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                world=hadmap_py.PositionWorld(
                    waypoint.position.world.x,
                    waypoint.position.world.y,
                    waypoint.position.world.z,
                    waypoint.position.world.h,
                    waypoint.position.world.p,
                    waypoint.position.world.r,
                )
            ),
        )
        assert roundtrip.position.lane.road_id == 10
        assert roundtrip.position.lane.lane_id == lane_id
        assert roundtrip.position.lane.s == pytest.approx(s, abs=0.05)
        assert roundtrip.position.lane.offset == pytest.approx(0.0, abs=0.05)


def test_utm_next_uses_projected_plane_distance_and_nominal_station():
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    transformer = projected_enu(OBJECT_METADATA)

    with loaded_map(OBJECT_METADATA) as mapper:
        start = mapper.get_waypoint(10, -1, 0.0, 40.0)
        moved = start.next(20.0, "T")
        start_e, start_n = transformer.transform(start.position.world.x, start.position.world.y)
        end_e, end_n = transformer.transform(moved.position.world.x, moved.position.world.y)
        assert moved.position.lane.road_id == 10
        assert moved.position.lane.lane_id == -1
        assert start_e == pytest.approx(40.0, abs=0.05)
        assert start_n == pytest.approx(-1.75, abs=0.05)
        assert end_e == pytest.approx(60.0, abs=0.05)
        assert end_n == pytest.approx(-1.75, abs=0.05)
        assert math.hypot(end_e - start_e, end_n - start_n) == pytest.approx(20.0, abs=0.05)
        assert moved.position.lane.s == pytest.approx(60.0, abs=0.05)
        assert wrap(moved.position.world.h) == pytest.approx(0.0, abs=0.01)


@pytest.mark.parametrize(
    "lane_id,start_s,distance,expected_s,expected_heading",
    [
        (-2, 40.0, 20.0, 60.0, 0.0),
        (1, 40.0, 20.0, 20.0, math.pi),
        (-1, 45.0, 10.0, 55.0, 0.0),
        (-1, 60.0, -20.0, 40.0, 0.0),
        (1, 20.0, -20.0, 40.0, math.pi),
    ],
)
def test_f21_utm_next_uses_crs_plane_for_both_lane_signs_and_sections(
    lane_id, start_s, distance, expected_s, expected_heading
):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    transformer = projected_enu(OBJECT_METADATA)
    with loaded_map(OBJECT_METADATA) as mapper:
        start = mapper.get_waypoint(10, lane_id, 0.0, start_s)
        moved = start.next(distance, "T")
        assert moved.position.lane.road_id == 10
        assert moved.position.lane.lane_id == lane_id
        assert moved.position.lane.s == pytest.approx(expected_s, abs=0.05)
        start_e, start_n = transformer.transform(start.position.world.x, start.position.world.y)
        end_e, end_n = transformer.transform(moved.position.world.x, moved.position.world.y)
        assert start_e == pytest.approx(start_s, abs=0.05)
        assert end_e == pytest.approx(expected_s, abs=0.05)
        assert math.hypot(end_e - start_e, end_n - start_n) == pytest.approx(abs(distance), abs=0.05)
        assert wrap(moved.position.world.h - expected_heading) == pytest.approx(0.0, abs=0.01)


@pytest.mark.parametrize("lane_id", [-2, 1])
@pytest.mark.parametrize("s", [25.0, 75.0])
def test_f21_utm_world_roundtrip_uses_projected_station(lane_id, s):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    with loaded_map(OBJECT_METADATA) as mapper:
        waypoint = mapper.get_waypoint(10, lane_id, 0.0, s)
        world_only = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                world=hadmap_py.PositionWorld(
                    waypoint.position.world.x,
                    waypoint.position.world.y,
                    waypoint.position.world.z,
                    waypoint.position.world.h,
                    waypoint.position.world.p,
                    waypoint.position.world.r,
                )
            ),
        )
        assert world_only.position.lane.road_id == 10
        assert world_only.position.lane.lane_id == lane_id
        assert world_only.position.lane.s == pytest.approx(s, abs=0.05)
        assert world_only.position.lane.offset == pytest.approx(0.0, abs=0.05)


def test_f21_utm_connector_next_uses_crs_planar_distance():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    transformer = projected_enu(CIRCLE_CROSS)
    samples = param_poly3_lane_center_samples(CIRCLE_CROSS, 1016, -1)
    start_s = 20.0
    forward_s = param_poly3_ref_s_at_lane_arc(samples, start_s, 30.0)
    backward_s = param_poly3_ref_s_at_lane_arc(samples, start_s, -15.0)
    start_expected = param_poly3_lane_at_ref_s(samples, start_s)
    forward_expected = param_poly3_lane_at_ref_s(samples, forward_s)
    backward_expected = param_poly3_lane_at_ref_s(samples, backward_s)

    with loaded_map(CIRCLE_CROSS) as mapper:
        start = mapper.get_waypoint(1016, -1, 0.0, start_s)
        moved = start.next(30.0, "T")
        assert moved.position.lane.road_id == 1016
        assert moved.position.lane.lane_id == -1
        assert moved.position.lane.s == pytest.approx(forward_s, abs=0.05)
        start_e, start_n = transformer.transform(start.position.world.x, start.position.world.y)
        end_e, end_n = transformer.transform(moved.position.world.x, moved.position.world.y)
        assert start_e == pytest.approx(start_expected[1], abs=0.05)
        assert start_n == pytest.approx(start_expected[2], abs=0.05)
        assert end_e == pytest.approx(forward_expected[1], abs=0.05)
        assert end_n == pytest.approx(forward_expected[2], abs=0.05)

        backwards = start.next(-15.0, "T")
        assert backwards.position.lane.road_id == 1016
        assert backwards.position.lane.lane_id == -1
        assert backwards.position.lane.s == pytest.approx(backward_s, abs=0.05)
        back_e, back_n = transformer.transform(backwards.position.world.x, backwards.position.world.y)
        assert back_e == pytest.approx(backward_expected[1], abs=0.05)
        assert back_n == pytest.approx(backward_expected[2], abs=0.05)


@pytest.mark.parametrize(
    "lane_id,start_s,direction_sign,center_offset",
    [(-1, 20.0, 1.0, -1.75), (1, 80.0, -1.0, 1.75)],
)
def test_nogeo_curved_ordinary_lane_uses_center_arc_distance(lane_id, start_s, direction_sign, center_offset):
    curvature = 0.01
    distance = 20.0
    expected_s = start_s + direction_sign * distance / (1.0 - curvature * center_offset)

    with loaded_map(CURVED_NO_GEO) as mapper:
        start = mapper.get_waypoint(1, lane_id, 0.0, start_s)
        moved = start.next(distance, "T")
        assert moved.position.lane.s == pytest.approx(expected_s, abs=0.03)
        assert world_delta_m(start.position.world, moved.position.world) == pytest.approx(distance, abs=0.05)

        roundtrip = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                world=hadmap_py.PositionWorld(
                    moved.position.world.x,
                    moved.position.world.y,
                    moved.position.world.z,
                    moved.position.world.h,
                    moved.position.world.p,
                    moved.position.world.r,
                )
            ),
        ).position
        assert roundtrip.lane.road_id == 1
        assert roundtrip.lane.lane_id == lane_id
        assert roundtrip.lane.s == pytest.approx(expected_s, abs=0.05)


def test_f22_circle_cross_connector_uses_true_lane_arc_for_long_motion():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    transformer = projected_enu(CIRCLE_CROSS)
    samples = param_poly3_lane_center_samples(CIRCLE_CROSS, 1016, -1)
    cases = [
        (20.0, 60.0),
        (70.0, -60.0),
    ]
    with loaded_map(CIRCLE_CROSS) as mapper:
        for start_s, distance in cases:
            expected_s = param_poly3_ref_s_at_lane_arc(samples, start_s, distance)
            expected = param_poly3_lane_at_ref_s(samples, expected_s)
            start = mapper.get_waypoint(1016, -1, 0.0, start_s)
            moved = start.next(distance, "T")
            assert moved.position.lane.road_id == 1016
            assert moved.position.lane.lane_id == -1
            assert moved.position.lane.s == pytest.approx(expected_s, abs=0.05)
            easting, northing = transformer.transform(moved.position.world.x, moved.position.world.y)
            assert easting == pytest.approx(expected[1], abs=0.05)
            assert northing == pytest.approx(expected[2], abs=0.05)


def test_f22_circle_cross_connector_exit_uses_true_lane_arc_budget():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    samples = param_poly3_lane_center_samples(CIRCLE_CROSS, 1016, -1)
    start_s = 70.0
    start_arc = param_poly3_lane_at_ref_s(samples, start_s)[0]
    remaining_lane_arc = 30.0 - (samples[-1][1] - start_arc)
    # Road 301 is a right-hand arc (-0.005 1/m); lane -1 center is 2.25 m
    # to the right, so ds_ref = ds_lane / (1 - c * kappa) = ds_lane / 0.98875.
    expected_exit_s = remaining_lane_arc / 0.98875
    assert remaining_lane_arc == pytest.approx(15.938649, abs=0.01)
    assert expected_exit_s == pytest.approx(16.120000, abs=0.01)
    with loaded_map(CIRCLE_CROSS) as mapper:
        exited = mapper.get_waypoint(1016, -1, 0.0, start_s).next(30.0, "T")
        assert exited.position.lane.road_id == 301
        assert exited.position.lane.lane_id == -1
        assert exited.position.lane.s == pytest.approx(expected_exit_s, abs=0.05)


def test_f22_true_unreliable_connector_crossing_raises_before_consuming_distance():
    with loaded_map(MISSING_WIDTH_CONNECTOR) as mapper:
        start = mapper.get_waypoint(1, -1, 0.0, 60.0)
        with pytest.raises(RuntimeError) as error:
            # 40 m to the road end, then 50 m would cross the unreliable 40 m link.
            start.next(90.0, "T")
        message = str(error.value).lower()
        assert "cannot advance" in message
        assert "width" in message or "unreliable" in message
        assert "topology traversal did not converge" not in message


def test_f21_invalid_georeference_raises_actionable_runtime_error(tmp_path):
    if not UTM_NEAR_ORIGIN.is_file():
        pytest.skip(f"fixture unavailable: {UTM_NEAR_ORIGIN}")
    text = UTM_NEAR_ORIGIN.read_text(encoding="utf-8")
    geo_reference = "+proj=utm +zone=31 +ellps=WGS84 +datum=WGS84 +units=m +no_defs"
    assert geo_reference in text
    broken = tmp_path / "invalid_georeference.xodr"
    broken.write_text(text.replace(geo_reference, "+proj=not_a_projection", 1), encoding="utf-8")
    mapper = hadmap_py.Map()
    try:
        assert mapper.load(str(broken))
        with pytest.raises(RuntimeError) as error:
            mapper.get_waypoint(1, -1, 0.0, 20.0)
        message = str(error.value).lower()
        assert "proj" in message
        assert "georeference" in message
    finally:
        mapper.release()


def test_new004_straight_junction_path_uses_actual_topology_and_continues():
    with loaded_map(CROSSROAD) as mapper:
        start = mapper.get_waypoint(1, -2, 0.0, 1985.0)
        connector = start.next(40.0, "T")
        assert connector.position.lane.road_id == 102
        assert connector.position.lane.lane_id == -2
        assert connector.position.lane.s == pytest.approx(25.0, abs=0.05)
        assert lon_delta_m(start.position.world.x, connector.position.world.x) == pytest.approx(40.0, abs=0.1)
        assert lat_delta_m(start.position.world.y, connector.position.world.y) == pytest.approx(0.0, abs=0.05)
        assert world_delta_m(start.position.world, connector.position.world) == pytest.approx(40.0, abs=0.1)

        exit_lane = connector.next(30.0, "T")
        assert exit_lane.position.lane.road_id == 4
        assert exit_lane.position.lane.lane_id == -2
        assert exit_lane.position.lane.s == pytest.approx(15.0, abs=0.05)
        assert lon_delta_m(connector.position.world.x, exit_lane.position.world.x) == pytest.approx(30.0, abs=0.1)
        assert lat_delta_m(connector.position.world.y, exit_lane.position.world.y) == pytest.approx(0.0, abs=0.05)
        assert world_delta_m(connector.position.world, exit_lane.position.world) == pytest.approx(30.0, abs=0.1)
        assert wrap(exit_lane.position.world.h) == pytest.approx(0.0, abs=0.02)


def test_new005_unreachable_next_raises_actionable_runtime_error():
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(2, -2, 0.0, 399.0)
        with pytest.raises(RuntimeError) as error:
            waypoint.next(50.0, "T")
        message = str(error.value)
        assert "Cannot advance" in message
        assert "Neither world nor lane is in the position" not in message


def test_f1_negative_distance_straight_lanes_keep_travel_heading():
    with loaded_map(CROSSROAD) as mapper:
        negative = mapper.get_waypoint(1, -1, 0.0, 40.0)
        negative_back = negative.next(-20.0, "T")
        assert negative_back.position.lane.road_id == 1
        assert negative_back.position.lane.lane_id == -1
        assert negative_back.position.lane.s == pytest.approx(20.0, abs=1e-5)
        assert world_delta_m(negative.position.world, negative_back.position.world) == pytest.approx(20.0, abs=0.05)
        assert wrap(negative_back.position.world.h) == pytest.approx(0.0, abs=0.01)

        positive = mapper.get_waypoint(1, 1, 0.0, 1500.0)
        positive_back = positive.next(-300.0, "T")
        assert positive_back.position.lane.lane_id == 1
        assert positive_back.position.lane.s == pytest.approx(1800.0, abs=1e-5)
        assert world_delta_m(positive.position.world, positive_back.position.world) == pytest.approx(300.0, abs=0.05)
        assert wrap(positive_back.position.world.h - math.pi) == pytest.approx(0.0, abs=0.01)


def test_f1_negative_distance_unreachable_raises_runtime_error():
    with loaded_map(CROSSROAD) as mapper:
        start = mapper.get_waypoint(1, -1, 0.0, 10.0)
        with pytest.raises(RuntimeError) as error:
            start.next(-20.0, "T")
        message = str(error.value)
        assert "Cannot advance" in message
        assert "negative distance is not supported" not in message


def test_f1_negative_distance_multisection_crosses_boundary_for_both_lane_signs():
    with loaded_map(MULTISECTION) as mapper:
        negative = mapper.get_waypoint(1, -1, 0.0, 60.0)
        negative_back = negative.next(-20.0, "T")
        assert negative_back.position.lane.s == pytest.approx(40.0, abs=1e-5)
        assert world_delta_m(negative.position.world, negative_back.position.world) == pytest.approx(20.0, abs=0.05)

        positive = mapper.get_waypoint(1, 1, 0.0, 40.0)
        positive_back = positive.next(-20.0, "T")
        assert positive_back.position.lane.s == pytest.approx(60.0, abs=1e-5)
        assert world_delta_m(positive.position.world, positive_back.position.world) == pytest.approx(20.0, abs=0.05)
        assert wrap(positive_back.position.world.h - math.pi) == pytest.approx(0.0, abs=0.01)


def test_f1_negative_distance_backward_through_junction_uses_forward_link_label():
    left_samples = lane_center_samples(CROSSROAD, 101, -2)
    left_total = left_samples[-1][0]
    left_expected = lane_center_at_arc(left_samples, left_total - 19.0)
    straight_samples = lane_center_samples(CROSSROAD, 103, -2)
    straight_expected = lane_center_at_arc(straight_samples, 21.0)

    with loaded_map(CROSSROAD) as mapper:
        start = mapper.get_waypoint(3, -2, 0.0, 1.0)
        left = start.next(-20.0, "L")
        assert left.position.lane.road_id == 101
        assert left.position.lane.lane_id == -2
        assert left.position.lane.s == pytest.approx(left_expected[0], abs=0.05)
        left_x, left_y = world_local_m(left.position.world)
        assert left_x == pytest.approx(left_expected[1], abs=0.05)
        assert left_y == pytest.approx(left_expected[2], abs=0.05)
        assert wrap(left.position.world.h - left_expected[3]) == pytest.approx(0.0, abs=0.02)

        straight = start.next(-20.0, "T")
        assert straight.position.lane.road_id == 103
        assert straight.position.lane.lane_id == -2
        assert straight.position.lane.s == pytest.approx(straight_expected[0], abs=0.05)
        straight_x, straight_y = world_local_m(straight.position.world)
        assert straight_x == pytest.approx(straight_expected[1], abs=0.05)
        assert straight_y == pytest.approx(straight_expected[2], abs=0.05)
        assert wrap(straight.position.world.h - straight_expected[3]) == pytest.approx(0.0, abs=0.02)


@pytest.mark.parametrize(
    "direction, expected_road",
    [("T", 102), ("L", 100), ("R", 101)],
)
def test_f1_negative_distance_from_road1_uses_selected_forward_link_label(direction, expected_road):
    with loaded_map(CROSSROAD) as mapper:
        start = mapper.get_waypoint(1, 1, 0.0, 1985.0)
        moved = start.next(-20.0, direction)
        assert moved.position.lane.road_id == expected_road
        assert moved.position.lane.lane_id == 1
        # 15 m to s=2000 followed by 5 m backward into the selected predecessor link.
        assert moved.position.lane.s == pytest.approx(5.0, abs=0.5)
        assert wrap(moved.position.world.h - math.pi) == pytest.approx(0.0, abs=0.25)


def test_f2_curved_connector_returns_original_lane_s_and_world():
    samples = lane_center_samples(CROSSROAD, 101, -2)
    expected = lane_center_at_arc(samples, 25.0)
    with loaded_map(CROSSROAD) as mapper:
        moved = mapper.get_waypoint(1, -2, 0.0, 1985.0).next(40.0, "L")
        assert moved.position.lane.road_id == 101
        assert moved.position.lane.lane_id == -2
        assert moved.position.lane.offset == pytest.approx(0.0, abs=0.05)
        assert moved.position.lane.s == pytest.approx(expected[0], abs=0.05)
        moved_x, moved_y = world_local_m(moved.position.world)
        assert moved_x == pytest.approx(expected[1], abs=0.05)
        assert moved_y == pytest.approx(expected[2], abs=0.05)
        assert wrap(moved.position.world.h - expected[3]) == pytest.approx(0.0, abs=0.02)


def test_f2_curved_connector_world_only_roundtrip_and_continue():
    meters_per_degree = 2.0 * math.pi * WGS84_RADIUS_M / 360.0
    samples = lane_center_samples(CROSSROAD, 101, -2)
    target = lane_center_at_arc(samples, 10.0)
    inside = lane_center_at_arc(samples, 20.0)
    exit_expected = lane_center_at_arc(lane_center_samples(CROSSROAD, 3, -2), 3.548020660)

    with loaded_map(CROSSROAD) as mapper:
        world_only = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                world=hadmap_py.PositionWorld(
                    target[1] / meters_per_degree,
                    target[2] / meters_per_degree,
                    0.0,
                    target[3],
                    0.0,
                    0.0,
                )
            ),
        )
        assert world_only.position.lane.road_id == 101
        assert world_only.position.lane.lane_id == -2
        assert world_only.position.lane.s == pytest.approx(target[0], abs=0.05)
        assert world_only.position.lane.offset == pytest.approx(0.0, abs=0.05)

        continued = world_only.next(10.0, "T")
        assert continued.position.lane.road_id == 101
        assert continued.position.lane.lane_id == -2
        assert continued.position.lane.s == pytest.approx(inside[0], abs=0.05)
        inside_x, inside_y = world_local_m(continued.position.world)
        assert inside_x == pytest.approx(inside[1], abs=0.05)
        assert inside_y == pytest.approx(inside[2], abs=0.05)

        exited = continued.next(25.0, "T")
        assert exited.position.lane.road_id == 3
        assert exited.position.lane.lane_id == -2
        assert exited.position.lane.s == pytest.approx(exit_expected[0], abs=0.05)
        exit_x, exit_y = world_local_m(exited.position.world)
        assert exit_x == pytest.approx(exit_expected[1], abs=0.05)
        assert exit_y == pytest.approx(exit_expected[2], abs=0.05)
        assert wrap(exited.position.world.h - exit_expected[3]) == pytest.approx(0.0, abs=0.02)


def test_f2_proven_lane_source_is_preserved_inside_overlapping_connector():
    samples = lane_center_samples(CROSSROAD, 101, -2)
    target = lane_center_at_arc(samples, 25.0)
    inside = lane_center_at_arc(samples, 35.0)
    with loaded_map(CROSSROAD) as mapper:
        sourced = mapper.get_waypoint(101, -2, 0.4, target[0])
        assert sourced.position.lane.road_id == 101
        assert sourced.position.lane.lane_id == -2
        assert sourced.position.lane.offset == pytest.approx(0.4, abs=1e-9)
        moved = sourced.next(10.0, "T")
        assert moved.position.lane.road_id == 101
        assert moved.position.lane.lane_id == -2
        assert moved.position.lane.offset == pytest.approx(0.4, abs=1e-9)
        assert moved.position.lane.s == pytest.approx(inside[0], abs=0.05)


def test_f2_positive_lane_connector_uses_travel_direction_geometry():
    samples = lane_center_samples(CROSSROAD, 101, 1)
    expected_x, expected_y, reference_heading = lane_center_at_ref_s(samples, 15.0)
    expected_heading = reference_heading + math.pi
    with loaded_map(CROSSROAD) as mapper:
        waypoint = mapper.get_waypoint(101, 1, 0.0, 15.0)
        assert waypoint.position.lane.road_id == 101
        assert waypoint.position.lane.lane_id == 1
        assert waypoint.position.lane.s == pytest.approx(15.0, abs=1e-6)
        local_x, local_y = world_local_m(waypoint.position.world)
        assert local_x == pytest.approx(expected_x, abs=0.05)
        assert local_y == pytest.approx(expected_y, abs=0.05)
        assert wrap(waypoint.position.world.h - expected_heading) == pytest.approx(0.0, abs=0.02)

        roundtrip = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(
                world=hadmap_py.PositionWorld(
                    waypoint.position.world.x,
                    waypoint.position.world.y,
                    waypoint.position.world.z,
                    waypoint.position.world.h,
                    0.0,
                    0.0,
                )
            ),
        )
        assert roundtrip.position.lane.road_id == 101
        assert roundtrip.position.lane.lane_id == 1
        assert roundtrip.position.lane.s == pytest.approx(15.0, abs=0.05)


def test_f2_right_turn_connector_uses_original_lane_geometry():
    samples = lane_center_samples(CROSSROAD, 100, -2)
    expected = lane_center_at_arc(samples, 20.0)
    with loaded_map(CROSSROAD) as mapper:
        moved = mapper.get_waypoint(1, -2, 0.0, 1985.0).next(35.0, "R")
        assert moved.position.lane.road_id == 100
        assert moved.position.lane.lane_id == -2
        assert moved.position.lane.s == pytest.approx(expected[0], abs=0.05)
        moved_x, moved_y = world_local_m(moved.position.world)
        assert moved_x == pytest.approx(expected[1], abs=0.05)
        assert moved_y == pytest.approx(expected[2], abs=0.05)
        assert wrap(moved.position.world.h - expected[3]) == pytest.approx(0.0, abs=0.02)


def test_f2_world_only_at_ambiguous_connector_intersection_raises_runtime_error():
    meters_per_degree = 2.0 * math.pi * WGS84_RADIUS_M / 360.0
    intersection_y = lane_center_at_x(lane_center_samples(CROSSROAD, 101, -2), 2021.75)[1]
    with loaded_map(CROSSROAD) as mapper:
        with pytest.raises(RuntimeError) as error:
            hadmap_py.Waypoint(
                mapper,
                hadmap_py.Position(
                    world=hadmap_py.PositionWorld(
                        2021.75 / meters_per_degree,
                        intersection_y / meters_per_degree,
                        0.0,
                    )
                ),
            )
        message = str(error.value).lower()
        assert "multiple" in message or "ambiguous" in message


@pytest.mark.parametrize("direction", ["L", "T"])
@pytest.mark.parametrize("distance,expected_road1_s", [(-25.0, 2000.0), (-30.0, 1995.0)])
def test_f22_connector_internal_l_and_t_follow_unique_predecessor(direction, distance, expected_road1_s):
    with loaded_map(CROSSROAD) as mapper:
        start = mapper.get_waypoint(101, -2, 0.0, 19.738966898)
        moved = start.next(distance, direction)
        lane = moved.position.lane
        assert lane.lane_id == -2
        assert road1_normalized_s(lane) == pytest.approx(expected_road1_s, abs=0.05)
        local_x, local_y = world_local_m(moved.position.world)
        assert local_x == pytest.approx(expected_road1_s, abs=0.05)
        assert local_y == pytest.approx(-5.25, abs=0.05)
        assert wrap(moved.position.world.h) == pytest.approx(0.0, abs=0.01)


def test_f22_nrs001_far_point_has_no_candidate():
    with loaded_map(CROSSROAD) as mapper:
        with pytest.raises(RuntimeError) as error:
            hadmap_py.Waypoint(
                mapper,
                hadmap_py.Position(world=c5_local_world(2050.0, 100.0)),
            )
        message = str(error.value).lower()
        assert "no reliable lane candidate" in message or "no lane lies within the projection corridor" in message
        assert "multiple" not in message and "ambiguous" not in message


@pytest.mark.parametrize(
    "local_x,local_y",
    [
        (2000.5, -5.25),
        (2000.499999966, -5.249864288),
        (2000.499999966, -5.250139285),
    ],
)
def test_f22_nrs003_004_004p_remain_ambiguous_with_conservative_gap(local_x, local_y):
    with loaded_map(CROSSROAD) as mapper:
        with pytest.raises(RuntimeError) as error:
            hadmap_py.Waypoint(
                mapper,
                hadmap_py.Position(world=c5_local_world(local_x, local_y)),
            )
        message = str(error.value).lower()
        assert "multiple" in message or "ambiguous" in message


@pytest.mark.parametrize("easting", [20.0, 40.0, 100.0])
def test_f22_pos003b_ordinary_overlap_requires_ambiguity(easting):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    pyproj = pytest.importorskip("pyproj")
    transformer = projected_enu(OBJECT_METADATA)
    inverse = pyproj.Transformer.from_crs(transformer.target_crs, "EPSG:4326", always_xy=True)
    lon, lat = inverse.transform(easting, -1.75)
    with loaded_map(OBJECT_METADATA) as mapper:
        with pytest.raises(RuntimeError) as error:
            hadmap_py.Waypoint(
                mapper,
                hadmap_py.Position(world=hadmap_py.PositionWorld(lon, lat, 0.0)),
            )
        message = str(error.value).lower()
        assert "multiple" in message or "ambiguous" in message


def test_f22_near_overlap_uses_ten_metre_search_envelope(tmp_path):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    pyproj = pytest.importorskip("pyproj")
    text = OBJECT_METADATA.read_text(encoding="utf-8")
    original_geometry = '<geometry s="0" x="20" y="0" hdg="0" length="100">'
    assert original_geometry in text
    near_overlap = tmp_path / "near_overlap.xodr"
    near_overlap.write_text(
        text.replace(
            original_geometry,
            '<geometry s="0" x="0.04" y="0" hdg="0" length="100">',
            1,
        ),
        encoding="utf-8",
    )
    transformer = projected_enu(near_overlap)
    inverse = pyproj.Transformer.from_crs(transformer.target_crs, "EPSG:4326", always_xy=True)
    lon, lat = inverse.transform(20.0, -1.75)
    with loaded_map(near_overlap) as mapper:
        with pytest.raises(RuntimeError) as error:
            hadmap_py.Waypoint(
                mapper,
                hadmap_py.Position(world=hadmap_py.PositionWorld(lon, lat, 0.0)),
            )
        message = str(error.value).lower()
        assert "multiple" in message or "ambiguous" in message


@pytest.mark.parametrize(
    "easting,northing,expected_road,expected_s",
    [
        (10.0, -1.75, 10, 10.0),
        (110.0, -1.75, 11, 90.0),
    ],
)
def test_f22_pos003b_nonoverlap_world_roundtrip(easting, northing, expected_road, expected_s):
    if not OBJECT_METADATA.is_file():
        pytest.skip(f"fixture unavailable: {OBJECT_METADATA}")
    pyproj = pytest.importorskip("pyproj")
    transformer = projected_enu(OBJECT_METADATA)
    inverse = pyproj.Transformer.from_crs(transformer.target_crs, "EPSG:4326", always_xy=True)
    lon, lat = inverse.transform(easting, northing)
    with loaded_map(OBJECT_METADATA) as mapper:
        waypoint = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(world=hadmap_py.PositionWorld(lon, lat, 0.0)),
        ).position
        assert waypoint.lane.road_id == expected_road
        assert waypoint.lane.lane_id == -1
        assert waypoint.lane.s == pytest.approx(expected_s, abs=0.05)
        assert waypoint.lane.offset == pytest.approx(0.0, abs=0.05)


def test_f22_nrs005_multisection_connector_supports_constant_width_sections():
    with loaded_map(UNRELIABLE_CONNECTOR) as mapper:
        for station in (0.0, 20.0, 30.0, 40.0):
            waypoint = mapper.get_waypoint(101, -1, 0.0, station).position
            assert waypoint.lane.road_id == 101
            assert waypoint.lane.lane_id == -1
            assert waypoint.lane.s == pytest.approx(station, abs=1e-6)
            local_x, local_y = world_local_m(waypoint.world)
            assert local_x == pytest.approx(100.0 + station, abs=0.05)
            assert local_y == pytest.approx(-1.75, abs=0.05)

        reverse = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(world=c5_local_world(120.0, -1.75)),
        ).position
        assert reverse.lane.road_id == 101
        assert reverse.lane.lane_id == -1
        assert reverse.lane.s == pytest.approx(20.0, abs=0.05)

        with pytest.raises(RuntimeError) as error:
            mapper.get_waypoint(101, -1, 0.0, 50.0)
        assert "lane" in str(error.value).lower() or "world" in str(error.value).lower()


def test_f22_nrs005_variable_width_connector_supports_polynomial_width():
    with loaded_map(VARIABLE_WIDTH_CONNECTOR) as mapper:
        for station, expected_y in ((0.0, -1.75), (20.0, -2.25), (40.0, -2.75)):
            waypoint = mapper.get_waypoint(101, -1, 0.0, station).position
            assert waypoint.lane.road_id == 101
            assert waypoint.lane.lane_id == -1
            assert waypoint.lane.s == pytest.approx(station, abs=1e-6)
            local_x, local_y = world_local_m(waypoint.world)
            assert local_x == pytest.approx(100.0 + station, abs=0.05)
            assert local_y == pytest.approx(expected_y, abs=0.05)

        positive = mapper.get_waypoint(101, 1, 0.0, 20.0).position
        assert positive.lane.road_id == 101
        assert positive.lane.lane_id == 1
        local_x, local_y = world_local_m(positive.world)
        assert local_x == pytest.approx(120.0, abs=0.05)
        assert local_y == pytest.approx(1.75, abs=0.05)

        reverse = hadmap_py.Waypoint(
            mapper,
            hadmap_py.Position(world=c5_local_world(120.0, -2.25)),
        ).position
        assert reverse.lane.road_id == 101
        assert reverse.lane.lane_id == -1
        assert reverse.lane.s == pytest.approx(20.0, abs=0.05)


def test_map001_virtual_waypoint_requires_no_map():
    waypoint = hadmap_py.Waypoint()
    moved = waypoint.next(10.0, "T")
    assert moved.position == waypoint.position
    returned = moved.update(h=0.3, offset=0.1)
    assert returned is moved
    assert moved.position.lane.offset == pytest.approx(0.1)
    assert moved.position.lane.orientation.h == pytest.approx(0.3)
    assert moved.position.world.h == pytest.approx(0.3)


def test_old001_utm_update_heading_does_not_change_longitude():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    with loaded_map(CIRCLE_CROSS) as mapper:
        waypoint = mapper.get_waypoint(100, -1, 0.0, 20.0)
        before = copy.copy(waypoint.position)
        waypoint.update(h=0.25)
        after = waypoint.position
        assert after.world.x == pytest.approx(before.world.x, abs=1e-9)
        assert after.world.y == pytest.approx(before.world.y, abs=1e-9)
        assert after.world.h == pytest.approx(before.world.h + 0.25, abs=1e-9)
        assert after.lane.orientation.h == pytest.approx(before.lane.orientation.h + 0.25, abs=1e-9)


def test_old002_utm_pose_updates_stay_independent():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    with loaded_map(CIRCLE_CROSS) as mapper:
        waypoint = mapper.get_waypoint(100, -1, 0.0, 20.0)
        before = copy.copy(waypoint.position)
        waypoint.update(h=0.5, p=0.2)
        assert waypoint.position.world.x == pytest.approx(before.world.x, abs=1e-9)
        assert waypoint.position.world.h == pytest.approx(before.world.h + 0.5, abs=1e-9)
        assert waypoint.position.world.p == pytest.approx(before.world.p + 0.2, abs=1e-9)
        assert waypoint.position.lane.orientation.h == pytest.approx(0.5, abs=1e-9)
        assert waypoint.position.lane.orientation.p == pytest.approx(0.2, abs=1e-9)


def test_old003_legal_utm_point_and_true_near_origin_world_only_regression():
    if not CIRCLE_CROSS.is_file():
        pytest.skip(f"fixture unavailable: {CIRCLE_CROSS}")
    pyproj = pytest.importorskip("pyproj")
    transformer = projected_enu(CIRCLE_CROSS)
    with loaded_map(CIRCLE_CROSS) as mapper:
        waypoint = mapper.get_waypoint(100, -1, 0.0, 20.0)
        start_e, start_n = transformer.transform(waypoint.position.world.x, waypoint.position.world.y)
        moved = waypoint.next(10.0, "T")
        end_e, end_n = transformer.transform(moved.position.world.x, moved.position.world.y)
        assert math.hypot(end_e - start_e, end_n - start_n) == pytest.approx(10.0, abs=0.05)

    with loaded_map(UTM_NEAR_ORIGIN) as near_mapper:
        near_transformer = projected_enu(UTM_NEAR_ORIGIN)
        inverse = pyproj.Transformer.from_crs(near_transformer.target_crs, "EPSG:4326", always_xy=True)
        lon, lat = inverse.transform(166021.4431, -1.75)
        near = hadmap_py.Waypoint(
            near_mapper,
            hadmap_py.Position(world=hadmap_py.PositionWorld(lon, lat, 0.0)),
        )
        assert near.position.lane.road_id == 1
        assert near.next(10.0, "T").position.lane.s == pytest.approx(10.0, abs=0.05)
