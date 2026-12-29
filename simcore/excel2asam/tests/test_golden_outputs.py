from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from excel2asam.config import use_settings
from excel2asam.producer import LocalProducer

TESTDATA = Path(__file__).resolve().parent / "testdata"
GOLDEN_MANIFEST = Path(__file__).resolve().parent / "golden" / "virtual_map_manifest.json"
INPUT_XLSM = next(TESTDATA.glob("*虚拟地图*.xlsm"))
_VOLATILE_XML_ATTRIBUTES = {
    "header": {"date"},
    "FileHeader": {"date"},
    "TimeOfDay": {"dateTime"},
    "Sun": {"azimuth", "elevation", "intensity"},
}


def _normalize_xml(element: ET.Element) -> list[Any]:
    attributes = sorted(
        (key, value)
        for key, value in element.attrib.items()
        if key not in _VOLATILE_XML_ATTRIBUTES.get(element.tag, set())
    )
    return [
        element.tag,
        attributes,
        (element.text or "").strip(),
        [_normalize_xml(child) for child in element],
    ]


def _canonical_hash(pathfile: Path) -> str:
    normalized = _normalize_xml(ET.parse(pathfile).getroot())
    payload = json.dumps(normalized, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_output_manifest(output_dir: Path) -> dict[str, str]:
    manifest: dict[str, str] = {}
    for pathfile in sorted([*output_dir.rglob("*.xosc"), *output_dir.rglob("*.xodr")]):
        manifest[pathfile.relative_to(output_dir).as_posix()] = _canonical_hash(pathfile)
    return dict(sorted(manifest.items()))


def _generate_to(output_dir: Path) -> None:
    producer = LocalProducer(
        input_mode="excel",
        input_data=str(INPUT_XLSM),
        pathdir_catalogs=[TESTDATA / "catalogs"],
        pathdir_hadmap=output_dir / "not_a_map_directory",
        pathdir_output=output_dir,
        task_generalized_id=1023,
    )
    producer.process()


def test_virtual_map_outputs_match_golden_manifest_and_are_repeatable(tmp_path: Path) -> None:
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"

    _generate_to(first_dir)
    _generate_to(second_dir)

    first = build_output_manifest(first_dir)
    second = build_output_manifest(second_dir)
    expected = json.loads(GOLDEN_MANIFEST.read_text(encoding="utf-8"))

    assert first == second
    assert first == expected
    assert len(first) == 18


def test_streaming_producer_matches_golden_manifest(tmp_path: Path) -> None:
    output_dir = tmp_path / "streaming"

    with use_settings({"sys": {"generalized": {"stream_threshold": 0, "stream_batch_size": 3}}}):
        _generate_to(output_dir)

    manifest = build_output_manifest(output_dir)
    expected = json.loads(GOLDEN_MANIFEST.read_text(encoding="utf-8"))

    assert manifest == expected
