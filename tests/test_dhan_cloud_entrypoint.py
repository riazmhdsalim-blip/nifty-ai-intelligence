from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"
SPEC = spec_from_file_location("dhan_cloud_entrypoint", MAIN_PATH)
assert SPEC is not None and SPEC.loader is not None
dhan_cloud_entrypoint = module_from_spec(SPEC)
SPEC.loader.exec_module(dhan_cloud_entrypoint)


def test_dhan_cloud_entrypoint_rejects_unexpanded_global_variables():
    with pytest.raises(SystemExit, match="did not inject CLIENT_ID and ACCESS_TOKEN"):
        dhan_cloud_entrypoint.main()
