import pytest

import main as dhan_cloud_entrypoint


def test_dhan_cloud_entrypoint_rejects_unexpanded_global_variables():
    with pytest.raises(SystemExit, match="did not inject CLIENT_ID and ACCESS_TOKEN"):
        dhan_cloud_entrypoint.main()
