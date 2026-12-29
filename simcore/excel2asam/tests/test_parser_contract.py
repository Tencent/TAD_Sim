from __future__ import annotations

import pandas as pd
import pytest

import excel2asam.exceptions as exp
from excel2asam import parser as parser_module


def test_wiki_lookup_request_error_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args, **kwargs):
        raise exp.RequestError("network unavailable")

    monkeypatch.setattr(parser_module, "request_api", fail)

    with pytest.raises(exp.RequestError, match="network unavailable"):
        parser_module.Feishu().update_token_from_wikispaces("tenant-token", "file-token")


def test_wiki_lookup_permission_error_keeps_original_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args, **kwargs):
        raise exp.PermissionError("not a wiki file")

    monkeypatch.setattr(parser_module, "request_api", deny)

    assert parser_module.Feishu().update_token_from_wikispaces("tenant-token", "file-token") == "file-token"


def test_missing_define_sheet_raises_actionable_error() -> None:
    class EmptyParser:
        def get_names(self, key: str) -> list[str]:
            return []

    parser = parser_module.Parser.__new__(parser_module.Parser)
    with pytest.raises(exp.SheetDefineNotFoundError, match="场景"):
        parser._get_dataframe_define(EmptyParser())


def test_excel_parser_returns_empty_dataframe_for_empty_sheet(tmp_path) -> None:
    pathfile = tmp_path / "empty.xlsx"
    pd.DataFrame().to_excel(pathfile, index=False)

    parser = parser_module.ExcelParser(pathfile)
    result = parser.to_dataframe("Sheet1", 1)

    assert result.empty
