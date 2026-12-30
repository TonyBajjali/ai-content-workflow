import pytest

from app.store import Store
from driver import Driver


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


@pytest.fixture
def flow(store, tmp_path):
    return Driver(store, tmp_path / "packages")
