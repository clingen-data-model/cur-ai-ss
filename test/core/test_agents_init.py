from unittest.mock import patch

from lib.core.agents_init import init_agents_sdk


def test_init_agents_sdk_disables_tracing():
    # Imported inside init_agents_sdk (the API leaves the SDK out of its
    # startup), so patched where it lives.
    with patch('agents.set_tracing_disabled') as mock_set:
        init_agents_sdk()

    mock_set.assert_called_once_with(True)
