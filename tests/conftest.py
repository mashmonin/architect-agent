import pytest

from mcp_helpers import make_env


@pytest.fixture
def env(tmp_path):
    """Проект, конфиг с фейковым удалённым Structurizr и словарём — см. mcp_helpers.make_env."""
    return make_env(tmp_path)
