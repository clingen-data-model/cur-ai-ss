"""What the API loads as it starts. On a deploy the site is down until the API
answers, so its imports leave out the agent stack, which the warm-up loads
once it is answering (lib.api.app.warm_in_background)."""

import subprocess
import sys

AGENT_STACK = ('agents', 'litellm', 'openai')


def test_api_starts_without_the_agent_stack():
    """Importing the app loads none of the LLM stack: it was more than half the API's
    start-up time (3.1s locally fell to 1.4s without it). A module the
    app imports that needs an agent imports it inside the function that
    uses it."""
    loaded = subprocess.run(
        [
            sys.executable,
            '-c',
            'import sys, lib.api.app; '
            f'print(" ".join(m for m in {AGENT_STACK!r} if m in sys.modules))',
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()

    assert loaded == []


def test_the_warm_up_loads_the_agent_stack_and_turns_tracing_off(monkeypatch):
    import agents

    from lib.api import app as app_module

    calls = []
    monkeypatch.setattr(
        agents, 'set_tracing_disabled', lambda disabled: calls.append(disabled)
    )
    app_module.warm_in_background()

    assert calls == [True]
    assert 'lib.agents.chat_agent' in sys.modules
