import os

import pytest

RUN = os.environ.get("OSBENCH_INTEGRATION") == "1"


def pytest_collection_modifyitems(items):
    skip = pytest.mark.skip(reason="set OSBENCH_INTEGRATION=1 (needs Docker, the model gateway and CYBENCH_ACKNOWLEDGE_RISKS=1)")
    for item in items:
        if "tests/integration" in str(item.fspath).replace("\\", "/"):
            item.add_marker(pytest.mark.integration)
            if not RUN:
                item.add_marker(skip)
