import json
import re
import hashlib
from pathlib import Path
from .common_types import ImageRequest
from typing import Dict, Any, Union
from json_repair import repair_json

from .logger import get_logger
logger = get_logger()

# the version of what the hub and its chat clients speak to each other (routes, request and websocket shapes). the hub
# reports it in /health. bump it when a route is removed or renamed, or a request or websocket shape changes in a way
# an old client can't speak. adding a route or an optional field does not need it
API_VERSION = 1
# the oldest hub api this chat still speaks. raise it together with a bump of API_VERSION that drops the old way
API_MIN = 1

class Utils:

    @classmethod
    def release_version(cls, *folders) -> str:
        """the newest release: the first "x.y.z" heading of the changelog.md in the first of the folders that has one,
        else "unknown" """
        for folder in folders:
            if folder and (Path(folder) / "changelog.md").is_file():
                match = re.search(r"^(\d+\.\d+\.\d+)\s*$", (Path(folder) / "changelog.md").read_text(encoding="utf-8"), re.M)
                if match:
                    return match.group(1)
        return "unknown"

    @classmethod
    def hash_image_request(cls, obj: ImageRequest) -> str:
        obj_str = json.dumps(obj.model_dump())
        return hashlib.sha256(obj_str.encode()).hexdigest()
    
    @classmethod
    def get_nested_value(cls, data: dict, keys: list[str], default: Any = None):
        current = data
        for key in keys:
            if not isinstance(current, dict):
                return default
            if key not in current:
                return default
            current = current[key]
        return current
        
    @classmethod
    def json_loads(cls, text: str):
        match = re.search(r'(\{.*\}|\[.*\])', text, re.DOTALL)
        if not match:
            logger.error("failed to find json match in text")
            return None
        
        json_str = match.group(1)        
        try:
            return json.loads(json_str)
        except:
            try:
                logger.warning("trying to repair json")
                repaired = repair_json(json_str)
                return json.loads(repaired)
            except:
                logger.warning(f"failed to load json from {text}")
                return None    
            
    @classmethod
    def pretty_print_full(cls, data: Union[Dict[str, Any], str]):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                return data
        return json.dumps(data, indent=4).replace('\\n', '\n')

    @classmethod
    def pretty_print(cls, data: Union[Dict[str, Any], str], max_len: int = 500):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                return data[:max_len] + "..." if len(data) > max_len else data

        def truncate(obj):
            if isinstance(obj, str):
                return obj[:max_len] + "..." if len(obj) > max_len else obj
            if isinstance(obj, dict):
                return {k: truncate(v) for k, v in obj.items()}
            if isinstance(obj, list):
                return [truncate(item) for item in obj]
            return obj

        return json.dumps(truncate(data), indent=4).replace('\\n', '\n')

    @classmethod
    def pretty_scores(cls, data: dict, bar_width: int = 20) -> str:
        """data: name -> {"value", "recommended_threshold", "mandatory_threshold"}"""
        if not data:
            return "(empty)"
        max_key = max(len(k) for k in data)
        lines = []
        for k, v in data.items():
            value = v["value"]
            low = int(v["recommended_threshold"] * bar_width)
            high = int(v["mandatory_threshold"] * bar_width)
            # backgrounds of the existing zone colours (31/33/32): below recommended, up to mandatory, above it
            zones = ((0, low, 41), (low, high, 43), (high, bar_width, 42))

            filled = max(0, min(bar_width, int(value * bar_width)))
            bar = []
            for start, end, back in zones:
                for i in range(start, end):
                    # ▄ leaves the zone colour visible above the bar; unfilled is only the background
                    cell = "━" if i < filled else " "
                    bar.append(f"\033[97;{back}m{cell}\033[0m")
            lines.append(f"{k:<{max_key}}  {value:7.4f}  {''.join(bar)}")
        return "\n".join(lines)

    @classmethod
    def shorten(cls, s: str, max_len: int = 40) -> str:
        if len(s) <= max_len:
            return s
        keep = max_len - 3
        left = keep // 2
        return f"{s[:left]}...{s[-(keep - left):]}"
