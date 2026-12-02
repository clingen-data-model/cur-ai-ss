def init_agents_sdk() -> None:
    """One-time agents-SDK process configuration. The SDK exports full trace
    data -- including paper/patient content -- to OpenAI's servers by default
    on every Runner.run call, regardless of which provider actually served the
    request. Disabled outright, process-wide, so no run data leaves the
    configured provider. See docs/anthropic-migration.md's "Observability gap".

    Idempotent. The SDK is imported here rather than at module level so that
    importing this module does not load it: the API calls this before every
    Runner.run of its own, and leaves the SDK out of its startup.
    """
    from agents import set_tracing_disabled

    set_tracing_disabled(True)
