import importlib
import json
from pathlib import Path

PACKAGE = "custom_components.control4_mediaplayer"

def test_imports():
    mod = importlib.import_module(PACKAGE)
    assert mod is not None

def test_manifest_present():
    manifest = Path("custom_components/control4_mediaplayer/manifest.json")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for key in ("domain", "name", "version", "requirements", "categories"):
        assert key in data
    assert isinstance(data["categories"], list) and len(data["categories"]) > 0
    assert data["iot_class"] == "local_polling"


def test_translations_en_valid_and_no_strings_json():
    strings_path = Path("custom_components/control4_mediaplayer/strings.json")
    assert not strings_path.exists()
    en = json.loads(Path("custom_components/control4_mediaplayer/translations/en.json").read_text(encoding="utf-8"))
    assert "config" in en
    assert "options" in en

