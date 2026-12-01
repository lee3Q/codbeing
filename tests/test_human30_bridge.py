from __future__ import annotations

import http.client
import io
import json
import socket
import statistics
import sys
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import pytest

from codbeing import (
    BRIDGE_PROTOCOL,
    BRIDGE_SCHEMA,
    BRIDGE_VERSION,
    BridgeProtocolError,
    HUMAN30_BRIDGE_SCHEMA,
    HUMAN30_SIZE,
    Human30Cohort,
    default_human30_personas,
    encode_bridge_response,
    load_bridge_request,
    make_bridge_http_server,
    run_bridge_request,
)
import codbeing.bridge as bridge_module


def _request(**overrides):
    payload = {
        "protocol": BRIDGE_PROTOCOL,
        "version": BRIDGE_VERSION,
        "operation": "cohort_round",
        "seed": 11,
        "round_index": 0,
        "stochastic": False,
        "environment": {"information_asymmetry": 0.4},
        "offer": {"price": 0.6, "value": 1.0},
    }
    payload.update(overrides)
    return payload


def test_schema_and_default_cohort_are_public_and_deterministic() -> None:
    assert BRIDGE_SCHEMA is HUMAN30_BRIDGE_SCHEMA
    assert HUMAN30_BRIDGE_SCHEMA["required"] == ["protocol", "version", "operation", "environment"]
    first = default_human30_personas(5)
    second = default_human30_personas(5)
    assert len(first) == HUMAN30_SIZE == 30
    assert [persona.to_dict() for persona in first] == [persona.to_dict() for persona in second]
    assert len({persona.base_willingness_to_pay for persona in first}) > 1


def test_cohort_round_returns_thirty_results_and_round_state() -> None:
    response = run_bridge_request(_request())
    assert response["operation"] == "cohort_round"
    assert len(response["results"]) == HUMAN30_SIZE
    assert response["summary"]["cohort_size"] == HUMAN30_SIZE
    assert sum(response["summary"]["decision_counts"].values()) == HUMAN30_SIZE
    assert len(response["cohort"]["memories"]) == HUMAN30_SIZE
    assert encode_bridge_response(response).endswith("\n")
    assert json.loads(encode_bridge_response(response))["results"] == response["results"]


def test_cohort_round_is_replayable_and_memory_changes_state() -> None:
    first = run_bridge_request(_request())
    replay = run_bridge_request(_request())
    assert first == replay

    observed = _request(
        observations=[
            {"persona_id": "human30-01", "promise_broken": True, "defect_observed": True}
        ]
    )
    changed = run_bridge_request(observed)
    first_memory = first["cohort"]["memories"][0]
    changed_memory = changed["cohort"]["memories"][0]
    assert changed_memory["broken_promise_memory"] > first_memory["broken_promise_memory"]
    assert changed_memory["defect_memory"] > first_memory["defect_memory"]

    continued = run_bridge_request(
        _request(
            round_index=1,
            cohort={
                "personas": changed["cohort"]["personas"],
                "memories": changed["cohort"]["memories"],
            },
        )
    )
    assert continued["round_index"] == 1
    assert continued["cohort"]["memories"][0] == changed_memory


def test_single_judgment_and_validation_errors() -> None:
    response = run_bridge_request(
        _request(operation="single_judgment", persona={"persona_id": "one"})
    )
    assert response["operation"] == "single_judgment"
    assert response["result"]["persona_id"] == "one"
    with pytest.raises(BridgeProtocolError, match="missing required"):
        run_bridge_request({})
    with pytest.raises(BridgeProtocolError, match="exactly 30"):
        run_bridge_request(_request(personas=[]))
    with pytest.raises(BridgeProtocolError, match="duplicate"):
        run_bridge_request(
            _request(personas=[default_human30_personas()[0].to_dict()] * HUMAN30_SIZE)
        )
    with pytest.raises(BridgeProtocolError, match="JSON-compatible"):
        run_bridge_request(_request(extra=float("nan")))


def test_json_duplicate_keys_are_rejected() -> None:
    request = (
        '{"protocol":"'
        + BRIDGE_PROTOCOL
        + '","version":1,"operation":"single_judgment",'
        + '"environment":{},"environment":{}}'
    )
    with pytest.raises(BridgeProtocolError, match="duplicate JSON object key"):
        bridge_module._decode_json(request)


def test_stateful_cohort_observations_validate_personas_and_flags() -> None:
    cohort = Human30Cohort.create(seed=1)
    with pytest.raises(BridgeProtocolError, match="unknown observation"):
        cohort.round({}, observations=[{"persona_id": "missing"}])
    with pytest.raises(BridgeProtocolError, match="flags"):
        cohort.round({}, observations=[{"persona_id": "human30-01", "promise_broken": 1}])
    unknown_memory = cohort.to_dict()["memories"]
    unknown_memory[0] = {"persona_id": "missing"}
    with pytest.raises(BridgeProtocolError, match="unknown memory"):
        cohort.restore_memories(unknown_memory)
    with pytest.raises(BridgeProtocolError, match="exactly 30"):
        cohort.restore_memories([])
    with pytest.raises(BridgeProtocolError, match="duplicate observation"):
        cohort.round(
            {},
            observations=[
                {"persona_id": "human30-01", "promise_broken": True},
                {"persona_id": "human30-01", "defect_observed": True},
            ],
        )
    assert cohort.to_dict()["memories"][0]["broken_promise_memory"] == 0.0


def test_bridge_rejects_bad_utf8_and_applies_observations_atomically(tmp_path) -> None:
    request_file = tmp_path / "request.json"
    request_file.write_bytes(b"{\xff")
    with pytest.raises(BridgeProtocolError, match="UTF-8"):
        load_bridge_request(request_file)

    cohort = Human30Cohort.create(seed=1)
    with pytest.raises(BridgeProtocolError, match="unknown observation"):
        cohort.round(
            {},
            observations=[
                {"persona_id": "human30-01", "promise_broken": True},
                {"persona_id": "missing"},
            ],
        )
    assert cohort.to_dict()["memories"][0]["broken_promise_memory"] == 0.0

    invalid_boolean_memory = cohort.to_dict()["memories"]
    invalid_boolean_memory[0] = {
        "persona_id": "human30-01",
        "broken_promise_memory": True,
    }
    with pytest.raises(BridgeProtocolError, match="finite"):
        cohort.restore_memories(invalid_boolean_memory)

    invalid_large_memory = cohort.to_dict()["memories"]
    invalid_large_memory[0] = {
        "persona_id": "human30-01",
        "broken_promise_memory": 0.8,
    }
    invalid_large_memory[1] = {
        "persona_id": "human30-02",
        "defect_memory": 10**10000,
    }
    with pytest.raises(BridgeProtocolError, match="finite number") as error:
        cohort.restore_memories(invalid_large_memory)
    assert "memory.defect_memory must be a finite number" in str(error.value)
    assert cohort.to_dict()["memories"][0]["broken_promise_memory"] == 0.0


def test_file_requests_are_bounded_and_cohort_identity_cannot_be_mixed(tmp_path) -> None:
    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b"{" + b"a" * bridge_module.MAX_REQUEST_BYTES)
    with pytest.raises(BridgeProtocolError, match="1 MiB limit"):
        load_bridge_request(oversized)

    first = run_bridge_request(_request())
    mismatched_personas = list(first["cohort"]["personas"])
    mismatched_personas[0] = dict(mismatched_personas[0], risk_aversion=0.0)
    with pytest.raises(BridgeProtocolError, match="personas and cohort.personas must match"):
        run_bridge_request(
            _request(
                cohort=first["cohort"],
                personas=mismatched_personas,
            )
        )
    with pytest.raises(BridgeProtocolError, match="cohort.seed"):
        run_bridge_request(
            _request(
                seed=12,
                cohort=first["cohort"],
            )
        )


def test_text_stdin_request_limit_is_measured_after_utf8_encoding(monkeypatch) -> None:
    prefix = (
        '{"protocol":"' + BRIDGE_PROTOCOL
        + '\",\"version\":1,\"operation\":\"single_judgment\",'
        + '\"environment\":{\"label\":\"'
    )
    payload = prefix + "é" * ((bridge_module.MAX_REQUEST_BYTES - len(prefix) - 4) // 2 + 1) + '"}}'
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))

    with pytest.raises(BridgeProtocolError, match="1 MiB limit"):
        load_bridge_request("-")


def test_stdin_request_source_must_return_bytes_or_text(monkeypatch) -> None:
    class InvalidInput:
        def read(self, limit):
            return object()

    monkeypatch.setattr(sys, "stdin", InvalidInput())

    with pytest.raises(BridgeProtocolError, match="request body must be bytes"):
        load_bridge_request("-")


