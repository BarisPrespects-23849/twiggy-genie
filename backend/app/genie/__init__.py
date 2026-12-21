"""Genie: the conversational ordering agent (Phase 4).

Layering rule: this package talks to the commerce system only through MCP tool calls. It never imports
app.services, app.models or app.api (tests/test_genie_architecture.py enforces this).
Phase 4B provides the provider foundation: neutral request/response types, the Gemini provider, a
deterministic mock, capability checks, schema compaction, pacing, retries and telemetry, plus intent
extraction and the no-LLM fast path. The orchestrator comes later.
"""
