import pytest

from agora.modules.score import sheet

SCHEMA = sheet.validate_schema({"fields": [{"name": "accuracy", "min": 0, "max": 1, "decimals": 2},
                                           {"name": "n_items", "min": 0, "max": 100000, "decimals": 0}]})


def test_schema_rules():
    with pytest.raises(ValueError):
        sheet.validate_schema({"fields": []})
    with pytest.raises(ValueError):
        sheet.validate_schema({"fields": [{"name": "Bad Name"}]})
    with pytest.raises(ValueError):
        sheet.validate_schema({"fields": [{"name": "a", "decimals": 9}]})


def test_sheet_rounding_and_rejections():
    assert sheet.validate_sheet(SCHEMA, {"accuracy": 0.87654, "n_items": 200.2}) == {"accuracy": 0.88, "n_items": 200}
    for bad in ({"accuracy": "0.8", "n_items": 1}, {"accuracy": 0.8}, {"accuracy": 0.8, "n_items": 1, "x": 1},
                {"accuracy": 2, "n_items": 1}, {"accuracy": True, "n_items": 1}, {"accuracy": float("nan"), "n_items": 1}):
        with pytest.raises(ValueError):
            sheet.validate_sheet(SCHEMA, bad)
