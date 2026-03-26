"""
配置加载模块
"""
import yaml
from pathlib import Path

_CONFIG_PATH = Path(__file__).parent.parent / "config" / "settings.yaml"
_TAXONOMY_PATH = Path(__file__).parent.parent / "taxonomy" / "categories.yaml"

_config = None
_taxonomy = None


def get_config() -> dict:
    global _config
    if _config is None:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            _config = yaml.safe_load(f)
    return _config


def get_taxonomy() -> dict:
    global _taxonomy
    if _taxonomy is None:
        with open(_TAXONOMY_PATH, "r", encoding="utf-8") as f:
            _taxonomy = yaml.safe_load(f)
    return _taxonomy


def reload():
    global _config, _taxonomy
    _config = None
    _taxonomy = None
