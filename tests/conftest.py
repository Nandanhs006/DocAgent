import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_svc_module(service_dir: str, module_name: str, alias: str):
    svc_path = ROOT / "services" / service_dir
    if str(svc_path) not in sys.path:
        sys.path.insert(0, str(svc_path))
    spec = importlib.util.spec_from_file_location(alias, svc_path / f"{module_name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod
