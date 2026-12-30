"""a per-route context ceiling, pinned per checkpoint.

NaviGator Nemotron gets 131,072 tokens (context_limit and context_focus) in a NEW session
once its own `/v1/models` reported a context length (`max_input_tokens` or `max_model_len`,
the smaller if both) of at least 131,072. A checkpoint pins its ceiling when it is created;
a checkpoint without a pin, and every other route, keeps the shipped 32,768 and its binding.
Only the loopback mock provider is contacted: no real network, model call or credential.
"""
import json
import tomllib
from pathlib import Path

import pytest

from amazonia import chat_banner, egin_runtime, live_check, model_probe, providers, route_context
from amazonia.context_window import limits, prepare_step
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EGIN_REVISION, EginSession, model_settings
from amazonia.process import Result
from amazonia.skill_assets import AGENT
from amazonia.storage import Blocked, Store, digest

NEMOTRON = "nemotron-3-super-120b-a12b"
NAVIGATOR = "byok:chat-completions:" + providers.NAVIGATOR_URL + "|" + NEMOTRON
SHIPPED = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
# The row NaviGator's GET /v1/models returned (one authorized request by the lead), verbatim.
NAVIGATOR_ROW = {"id": "nemotron-3-super-120b-a12b", "object": "model", "created": 1677610602,
                 "owned_by": "openai", "mode": "completion", "max_input_tokens": 262144,
                 "max_output_tokens": 262144}
# digest([EGIN_REVISION, "0" * 64, selection, settings]) computed on the code before the context ceiling was pinned.
PINNED = {
    "ollama-local:fixture": "26cfead033de03698cce9132e06e97809954937cc0f71405f47a0733c970fe3a",
    "ollama-cloud:gemma4:31b": "ae0aef7f39a6341ad09a12f3ed84ccba56e0e9a02f52e9ca40f691df1948e76b",
    "openai:gpt-5": "2f8a70a52c8a8f5d0bacb58e1dc468149b5875058484c97125d141f69b6a10e3",
    "anthropic:claude-sonnet-4-5": "151aa7aa54ccb3f05f67437860bc11996d688fc45eba8f8f126172f25d1c8a45",
    "byok:chat-completions:https://gateway.example/v1|" + NEMOTRON:
        "1e2ab61e65c004aeeb1e666db7fcae20af504dee52508502f682fca5bb71e7e7",
    "byok:chat-completions:" + providers.NAVIGATOR_URL + "|gpt-oss-120b":
        "144e1ce053a08d1eccf0b92e371516f9cf15bf54987b2143a9fc328b76dadf35",
    NAVIGATOR: "72033e1919a064111d0d7db9385667752b2aaf068b7b56a6098b2bdc9c2674e9",
}
OTHERS = [s for s in PINNED if s != NAVIGATOR]


@pytest.fixture
def keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    for selection in PINNED:
        name = providers.credential_name(providers.credential_scope(selection))
        if name:
            monkeypatch.setenv(name, "test-key")


@pytest.fixture
def loopback(mock_provider, monkeypatch):
    """A Nemotron route on the loopback mock provider, given NaviGator's per-route ceiling."""
    selection = providers.byok_selection("chat-completions", mock_provider.url + "/v1", NEMOTRON)
    monkeypatch.setenv(providers.credential_name(selection), "loopback-secret")
    monkeypatch.setitem(route_context.CEILINGS, selection, 131072)
    return selection, mock_provider


def _models(*rows):
    return {"object": "list", "data": [{"id": "other-model", "max_model_len": 4096}, *rows]}


def _row(**fields):
    return {"id": NEMOTRON, "object": "model", **fields}


def _record(store, selection, value, field="max_input_tokens"):
    store.put("model_contexts", digest(selection), {"selection": selection, "reported_context": value,
                                                    "reported_field": field, "observed_at": 1.0})


def _binding(selection, settings):
    return digest([EGIN_REVISION, "0" * 64, selection, settings])


def _new_session_settings(store, selection):
    settings, _ = model_settings(selection)
    return route_context.with_ceiling(settings, route_context.new_session_ceiling(store, selection))


# The probe and the record


def test_only_navigator_nemotron_has_a_raised_ceiling():
    assert route_context.CEILINGS == {NAVIGATOR: 262144}
    assert route_context.NAVIGATOR_NEMOTRON == NAVIGATOR
    assert SHIPPED["context_limit"] == SHIPPED["context_focus"] == 32768


def test_the_real_navigator_row_gives_262144(tmp_path, loopback, monkeypatch):
    selection, mock = loopback
    monkeypatch.setitem(route_context.CEILINGS, selection, 262144)
    store = Store(tmp_path)
    mock.models = {"object": "list", "data": [dict(NAVIGATOR_ROW)]}
    outcome = route_context.refresh(store, selection)
    assert mock.model_requests == [("/v1/models", "Bearer loopback-secret")]
    assert outcome["status"] == "reported" and outcome["new_session_ceiling"] == 262144
    row = store.get("model_contexts", digest(selection))
    assert (row["reported_context"], row["reported_field"]) == (262144, "max_input_tokens")
    assert "loopback-secret" not in json.dumps(row)
    # 262,144 reported; the ceiling is now 262,144.
    settings = _new_session_settings(store, selection)
    assert settings["context_limit"] == settings["context_focus"] == 262144
    assert "max_input_tokens = 262,144" in outcome["message"] and "raised to 262,144" in outcome["message"]


@pytest.mark.parametrize("fields, expected", [
    ({"max_model_len": 131072}, (131072, "max_model_len")),
    ({"max_input_tokens": 200000, "max_model_len": 131072}, (131072, "max_model_len")),
    ({"max_input_tokens": 65536, "max_model_len": 262144}, (65536, "max_input_tokens")),
    ({"max_input_tokens": 32768}, (32768, "max_input_tokens"))])
def test_the_smaller_reported_field_counts(tmp_path, loopback, fields, expected):
    selection, mock = loopback
    store = Store(tmp_path)
    mock.models = _models(_row(**fields))
    assert route_context.observe(store, selection)["status"] == "reported"
    row = store.get("model_contexts", digest(selection))
    assert (row["reported_context"], row["reported_field"]) == expected
    assert route_context.new_session_ceiling(store, selection) == (min(262144, expected[0]) if expected[0] >= 131072 else 32768)


BLOCKED, NONE = "blocked", "not_reported"


@pytest.mark.parametrize("reply, outcome", [
    (500, BLOCKED), (401, BLOCKED), (b"{not json", BLOCKED), (b"[]", BLOCKED),
    (b"[" * 100000 + b"]" * 100000, BLOCKED),  # RecursionError in json.loads
    ({"data": "nope"}, NONE), ({"data": []}, NONE), (_models(_row()), NONE),
    (_models({"id": "other", "max_input_tokens": 262144}), NONE),
    (_models(_row(max_input_tokens="131072")), NONE), (_models(_row(max_input_tokens=True)), NONE),
    (_models(_row(max_model_len=131072.0)), NONE), (_models(_row(max_model_len=10 ** 12)), NONE),
    (_models(_row(max_input_tokens=-131072)), NONE),
    (_models(_row(max_input_tokens=262144, max_model_len="x")), NONE),
    (_models(_row(max_model_len=131072), _row(max_model_len=262144)), NONE)])
def test_failed_malformed_or_insane_reports_keep_32k(tmp_path, loopback, reply, outcome):
    selection, mock = loopback
    store = Store(tmp_path)
    mock.models = reply
    if outcome == BLOCKED:
        with pytest.raises(Blocked):
            route_context.observe(store, selection)
    else:
        assert route_context.observe(store, selection) == {"status": NONE}
    assert store.get("model_contexts", digest(selection)) is None
    assert route_context.new_session_ceiling(store, selection) == 32768


def test_a_malformed_http_response_is_blocked(tmp_path, loopback):
    import socket
    from threading import Thread
    selection, _ = loopback
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        def answer():
            connection, _ = server.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(b"NOT-HTTP garbage\r\n\r\n")

        worker = Thread(target=answer, daemon=True)
        worker.start()
        with pytest.raises(Blocked, match="not reachable"):
            live_check._request(f"http://127.0.0.1:{port}/v1/models", {}, timeout=5, no_redirect=True)
        worker.join(timeout=5)


def test_the_navigator_selection_reads_exactly_its_own_models_url(tmp_path, keys, monkeypatch):
    seen = []

    def request(url, headers, **kwargs):
        seen.append((url, headers["Authorization"], kwargs["no_redirect"]))
        return {"object": "list", "data": [dict(NAVIGATOR_ROW)]}

    monkeypatch.setattr(route_context, "_request", request)
    store = Store(tmp_path)
    assert route_context.refresh(store, NAVIGATOR)["new_session_ceiling"] == 262144
    assert seen == [("https://api.navigator.ai.ufl.edu/v1/models", "Bearer test-key", True)]


def test_record_kept_unless_a_valid_number_replaces_it(tmp_path, loopback):
    selection, mock = loopback
    store = Store(tmp_path)
    mock.models = _models(_row(max_input_tokens=262144))
    route_context.observe(store, selection)
    mock.models = 503
    failed = route_context.refresh(store, selection)
    assert failed["status"] == "probe_failed" and "previous record is kept" in failed["message"]
    mock.models = _models(_row(max_input_tokens=None))
    kept = route_context.refresh(store, selection)
    assert kept["status"] == "not_reported" and "raised to 131,072" in kept["message"]
    assert route_context.observed(store, selection) == 262144
    mock.models = _models(_row(max_input_tokens=65536))
    lowered = route_context.refresh(store, selection)
    assert "kept at 32,768" in lowered["message"] and "Existing sessions keep" in lowered["message"]
    assert route_context.new_session_ceiling(store, selection) == 32768


def test_unreadable_record_counts_as_none(tmp_path, loopback):
    selection, _ = loopback
    store = Store(tmp_path)
    store.path("model_contexts", digest(selection)).parent.mkdir(parents=True, exist_ok=True)
    store.path("model_contexts", digest(selection)).write_text("{broken", encoding="utf-8")
    assert route_context.observed(store, selection) is None
    assert route_context.new_session_ceiling(store, selection) == 32768


def test_unreachable_provider_uses_a_short_socket_timeout(tmp_path, monkeypatch):
    selection = providers.byok_selection("chat-completions", "http://127.0.0.1:9/v1", NEMOTRON)
    monkeypatch.setenv(providers.credential_name(selection), "k")
    monkeypatch.setitem(route_context.CEILINGS, selection, 131072)
    seen = {}

    def request(url, headers, **kwargs):
        seen.update(kwargs, url=url)
        raise Blocked("Provider not reachable; check network access and endpoint availability.")

    monkeypatch.setattr(route_context, "_request", request)
    outcome = route_context.refresh(Store(tmp_path), selection)
    assert outcome["status"] == "probe_failed" and "kept at 32,768" in outcome["message"]
    assert seen["url"] == "http://127.0.0.1:9/v1/models" and seen["no_redirect"] is True
    assert seen["timeout"] <= 10


