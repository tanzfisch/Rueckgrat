"""the node mounts rueckgrat/client_common/rueckgrat_client/common at app/common in the container (compose.yml); locally
there is none, so tests load the shared package as app.common before anything imports it, like the hub's tests do"""
import importlib.util
import sys
from pathlib import Path

import app

COMMON = Path(__file__).resolve().parents[2] / "client_common" / "rueckgrat_client" / "common"


def _load_common() -> None:
    existing = sys.modules.get("app.common")
    if existing is not None and getattr(existing, "__file__", None):
        return
    spec = importlib.util.spec_from_file_location(
        "app.common", COMMON / "__init__.py", submodule_search_locations=[str(COMMON)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["app.common"] = module
    spec.loader.exec_module(module)
    app.common = module


_load_common()