def test_http_health_routes_and_endpoint_operation_contract() -> None:
    server = make_bridge_http_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        connection = http.client.HTTPConnection(host, port, timeout=5)
        connection.request("GET", "/healthz?check=1")
        health = connection.getresponse()
        assert health.status == 200
        assert json.loads(health.read())["status"] == "ok"

        body = json.dumps(_request()).encode()
        connection.request("POST", "/v1/cohort/round", body=body, headers={"Content-Type": "application/json"})
        cohort_response = connection.getresponse()
        assert cohort_response.status == 200
        assert len(json.loads(cohort_response.read())["results"]) == HUMAN30_SIZE

        connection.request("POST", "/v1/judgment", body=body, headers={"Content-Type": "application/json"})
        mismatch = connection.getresponse()
        assert mismatch.status == 400
        assert "endpoint requires operation" in json.loads(mismatch.read())["error"]

        connection.request("GET", "/missing")
        assert connection.getresponse().status == 404
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_rejects_integer_conversion_overflow_as_bad_request() -> None:
    server = make_bridge_http_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        connection = http.client.HTTPConnection(host, port, timeout=5)
        body = (
            '{"protocol":"'
            + BRIDGE_PROTOCOL
            + '","version":1,"operation":"single_judgment",'
            + '"environment":{},"seed":'
            + "1" * 5000
            + "}"
        ).encode()
        connection.request("POST", "/v1/judgment", body=body)
        response = connection.getresponse()
        assert response.status == 400
        assert "invalid JSON" in json.loads(response.read())["error"]
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_times_out_partial_bodies_and_releases_worker_slot() -> None:
    server = make_bridge_http_server(port=0, max_workers=1, request_timeout=0.05)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    partial = socket.create_connection((host, port), timeout=2)
    try:
        partial.sendall(
            b"POST /v1/judgment HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Length: 10\r\n"
            b"\r\n"
        )
        response = partial.recv(4096)
        assert b"408" in response
    finally:
        partial.close()

    try:
        connection = http.client.HTTPConnection(host, port, timeout=2)
        connection.request(
            "POST",
            "/v1/judgment",
            body=json.dumps(_request(operation="single_judgment")).encode(),
        )
        assert connection.getresponse().status == 200
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_stress_bounds_workers_tail_latency_and_request_memory() -> None:
    max_workers = 4
    server = make_bridge_http_server(port=0, max_workers=max_workers, request_timeout=1.0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    payload = json.dumps(_request(operation="single_judgment")).encode()

    def send_request() -> tuple[int, float, dict]:
        started = time.perf_counter()
        connection = http.client.HTTPConnection(host, port, timeout=5)
        try:
            connection.request(
                "POST",
                "/v1/judgment",
                body=payload,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            body = json.loads(response.read())
            return response.status, time.perf_counter() - started, body
        finally:
            connection.close()

    tracemalloc.start()
    try:
        with ThreadPoolExecutor(max_workers=16) as pool:
            responses = list(pool.map(lambda _: send_request(), range(64)))
        current, peak_bytes = tracemalloc.get_traced_memory()
        assert current >= 0
        assert peak_bytes < 64 * 1024 * 1024
        assert {status for status, _, _ in responses} <= {200, 503}
        assert any(status == 200 for status, _, _ in responses)
        for status, _, response in responses:
            if status == 200:
                assert response["operation"] == "single_judgment"
            else:
                assert response == {"error": "server busy"}
        p95 = statistics.quantiles([elapsed for _, elapsed, _ in responses], n=20)[18]
        assert p95 < 5.0
        assert server.active_workers == 0
        assert server.peak_workers <= max_workers
    finally:
        tracemalloc.stop()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_worker_slot_is_released_before_socket_shutdown(monkeypatch) -> None:
    shutdown_started = threading.Event()
    allow_shutdown = threading.Event()
    server = make_bridge_http_server(port=0, max_workers=1)
    original_shutdown = server.shutdown_request

    def delayed_shutdown(request):
        shutdown_started.set()
        assert allow_shutdown.wait(timeout=2)
        original_shutdown(request)

    monkeypatch.setattr(server, "shutdown_request", delayed_shutdown)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    connection = http.client.HTTPConnection(host, port, timeout=2)
    try:
        connection.request(
            "POST",
            "/v1/judgment",
            body=json.dumps(_request(operation="single_judgment")).encode(),
        )
        assert connection.getresponse().status == 200
        assert shutdown_started.wait(timeout=2)
        assert server.active_workers == 0
    finally:
        allow_shutdown.set()
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_unexpected_handler_failure_is_a_sanitized_server_error(monkeypatch, capsys) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("secret implementation detail")

    monkeypatch.setattr(bridge_module, "run_bridge_request", fail)
    server = make_bridge_http_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    connection = http.client.HTTPConnection(host, port, timeout=2)
    try:
        connection.request(
            "POST",
            "/v1/judgment",
            body=json.dumps(_request(operation="single_judgment")).encode(),
        )
        response = connection.getresponse()
        assert response.status == 500
        assert json.loads(response.read()) == {"error": "internal server error"}
        assert "secret implementation detail" not in capsys.readouterr().err
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_request_timeout_is_a_total_body_deadline() -> None:
    server = make_bridge_http_server(port=0, max_workers=1, request_timeout=0.05)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    connection = socket.create_connection((host, port), timeout=2)
    try:
        connection.sendall(
            b"POST /v1/judgment HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Length: 2\r\n"
            b"\r\n"
            b"{"
        )
        time.sleep(0.08)
        response = connection.recv(4096)
        assert b"408 Request Timeout" in response
        assert server.active_workers == 0
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_rejects_duplicate_content_length_headers() -> None:
    server = make_bridge_http_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    connection = socket.create_connection((host, port), timeout=2)
    try:
        connection.sendall(
            b"POST /v1/judgment HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Length: 2\r\n"
            b"Content-Length: 2\r\n"
            b"\r\n{}"
        )
        response = b""
        while b"Content-Length must appear exactly once" not in response:
            chunk = connection.recv(4096)
            if not chunk:
                break
            response += chunk
        assert b"400 Bad Request" in response
        assert b"Content-Length must appear exactly once" in response
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_worker_saturation_returns_retryable_service_unavailable(monkeypatch) -> None:
    started = threading.Event()
    original = bridge_module.run_bridge_request

    def slow_request(payload, *, expected_operation=None):
        started.set()
        time.sleep(0.5)
        return original(payload, expected_operation=expected_operation)

    monkeypatch.setattr(bridge_module, "run_bridge_request", slow_request)
    server = make_bridge_http_server(port=0, max_workers=1, request_timeout=5.0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    payload = json.dumps(_request(operation="single_judgment")).encode()
    first = http.client.HTTPConnection(host, port, timeout=2)
    second = http.client.HTTPConnection(host, port, timeout=2)
    try:
        first.request("POST", "/v1/judgment", body=payload)
        assert started.wait(timeout=1)
        started_at = time.perf_counter()
        second.request("POST", "/v1/judgment", body=payload)
        rejected = second.getresponse()
        assert time.perf_counter() - started_at < 1.0
        assert rejected.status == 503
        assert rejected.getheader("Retry-After") == "1"
        assert json.loads(rejected.read()) == {"error": "server busy"}
        assert first.getresponse().status == 200
    finally:
        first.close()
        second.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_rejects_unrepresentable_request_timeout() -> None:
    with pytest.raises(BridgeProtocolError, match="request_timeout"):
        make_bridge_http_server(port=0, request_timeout=10**10000)


def test_http_bridge_rejects_non_loopback_bindings_and_invalid_ports() -> None:
    with pytest.raises(BridgeProtocolError, match="loopback"):
        make_bridge_http_server(host="0.0.0.0", port=0)
    with pytest.raises(BridgeProtocolError, match="loopback"):
        make_bridge_http_server(host="::", port=0)
    with pytest.raises(BridgeProtocolError, match="0 to 65535"):
        make_bridge_http_server(port=65536)


@pytest.mark.parametrize("host", ["[127.0.0.1", "127.0.0.1]", "[::1", "::1]"])
def test_http_bridge_rejects_malformed_bracketed_hosts(host: str) -> None:
    with pytest.raises(BridgeProtocolError, match="loopback"):
        make_bridge_http_server(host=host, port=0)


def test_http_bridge_normalizes_whitespace_around_loopback_host() -> None:
    server = make_bridge_http_server(host=" 127.0.0.1 ", port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_http_bridge_binds_ipv6_loopback_when_requested() -> None:
    if not socket.has_ipv6:
        pytest.skip("IPv6 is unavailable")
    try:
        server = make_bridge_http_server(host="[::1]", port=0)
    except OSError as error:
        pytest.skip(f"IPv6 loopback is unavailable: {error}")
    try:
        assert server.address_family == socket.AF_INET6
        assert server.server_address[0] == "::1"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection("::1", server.server_address[1], timeout=2)
        try:
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            assert response.status == 200
            assert json.loads(response.read())["status"] == "ok"
        finally:
            connection.close()
            server.shutdown()
            thread.join(timeout=5)
    finally:
        server.server_close()