def test_credential_is_not_sent_to_another_host(tmp_path, loopback):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    selection, mock = loopback
    elsewhere = []

    class Other(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            elsewhere.append(self.headers.get("Authorization"))
            self.send_error(404)

    with ThreadingHTTPServer(("127.0.0.1", 0), Other) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            mock.models = f"http://127.0.0.1:{server.server_port}/v1/models"
            with pytest.raises(Blocked, match="302"):
                route_context.observe(Store(tmp_path), selection)
        finally:
            server.shutdown()
            worker.join(timeout=2)
    assert elsewhere == []
    assert mock.model_requests == [("/v1/models", "Bearer loopback-secret")]


def test_routes_without_a_ceiling_are_never_probed(tmp_path, mock_provider, monkeypatch):
    other = providers.byok_selection("chat-completions", mock_provider.url + "/v1", "gpt-oss-120b")
    monkeypatch.setenv(providers.credential_name(other), "k")
    mock_provider.models = _models({"id": "gpt-oss-120b", "max_input_tokens": 262144})
    store = Store(tmp_path)
    assert route_context.observe(store, other) is None and route_context.refresh(store, other) is None
    assert mock_provider.model_requests == []
    assert store.get("model_contexts", digest(other)) is None


# Settings and binding


@pytest.mark.parametrize("selection", OTHERS)
def test_other_routes_keep_byte_identical_settings_and_binding(tmp_path, keys, selection):
    store = Store(tmp_path)
    _record(store, selection, 262144)  # Even a hand-written record changes nothing here.
    settings = _new_session_settings(store, selection)
    assert settings == model_settings(selection)[0]
    assert settings["context_limit"] == settings["context_focus"] == 32768
    assert _binding(selection, settings) == PINNED[selection]
    assert route_context.session_ceiling(store, selection, {}) == 32768


def test_navigator_nemotron_raises_only_with_a_sufficient_record(tmp_path, keys):
    store = Store(tmp_path)
    assert _binding(NAVIGATOR, _new_session_settings(store, NAVIGATOR)) == PINNED[NAVIGATOR]
    for value in (65536, 131071, 10 ** 12, "131072"):
        _record(store, NAVIGATOR, value)
        assert _binding(NAVIGATOR, _new_session_settings(store, NAVIGATOR)) == PINNED[NAVIGATOR]
    store.put("model_contexts", digest(NAVIGATOR), {"selection": "openai:gpt-5", "reported_context": 131072})
    assert route_context.new_session_ceiling(store, NAVIGATOR) == 32768
    _record(store, NAVIGATOR, 131072)
    raised = _new_session_settings(store, NAVIGATOR)
    assert raised["context_limit"] == raised["context_focus"] == 131072
    assert _binding(NAVIGATOR, raised) != PINNED[NAVIGATOR]


def test_local_override_can_only_lower_the_route_limit(tmp_path, keys):
    store = Store(tmp_path)
    _record(store, NAVIGATOR, 131072)
    settings = _new_session_settings(store, NAVIGATOR)
    store.put("runtime", "context_limits", {NAVIGATOR: {"tokens": 65536}})
    assert limits(store, NAVIGATOR, settings, [])[0] == 65536
    store.put("runtime", "context_limits", {NAVIGATOR: {"tokens": 262144}})
    with pytest.raises(Blocked, match="context limit"):
        limits(store, NAVIGATOR, settings, [])


# The pin through real turns (fake runner, placeholder binary)


def ping() -> str:
    """Return a fixed value."""
    return "pong"


SPECS = Capabilities([ping]).specs


def _runner(seen):
    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        seen.append(tomllib.loads((kwargs["cwd"] / "agent.toml").read_text(encoding="utf-8")))
        result = {"messages": payload["messages"] + [{"role": "assistant", "content": "ready"}],
                  "events": [{"type": "done", "text": "ready"}], "stats": {"model_calls": 1}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return runner


def _turn(store, selection, seen, text="hello"):
    session = EginSession(store, "pinned", selection, "Be helpful", [ping], runner=_runner(seen))
    assert session.turn(text, max_steps=2)["text"] == "ready"
    return store.get("egin_sessions", "pinned")


def test_a_session_keeps_its_pinned_ceiling_when_the_record_changes(tmp_path, keys, binary):
    store = Store(tmp_path / "state")
    _record(store, NAVIGATOR, 262144)
    seen = []
    state = _turn(store, NAVIGATOR, seen)
    assert state["context_ceiling"] == 262144 and seen[-1]["context_limit"] == seen[-1]["context_focus"] == 262144
    binding = state["binding"]
    _record(store, NAVIGATOR, 32768)
    assert _turn(store, NAVIGATOR, seen, "again")["binding"] == binding
    store.path("model_contexts", digest(NAVIGATOR)).unlink()
    assert _turn(store, NAVIGATOR, seen, "third")["binding"] == binding
    assert [s["context_limit"] for s in seen] == [262144] * 3
    assert store.get("egin_sessions", "pinned")["context_usage"]["limit_tokens"] == 262144


def test_a_checkpoint_without_a_pin_keeps_its_binding(tmp_path, keys, binary, monkeypatch):
    store = Store(tmp_path / "state")
    seen = []
    # older-checkpoint-shaped: no pin. output-cap change pins an output cap on new sessions too, so create it without one.
    shipped = route_context.OUTPUT_LIMITS
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", {})
    state = _turn(store, NAVIGATOR, seen)
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", shipped)
    binding = state["binding"]
    # The binding is the older unpinned one for the shipped settings.
    del state["context_ceiling"]
    store.put("egin_sessions", "pinned", state)
    session = EginSession(store, "x", NAVIGATOR, "Be helpful", [])
    expected = digest([EGIN_REVISION, egin_runtime.verified_binary(store)[1], NAVIGATOR,
                       model_settings(NAVIGATOR)[0], session.instructions, SPECS])
    assert binding == expected
    _record(store, NAVIGATOR, 262144)
    after = _turn(store, NAVIGATOR, seen, "again")
    assert after["binding"] == binding and "context_ceiling" not in after
    assert [s["context_limit"] for s in seen] == [32768, 32768]
    # A new session after the record exists gets 131,072.
    fresh = EginSession(store, "fresh", NAVIGATOR, "Be helpful", [ping], runner=_runner(seen))
    fresh.turn("hello", max_steps=2)
    assert store.get("egin_sessions", "fresh")["context_ceiling"] == 262144 and seen[-1]["context_limit"] == 262144


@pytest.mark.parametrize("selection", OTHERS[:5])
def test_other_routes_turn_with_the_pre_change_binding(tmp_path, keys, binary, selection):
    store = Store(tmp_path / "state")
    _record(store, selection, 262144)
    seen = []
    state = _turn(store, selection, seen)
    expected = digest([EGIN_REVISION, egin_runtime.verified_binary(store)[1], selection,
                       model_settings(selection)[0],
                       EginSession(store, "x", selection, "Be helpful", []).instructions, SPECS])
    assert state["binding"] == expected and "context_ceiling" not in state
    assert seen[0]["context_limit"] == 32768


# Budget


def test_budget_bytes_per_token_depend_on_the_raised_ceiling(tmp_path):
    store = Store(tmp_path)
    specs = [{"name": "x" * 100}]
    spec_bytes = len(b'[{"name":"' + b"x" * 100 + b'"}]')
    assert limits(store, "a:b", {"context_limit": 32768}, specs) == (
        32768, (32768 - 4096) * 3 - spec_bytes - 1024)
    assert limits(store, "a:b", {}, specs)[1] == (32768 - 4096) * 3 - spec_bytes - 1024
    assert limits(store, "a:b", {"context_limit": 131072}, specs) == (
        131072, (131072 - 4096) * 7 // 4 - spec_bytes - 1024)
    # Raised session lowered locally keeps the calibrated count.
    store.put("runtime", "context_limits", {"a:b": {"tokens": 32768}})
    assert limits(store, "a:b", {"context_limit": 131072}, [])[1] == (32768 - 4096) * 7 // 4 - 2 - 1024
    # Numeric data averaging 1.75 bytes per token, tool definitions included, fits the limit
    # minus the reply reserve on a raised session.
    budget = limits(Store(tmp_path / "b"), "a:b", {"context_limit": 131072}, specs)[1]
    assert (budget + spec_bytes) / 1.75 <= 131072 - 4096


def test_a_60kb_prose_request_still_fits_a_32k_route(tmp_path):
    store = Store(tmp_path)
    window = limits(store, "ollama-local:fixture", dict(SHIPPED), [{"name": "tool"}])
    state = {"id": "s", "binding": "b", "messages": [], "events": [], "stats": {},
             "pending_message": "word " * 12000, "turn_event_start": 0}
    step = prepare_step(store, "s", state, window, "instructions")
    assert step["message"] == "word " * 12000
    assert state["context_usage"]["compactions"] == 0


# Banner, setup and model-check


def test_banner_shows_the_session_or_new_session_limit(tmp_path, keys):
    store = Store(tmp_path)
    assert chat_banner.context(store, model=NAVIGATOR, session="s-new") == ["32,768-token limit  |  new session"]
    _record(store, NAVIGATOR, 262144)
    assert chat_banner.context(store, model=NAVIGATOR, session="s-new") == ["262,144-token limit  |  new session"]
    for pin, shown in ((None, "32,768"), (131072, "131,072")):
        state = {"messages": [{"role": "user", "content": "x"}]}
        if pin:
            state["context_ceiling"] = pin
        store.put("egin_sessions", "cp", state)
        assert chat_banner.context(store, model=NAVIGATOR, session="s", egin_session="cp") == [
            shown + "-token limit  |  usage not recorded yet"]


def test_setup_reports_the_field_value_and_outcome(tmp_path, loopback, capsys):
    from amazonia.setup_steps import context_step
    selection, mock = loopback
    store = Store(tmp_path)
    mock.models = {"object": "list", "data": [dict(NAVIGATOR_ROW)]}
    assert context_step(store, selection) == "done: 131,072-token limit"
    out = capsys.readouterr().out
    assert "max_input_tokens = 262,144" in out and "raised to 131,072" in out and "new sessions" in out
    assert "Existing sessions keep" in out and max(map(len, out.splitlines())) <= 100
    mock.models = 500
    assert context_step(store, selection) == "done: 131,072-token limit"
    assert "previous record is kept" in capsys.readouterr().out


def test_setup_keeps_32k_when_the_probe_fails(tmp_path, loopback, capsys):
    from amazonia.setup_steps import context_step
    selection, mock = loopback
    mock.models = 500
    assert context_step(Store(tmp_path), selection) == "done: 32,768-token limit"
    out = capsys.readouterr().out
    assert "kept at 32,768" in out and "HTTP 500" in out


def test_model_check_confirms_external_first_then_refreshes_and_copies(tmp_path, loopback, monkeypatch):
    selection, mock = loopback
    mock.models = {"object": "list", "data": [dict(NAVIGATOR_ROW)]}
    store = Store(tmp_path)
    with pytest.raises(Blocked, match="allow-external"):
        model_probe.probe(store, selection)
    assert mock.model_requests == []
    isolated = []

    class Session:
        def __init__(self, store, *args, **kwargs):
            isolated.append(store.get("model_contexts", digest(selection)))

        def turn(self, *args, **kwargs):
            raise Blocked("no model call in this test")

    monkeypatch.setattr(model_probe, "EginSession", Session)
    result = model_probe.probe(store, selection, allow_external=True)
    assert result["status"] == "unconfirmed" and len(mock.model_requests) == 1
    assert result["context"]["new_session_ceiling"] == 131072
    assert result["context"]["reported_field"] == "max_input_tokens"
    assert isolated[0]["reported_context"] == 262144


# Pins survive CEILINGS changes; corrupt pins block


@pytest.mark.parametrize("pinned", [65536, 262144])
def test_a_valid_pin_survives_a_change_to_ceilings(tmp_path, keys, binary, monkeypatch, pinned):
    store = Store(tmp_path / "state")
    monkeypatch.setitem(route_context.CEILINGS, NAVIGATOR, pinned)
    _record(store, NAVIGATOR, 262144)
    seen = []
    state = _turn(store, NAVIGATOR, seen)
    assert state["context_ceiling"] == pinned and seen[-1]["context_limit"] == pinned
    binding = state["binding"]
    monkeypatch.setitem(route_context.CEILINGS, NAVIGATOR, 131072)
    assert _turn(store, NAVIGATOR, seen, "again")["binding"] == binding
    monkeypatch.delitem(route_context.CEILINGS, NAVIGATOR)
    assert _turn(store, NAVIGATOR, seen, "third")["binding"] == binding
    assert [s["context_limit"] for s in seen] == [pinned] * 3
    assert route_context.session_ceiling(store, NAVIGATOR, {"context_ceiling": pinned}) == pinned


@pytest.mark.parametrize("pinned", [131072.0, "131072", True, None, 10 ** 12, 1024])
def test_a_corrupt_pin_blocks_instead_of_changing_the_binding(tmp_path, keys, binary, pinned):
    store = Store(tmp_path / "state")
    seen = []
    state = _turn(store, NAVIGATOR, seen)
    state["context_ceiling"] = pinned
    store.put("egin_sessions", "pinned", state)
    with pytest.raises(Blocked, match="Corrupt checkpoint context pin"):
        _turn(store, NAVIGATOR, seen, "again")
    assert len(seen) == 1


# A Home checkpoint generated by the release before the context ceiling was pinned (tests/fixtures/r38_p31_generate.py)


@pytest.mark.parametrize("record", [None, 262144])
def test_previous_release_navigator_home_checkpoint_keeps_32k(home, keys, binary, monkeypatch, record):
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    fixture = json.loads((Path(__file__).parents[1] / "fixtures" /
                          "r38-p31-previous-release-navigator-home.json").read_text(encoding="utf-8"))
    assert fixture["selection"] == NAVIGATOR and "context_ceiling" not in fixture["state"]
    session = fixture["session"]
    home.store.put("egin_sessions", session, fixture["state"])
    if record:
        monkeypatch.setattr(route_context, "_request",
                            lambda url, headers, **kwargs: {"object": "list", "data": [dict(NAVIGATOR_ROW)]})
        assert route_context.refresh(home.store, NAVIGATOR)["new_session_ceiling"] == 262144
    seen = []
    agent = EginSession(home.store, session, NAVIGATOR, "", create_tools(home, Actions(home), "s-fixture"),
                        local_session=True, runner=_runner(seen))
    # the schema and prompt updates changed the Home specs and prompt; migration code updates this settled checkpoint
    # (home_migration). Its settings, and so its 32k ceiling without an output cap, are kept.
    assert agent.turn("Fixture follow-up: anything new?", max_steps=2)["text"] == "ready"
    after = home.store.get("egin_sessions", session)
    assert after["previous_definition"]["binding"] == fixture["state"]["binding"] != after["binding"]
    assert after["previous_definition"]["release"] == "R37"
    assert "context_ceiling" not in after and "output_limit" not in after
    assert seen[0]["context_limit"] == seen[0]["context_focus"] == 32768 and "max_tokens" not in seen[0]
    assert after["context_usage"]["limit_tokens"] == 32768
