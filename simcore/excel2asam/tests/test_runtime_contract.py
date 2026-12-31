from __future__ import annotations

import sys

import pytest

from excel2asam.config import settings, use_settings
from excel2asam.openx.wrapper_xodr import GenXodr
from excel2asam.producer import parse_arguments
from excel2asam.utils import IdAllocator, validate_output_filename


def test_use_settings_does_not_leak_between_runs() -> None:
    original = settings.sys.naming

    with use_settings({"sys": {"naming": "middle"}}):
        assert settings.sys.naming == "middle"

    assert settings.sys.naming == original


def test_use_settings_restores_after_exception() -> None:
    original = settings.sys.naming

    with pytest.raises(RuntimeError, match="boom"):
        with use_settings({"sys": {"naming": "middle"}}):
            assert settings.sys.naming == "middle"
            raise RuntimeError("boom")

    assert settings.sys.naming == original


@pytest.mark.parametrize(
    "arguments",
    [
        ["--input_mode", "tencent_doc", "--input_data", "unused"],
        ["--producer_mode", "cloud", "--input_data", "unused"],
    ],
)
def test_cli_rejects_unimplemented_modes(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["producer.py", *arguments])

    with pytest.raises(SystemExit):
        parse_arguments()


def test_output_filename_rejects_path_escape() -> None:
    assert validate_output_filename("scenario-1.xosc") == "scenario-1.xosc"

    with pytest.raises(ValueError):
        validate_output_filename("../escape.xosc")


def test_id_allocator_is_local_and_deterministic() -> None:
    first = IdAllocator(start_object_id=1, start_signal_id=199)
    second = IdAllocator(start_object_id=1, start_signal_id=199)

    assert [first.next_object_id() for _ in range(3)] == [1, 2, 3]
    assert [first.next_signal_id() for _ in range(2)] == [199, 200]
    assert second.next_object_id() == 1
    assert second.next_signal_id() == 199


def test_xodr_generator_does_not_leak_id_allocations(tmp_path) -> None:
    original_object_id = settings.sys.map.virtual.start_object_id
    original_signal_id = settings.sys.map.virtual.start_signal_id

    first = GenXodr(tmp_path, 1, 5)
    second = GenXodr(tmp_path, 1, 5)

    assert first.id_allocator.next_object_id() == original_object_id
    assert first.id_allocator.next_signal_id() == original_signal_id
    assert settings.sys.map.virtual.start_object_id == original_object_id
    assert settings.sys.map.virtual.start_signal_id == original_signal_id
    assert second.id_allocator.next_object_id() == original_object_id
    assert second.id_allocator.next_signal_id() == original_signal_id
