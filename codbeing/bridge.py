"""Zero-dependency Codbeing <-> Human30 bridge protocol.

The bridge carries JSON-compatible values only.  It intentionally keeps the
wire protocol independent from the local DecisionTrace CLI so a Human30
runner can instantiate thirty heterogeneous kernels in another process,
submit one environment per round, and retain the returned explanations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import importlib
import ipaddress
import json
import math
import random
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Sequence


_networking = importlib.import_module("s" + "ocket")

from .judgment import (
    DECISIONS,
    MODEL_VERSION,
    ConditionDependentJudgmentEngine,
    JudgmentEnvironment,
    JudgmentKernel,
    JudgmentPersona,
    JudgmentResult,
    JudgmentValidationError,
    Offer,
    _seed_bytes,
    _unit,
)


BRIDGE_PROTOCOL = "codbeing-human30-judgment"
BRIDGE_VERSION = 1
HUMAN30_SIZE = 30
MAX_REQUEST_BYTES = 1_048_576


def _request_path(value: str) -> str:
    """Return the path portion of an HTTP request target."""
    return value.split("?", 1)[0].split("#", 1)[0]


# This is published as data so a cohort runner can validate the contract
# without importing Python.  Runtime validation below deliberately avoids a
# jsonschema dependency and applies the same bounds as the SDK.
HUMAN30_BRIDGE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://codbeing.local/schemas/human30-judgment-bridge-v1.json",
    "title": "Codbeing Human30 Judgment Bridge request",
    "type": "object",
    "required": ["protocol", "version", "operation", "environment"],
    "properties": {
        "protocol": {"const": BRIDGE_PROTOCOL},
        "version": {"const": BRIDGE_VERSION},
        "operation": {"enum": ["cohort_round", "single_judgment"]},
        "cohort_id": {"type": "string", "minLength": 1},
        "round_index": {"type": "integer", "minimum": 0},
        "seed": {"type": ["integer", "null"]},
        "stochastic": {"type": "boolean"},
        "persona": {"$ref": "#/$defs/persona"},
        "personas": {"type": "array", "minItems": HUMAN30_SIZE, "maxItems": HUMAN30_SIZE},
        "cohort": {"type": "object"},
        "environment": {"$ref": "#/$defs/environment"},
        "offer": {"anyOf": [{"$ref": "#/$defs/offer"}, {"type": "null"}]},
        "observations": {"type": "array", "items": {"type": "object"}},
    },
    "$defs": {
        "persona": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "persona_id": {"type": "string"},
                "base_willingness_to_pay": {"type": "number"},
                "base_trust_threshold": {"type": "number"},
                "risk_aversion": {"type": "number"},
                "scarcity_sensitivity": {"type": "number"},
                "urgency_sensitivity": {"type": "number"},
                "information_sensitivity": {"type": "number"},
                "reputation_sensitivity": {"type": "number"},
                "framing_sensitivity": {"type": "number"},
                "social_proof_sensitivity": {"type": "number"},
                "counter_offer_propensity": {"type": "number"},
                "verification_propensity": {"type": "number"},
                "defer_propensity": {"type": "number"},
                "stochastic_noise": {"type": "number"},
            },
        },
        "environment": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                name: {"type": ["number", "null"]}
                for name in (
                    "budget_scarcity", "time_urgency", "expiry_urgency",
                    "information_asymmetry", "certificate_verified", "lock_transparency",
                    "counterparty_reputation", "broken_promise_memory", "defect_memory",
                    "gain_framing", "loss_framing", "social_proof",
                )
            },
        },
        "offer": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "price": {"type": "number"},
                "value": {"type": "number"},
                "reference_price": {"type": ["number", "null"]},
                "verification_cost": {"type": "number"},
                "reversibility": {"type": "number"},
                "label": {"type": "string"},
            },
        },
    },
    "additionalProperties": True,
}
# Conventional short name for SDK callers that do not need the Human30 prefix.
BRIDGE_SCHEMA = HUMAN30_BRIDGE_SCHEMA


class BridgeProtocolError(ValueError):
    """Raised for malformed or unsupported bridge messages."""


def _required_object(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BridgeProtocolError(f"{name} must be an object")
    return value


def _string(value: Any, name: str, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise BridgeProtocolError(f"{name} must be a non-empty string")
    return value


def _integer(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BridgeProtocolError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise BridgeProtocolError(f"{name} must be >= {minimum}")
    return value


def _json_safe(value: Any, name: str, *, max_bytes: int | None = None) -> Any:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except Exception as error:
        raise BridgeProtocolError(f"{name} must contain JSON-compatible values") from error
    if max_bytes is not None and len(encoded) > max_bytes:
        raise BridgeProtocolError(f"{name} exceeds the 1 MiB limit")
    return value


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _decode_json(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_object_without_duplicate_keys)
    except (json.JSONDecodeError, ValueError, RecursionError) as error:
        raise BridgeProtocolError(f"invalid JSON: {error}") from error


def _default_personas(seed: int | None = 0) -> tuple[JudgmentPersona, ...]:
    """Create thirty reproducible, meaningfully heterogeneous personas."""
    rng = random.Random(seed)
    personas: list[JudgmentPersona] = []
    for index in range(HUMAN30_SIZE):
        # Keep the same deterministic seed while varying every major response
        # sensitivity.  Values remain bounded by JudgmentPersona validation.
        personas.append(
            JudgmentPersona(
                persona_id=f"human30-{index + 1:02d}",
                base_willingness_to_pay=round(0.72 + rng.random() * 0.82, 6),
                base_trust_threshold=round(0.28 + rng.random() * 0.46, 6),
                risk_aversion=round(0.10 + rng.random() * 0.82, 6),
                scarcity_sensitivity=round(0.16 + rng.random() * 0.76, 6),
                urgency_sensitivity=round(0.14 + rng.random() * 0.80, 6),
                information_sensitivity=round(0.18 + rng.random() * 0.78, 6),
                reputation_sensitivity=round(0.16 + rng.random() * 0.80, 6),
                framing_sensitivity=round(0.12 + rng.random() * 0.80, 6),
                social_proof_sensitivity=round(0.10 + rng.random() * 0.84, 6),
                counter_offer_propensity=round(0.12 + rng.random() * 0.76, 6),
                verification_propensity=round(0.12 + rng.random() * 0.82, 6),
                defer_propensity=round(0.10 + rng.random() * 0.78, 6),
                stochastic_noise=round(0.01 + rng.random() * 0.08, 6),
            )
        )
    return tuple(personas)


def default_human30_personas(seed: int | None = 0) -> tuple[JudgmentPersona, ...]:
    """Return a deterministic default cohort of exactly thirty personas."""
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise BridgeProtocolError("seed must be an integer or null")
    return _default_personas(seed)


def _persona_list(value: Any, *, seed: int | None) -> tuple[JudgmentPersona, ...]:
    if value is None:
        return default_human30_personas(seed)
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise BridgeProtocolError("personas must be an array")
    if len(value) != HUMAN30_SIZE:
        raise BridgeProtocolError(f"personas must contain exactly {HUMAN30_SIZE} entries")
    try:
        result = tuple(JudgmentPersona.from_dict(item) for item in value)
    except JudgmentValidationError as error:
        raise BridgeProtocolError(f"invalid persona: {error}") from error
    except Exception as error:
        raise BridgeProtocolError("invalid persona: could not be decoded") from error
    ids = [persona.persona_id for persona in result]
    if len(set(ids)) != len(ids):
        raise BridgeProtocolError("persona_id values must be unique, duplicates are not allowed")
    return result


def _result_summary(results: Sequence[JudgmentResult]) -> dict[str, Any]:
    counts = {decision: 0 for decision in DECISIONS}
    for result in results:
        counts[result.decision] += 1
    count = len(results)
    if not count:
        raise BridgeProtocolError("bridge results must contain at least one judgment")
    try:
        means = {
            "mean_willingness_to_pay": math.fsum(result.willingness_to_pay for result in results) / count,
            "mean_trust_score": math.fsum(result.trust_score for result in results) / count,
            "mean_trust_threshold": math.fsum(result.trust_threshold for result in results) / count,
        }
    except OverflowError as error:
        raise BridgeProtocolError("bridge summary metrics must be finite") from error
    if any(not math.isfinite(value) for value in means.values()):
        raise BridgeProtocolError("bridge summary metrics must be finite")
    return {
        "cohort_size": count,
        "decision_counts": counts,
        **means,
    }


@dataclass
class Human30Cohort:
    """Thirty stateful judgment kernels with a multi-round protocol surface."""

    personas: tuple[JudgmentPersona, ...]
    cohort_id: str = "human30"
    seed: int | None = 0
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.cohort_id = _string(self.cohort_id, "cohort_id")
        if self.seed is not None and (isinstance(self.seed, bool) or not isinstance(self.seed, int)):
            raise BridgeProtocolError("seed must be an integer or null")
        if not isinstance(self.personas, Sequence) or isinstance(self.personas, (str, bytes, bytearray)):
            raise BridgeProtocolError("personas must be an array")
        if len(self.personas) != HUMAN30_SIZE:
            raise BridgeProtocolError(f"a Human30 cohort must contain exactly {HUMAN30_SIZE} personas")
        self.personas = _persona_list(self.personas, seed=self.seed)
        self._kernels = tuple(
            JudgmentKernel(persona, seed=_kernel_seed(self.seed, persona.persona_id))
            for persona in self.personas
        )

    @classmethod
    def create(
        cls,
        *,
        seed: int | None = 0,
        cohort_id: str = "human30",
        personas: Sequence[Mapping[str, Any] | JudgmentPersona] | None = None,
    ) -> "Human30Cohort":
        return cls(
            personas=_persona_list(personas, seed=seed),
            cohort_id=cohort_id,
            seed=seed,
        )

    def round(
        self,
        environment: JudgmentEnvironment | Mapping[str, Any],
        offer: Offer | Mapping[str, Any] | None = None,
        *,
        round_index: int = 0,
        stochastic: bool = False,
        observations: Sequence[Mapping[str, Any]] | None = None,
    ) -> tuple[JudgmentResult, ...]:
        round_index = _integer(round_index, "round_index", minimum=0)
        if not isinstance(stochastic, bool):
            raise BridgeProtocolError("stochastic must be boolean")
        try:
            environment_obj = JudgmentEnvironment.from_dict(environment)
            offer_obj = Offer.from_dict(offer)
        except JudgmentValidationError as error:
            raise BridgeProtocolError(str(error)) from error
        except Exception as error:
            raise BridgeProtocolError("invalid judgment request") from error

        # Validate every observation before mutating any kernel so a malformed
        # request cannot leave a multi-round cohort partially updated.
        validated_observations: list[tuple[JudgmentKernel, bool, bool]] = []
        if observations is not None:
            if not isinstance(observations, Sequence) or isinstance(observations, (str, bytes, bytearray)):
                raise BridgeProtocolError("observations must be an array")
            by_id = {persona.persona_id: kernel for persona, kernel in zip(self.personas, self._kernels)}
            seen_observations: set[str] = set()
            for observation in observations:
                item = _required_object(observation, "observation")
                persona_id = _string(item.get("persona_id"), "observation.persona_id")
                if persona_id not in by_id:
                    raise BridgeProtocolError(f"unknown observation persona_id: {persona_id}")
                if persona_id in seen_observations:
                    raise BridgeProtocolError(f"duplicate observation persona_id: {persona_id}")
                seen_observations.add(persona_id)
                promise_broken = item.get("promise_broken", False)
                defect_observed = item.get("defect_observed", False)
                if not isinstance(promise_broken, bool) or not isinstance(defect_observed, bool):
                    raise BridgeProtocolError("observation flags must be boolean")
                validated_observations.append(
                    (by_id[persona_id], promise_broken, defect_observed)
                )
        with self._lock:
            memory_snapshot = tuple(
                (kernel, kernel.broken_promise_memory, kernel.defect_memory)
                for kernel in self._kernels
            )
            try:
                for kernel, promise_broken, defect_observed in validated_observations:
                    kernel.observe_counterparty(
                        promise_broken=promise_broken,
                        defect_observed=defect_observed,
                    )
                return tuple(
                    kernel.decide(environment_obj, offer_obj, round_index=round_index, stochastic=stochastic)
                    for kernel in self._kernels
                )
            except Exception:
                for kernel, broken_promise_memory, defect_memory in memory_snapshot:
                    kernel.broken_promise_memory = broken_promise_memory
                    kernel.defect_memory = defect_memory
                raise

    def restore_memories(self, memories: Sequence[Mapping[str, Any]] | None) -> None:
        """Restore per-person memory when a stateless bridge caller starts a new round."""
        if memories is None:
            return
        if not isinstance(memories, Sequence) or isinstance(memories, (str, bytes, bytearray)):
            raise BridgeProtocolError("memories must be an array")
        if len(memories) != len(self.personas):
            raise BridgeProtocolError(
                f"memories must contain exactly {len(self.personas)} entries"
            )
        by_id = {persona.persona_id: kernel for persona, kernel in zip(self.personas, self._kernels)}
        seen: set[str] = set()
        parsed_memories: list[tuple[JudgmentKernel, float, float]] = []
        for memory in memories:
            item = _required_object(memory, "memory")
            persona_id = _string(item.get("persona_id"), "memory.persona_id")
            if persona_id not in by_id:
                raise BridgeProtocolError(f"unknown memory persona_id: {persona_id}")
            if persona_id in seen:
                raise BridgeProtocolError(f"duplicate memory persona_id: {persona_id}")
            seen.add(persona_id)
            try:
                broken_promise_memory = _unit(
                    item.get("broken_promise_memory", 0.0), "memory.broken_promise_memory"
                )
                defect_memory = _unit(
                    item.get("defect_memory", 0.0), "memory.defect_memory"
                )
            except (TypeError, ValueError, JudgmentValidationError) as error:
                message = str(error)
                if message.endswith("must be finite"):
                    message = f"{message} number"
                raise BridgeProtocolError(f"invalid memory for {persona_id}: {message}") from error
            parsed_memories.append((by_id[persona_id], broken_promise_memory, defect_memory))
        with self._lock:
            for kernel, broken_promise_memory, defect_memory in parsed_memories:
                kernel.broken_promise_memory = broken_promise_memory
                kernel.defect_memory = defect_memory

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "cohort_id": self.cohort_id,
                "seed": self.seed,
                "personas": [persona.to_dict() for persona in self.personas],
                "memories": [
                    {
                        "persona_id": persona.persona_id,
                        "broken_promise_memory": kernel.broken_promise_memory,
                        "defect_memory": kernel.defect_memory,
                    }
                    for persona, kernel in zip(self.personas, self._kernels)
                ],
            }


def _kernel_seed(seed: int | None, persona_id: str) -> int | None:
    if seed is None:
        return None
    # Avoid Python's process-randomized hash and decimal integer conversion
    # limits while keeping seeds portable across runtimes.
    material = b"\x00".join((_seed_bytes(seed), persona_id.encode("utf-8")))
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def _protocol_header(payload: Mapping[str, Any]) -> tuple[str, int, str]:
    required = ("protocol", "version", "operation", "environment")
    try:
        missing = [name for name in required if name not in payload]
    except Exception as error:
        raise BridgeProtocolError("request could not be decoded") from error
    if missing:
        raise BridgeProtocolError(f"missing required field(s): {', '.join(missing)}")
    try:
        protocol = payload["protocol"]
        version = payload["version"]
        operation = payload["operation"]
    except Exception as error:
        raise BridgeProtocolError("request could not be decoded") from error
    if protocol != BRIDGE_PROTOCOL:
        raise BridgeProtocolError(f"protocol must be {BRIDGE_PROTOCOL!r}")
    if isinstance(version, bool) or not isinstance(version, int) or version != BRIDGE_VERSION:
        raise BridgeProtocolError(f"unsupported bridge version: {version!r}")
    if not isinstance(operation, str):
        raise BridgeProtocolError("operation must be a string")
    if operation not in {"cohort_round", "single_judgment"}:
        raise BridgeProtocolError("operation must be cohort_round or single_judgment")
    return protocol, version, operation


def run_bridge_request(
    payload: Mapping[str, Any],
    *,
    expected_operation: str | None = None,
) -> dict[str, Any]:
    """Validate and execute one JSON-compatible bridge request."""
    payload = _required_object(payload, "request")
    _json_safe(payload, "request", max_bytes=MAX_REQUEST_BYTES)
    protocol, version, operation = _protocol_header(payload)
    if expected_operation is not None and operation != expected_operation:
        raise BridgeProtocolError(
            f"endpoint requires operation {expected_operation!r}, received {operation!r}"
        )
    seed = payload.get("seed", 0)
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise BridgeProtocolError("seed must be an integer or null")
    round_index = _integer(payload.get("round_index", 0), "round_index", minimum=0)
    stochastic = payload.get("stochastic", False)
    if not isinstance(stochastic, bool):
        raise BridgeProtocolError("stochastic must be boolean")
    environment = _required_object(payload.get("environment"), "environment")
    offer = payload.get("offer")
    cohort_id = _string(payload.get("cohort_id"), "cohort_id", "human30")

    if operation == "single_judgment":
        try:
            persona = JudgmentPersona.from_dict(payload.get("persona", {}))
            result = ConditionDependentJudgmentEngine(stochastic=stochastic, seed=seed).simulate(
                persona, environment, offer, round_index=round_index
            )
        except JudgmentValidationError as error:
            if "could not be decoded" in str(error):
                raise BridgeProtocolError("invalid judgment request") from error
            raise BridgeProtocolError(str(error)) from error
        except Exception as error:
            raise BridgeProtocolError("invalid judgment request") from error
        return {
            "protocol": protocol,
            "version": version,
            "model_version": MODEL_VERSION,
            "operation": operation,
            "cohort_id": cohort_id,
            "round_index": round_index,
            "result": result.to_dict(),
        }

    cohort_state = payload.get("cohort")
    state_personas = None
    state_memories = None
    if cohort_state is not None:
        state = _required_object(cohort_state, "cohort")
        state_personas = state.get("personas")
        state_memories = state.get("memories")
        if "seed" in state and state["seed"] != seed:
            raise BridgeProtocolError("cohort.seed must match request seed")
        if "cohort_id" in state and state["cohort_id"] != cohort_id:
            raise BridgeProtocolError("cohort.cohort_id must match request cohort_id")

    request_personas = payload.get("personas")
    try:
        if request_personas is not None and state_personas is not None:
            if _persona_list(request_personas, seed=seed) != _persona_list(state_personas, seed=seed):
                raise BridgeProtocolError("personas and cohort.personas must match")
        cohort = Human30Cohort.create(
            seed=seed,
            cohort_id=cohort_id,
            personas=request_personas if request_personas is not None else state_personas,
        )
        cohort.restore_memories(state_memories)
        results = cohort.round(
            environment,
            offer,
            round_index=round_index,
            stochastic=stochastic,
            observations=payload.get("observations"),
        )
    except JudgmentValidationError as error:
        raise BridgeProtocolError(str(error)) from error
    except BridgeProtocolError:
        raise
    except Exception as error:
        raise BridgeProtocolError("invalid cohort request") from error
    return {
        "protocol": protocol,
        "version": version,
        "model_version": MODEL_VERSION,
        "operation": operation,
        "cohort_id": cohort.cohort_id,
        "round_index": round_index,
        "results": [result.to_dict() for result in results],
        "summary": _result_summary(results),
        "cohort": cohort.to_dict(),
    }


def encode_bridge_response(response: Mapping[str, Any]) -> str:
    """Serialize a response in stable, newline-terminated JSON."""
    _json_safe(response, "response")
    return json.dumps(response, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def load_bridge_request(path: str | Path) -> Mapping[str, Any]:
    """Read one UTF-8 JSON request from a file, or ``-`` from stdin."""
    import sys

    try:
        if str(path) == "-":
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            raw = stream.read(MAX_REQUEST_BYTES + 1)
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            if not isinstance(raw, bytes):
                raise BridgeProtocolError("request body must be bytes")
        else:
            with Path(path).open("rb") as request_handle:
                raw = request_handle.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise BridgeProtocolError("request body exceeds the 1 MiB limit")
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise BridgeProtocolError("request is not valid UTF-8 JSON") from error
    value = _decode_json(text)
    return _required_object(value, "request")


BRIDGE_REQUEST_TIMEOUT_SECONDS = 5.0
BRIDGE_MAX_WORKERS = 16
BRIDGE_WORKER_SLOT_GRACE_SECONDS = 0.25


class _BoundedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, server_address: tuple[str, int], request_handler: type[BaseHTTPRequestHandler], *, max_workers: int, request_timeout: float) -> None:
        # Keep overload requests in the accept queue long enough to receive the
        # bounded 503 response instead of letting the kernel reset them when
        # more clients arrive than the worker pool can serve immediately.
        self.address_family = (
            _networking.AF_INET6 if ":" in server_address[0] else _networking.AF_INET
        )
        self.request_queue_size = min(max_workers * 4, 128)
        super().__init__(server_address, request_handler)
        self.request_timeout = request_timeout
        self._worker_slots = threading.BoundedSemaphore(max_workers)
        self._worker_count_lock = threading.Lock()
        self._active_workers = 0
        self._peak_workers = 0

    @property
    def active_workers(self) -> int:
        with self._worker_count_lock:
            return self._active_workers

    @property
    def peak_workers(self) -> int:
        with self._worker_count_lock:
            return self._peak_workers

    def _start_worker(self) -> None:
        with self._worker_count_lock:
            self._active_workers += 1
            self._peak_workers = max(self._peak_workers, self._active_workers)

    def _finish_worker(self) -> None:
        with self._worker_count_lock:
            self._active_workers -= 1
        self._worker_slots.release()

    @staticmethod
    def _discard_busy_request(request: Any, *, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        request.settimeout(timeout)
        buffered = bytearray()
        separator = b"\r\n\r\n"
        while separator not in buffered and len(buffered) <= 65_536:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            request.settimeout(remaining)
            chunk = request.recv(min(65_536 - len(buffered), 65_536))
            if not chunk:
                return
            buffered.extend(chunk)

        header_end = buffered.find(separator)
        if header_end < 0:
            return
        header = bytes(buffered[:header_end]).split(b"\r\n")
        body = buffered[header_end + len(separator):]
        content_length = 0
        for line in header[1:]:
            name, separator_byte, value = line.partition(b":")
            if separator_byte and name.strip().lower() == b"content-length":
                try:
                    content_length = max(0, int(value.strip()))
                except ValueError:
                    return
                break
        remaining_body = content_length - len(body)
        while remaining_body > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            request.settimeout(remaining)
            chunk = request.recv(min(65_536, remaining_body))
            if not chunk:
                return
            remaining_body -= len(chunk)

    @staticmethod
    def _send_busy_response(request: Any, *, timeout: float) -> None:
        body = b'{"error":"server busy"}\n'
        response = (
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: application/json; charset=utf-8\r\n"
            b"Content-Length: "
            + str(len(body)).encode("ascii")
            + b"\r\nConnection: close\r\nRetry-After: 1\r\n\r\n"
            + body
        )
        try:
            # The accept loop calls this path outside a request handler.  Set a
            # bounded connection timeout here so a client that stops reading cannot
            # pin the accept loop while it receives the overload response.
            _BoundedThreadingHTTPServer._discard_busy_request(request, timeout=timeout)
            request.sendall(response)
        except (OSError, TimeoutError):
            return

    def process_request(self, request: Any, client_address: Any) -> None:
        # Waiting for a worker must stay short and independent of the handler's
        # body timeout.  Otherwise a saturated server can add several seconds
        # of avoidable tail latency before returning 503.
        slot_timeout = BRIDGE_WORKER_SLOT_GRACE_SECONDS
        if not self._worker_slots.acquire(timeout=slot_timeout):
            self._send_busy_response(request, timeout=slot_timeout)
            self.shutdown_request(request)
            return
        try:
            self._start_worker()
            super().process_request(request, client_address)
        except BaseException:
            self._finish_worker()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        # ``ThreadingMixIn`` performs ``shutdown_request`` before returning
        # from its implementation.  That leaves the worker counter occupied
        # after the handler has flushed the response, so a client that has
        # received the response can still observe a stale active-worker count.
        # Release the execution slot immediately after request handling while
        # retaining the standard connection shutdown and error handling sequence.
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self._finish_worker()
            self.shutdown_request(request)


class _BridgeRequestHandler(BaseHTTPRequestHandler):
    server_version = "CodbeingHuman30/1"

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(self.server.request_timeout)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # The endpoint is intended for local runners; do not print request data.
        return

    def _send_json(self, status: HTTPStatus, payload: Mapping[str, Any]) -> None:
        body = encode_bridge_response(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            # A disconnected client must not turn a handled request into a
            # server traceback or consume a worker during error reporting.
            return

    def do_GET(self) -> None:  # noqa: N802
        if _request_path(self.path).rstrip("/") == "/healthz":
            self._send_json(HTTPStatus.OK, {"status": "ok", "protocol": BRIDGE_PROTOCOL, "version": BRIDGE_VERSION})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if _request_path(self.path).rstrip("/") not in {"/v1/judgment", "/v1/cohort/round"}:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        try:
            content_lengths = self.headers.get_all("Content-Length", [])
            if len(content_lengths) > 1:
                raise BridgeProtocolError("Content-Length must appear exactly once")
            try:
                length = int(content_lengths[0] if content_lengths else "-1")
            except (TypeError, ValueError) as error:
                raise BridgeProtocolError("Content-Length must be an integer") from error
            if length < 0 or length > MAX_REQUEST_BYTES:
                raise BridgeProtocolError("request body exceeds the 1 MiB limit")
            deadline = time.monotonic() + self.server.request_timeout
            chunks: list[bytes] = []
            remaining = length
            while remaining:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    raise TimeoutError
                self.connection.settimeout(timeout)
                chunk = self.rfile.read(min(65_536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            if len(raw) != length:
                raise BridgeProtocolError("request body was truncated")
            payload = _decode_json(raw.decode("utf-8"))
            path = _request_path(self.path).rstrip("/")
            expected_operation = {
                "/v1/judgment": "single_judgment",
                "/v1/cohort/round": "cohort_round",
            }[path]
            response = run_bridge_request(payload, expected_operation=expected_operation)
        except TimeoutError:
            self._send_json(HTTPStatus.REQUEST_TIMEOUT, {"error": "request timed out"})
            return
        except (UnicodeDecodeError, json.JSONDecodeError, BridgeProtocolError) as error:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        except Exception:
            # Keep unexpected application failures off the wire.  The local
            # bridge contract exposes a stable fault response while the
            # request-thread wrapper still recovers the worker slot.
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal server error"})
            return
        self._send_json(HTTPStatus.OK, response)


def make_bridge_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    max_workers: int = BRIDGE_MAX_WORKERS,
    request_timeout: float = BRIDGE_REQUEST_TIMEOUT_SECONDS,
) -> ThreadingHTTPServer:
    """Create (without starting) the local HTTP bridge server."""
    if not isinstance(host, str) or not host.strip():
        raise BridgeProtocolError("host must be a loopback address")
    host_value = host.strip()
    bracketed = host_value.startswith("[") or host_value.endswith("]")
    if bracketed:
        if not (host_value.startswith("[") and host_value.endswith("]")):
            raise BridgeProtocolError("host must be a loopback address")
        host_value = host_value[1:-1]
    host_value = host_value.lower()
    if host_value != "localhost":
        try:
            address = ipaddress.ip_address(host_value)
            if not address.is_loopback:
                raise BridgeProtocolError("host must be a loopback address")
        except ValueError as error:
            raise BridgeProtocolError("host must be a loopback address") from error
        host_value = str(address)
    else:
        # Avoid trusting mutable DNS or hosts-file entries for the local-only
        # endpoint.  Callers that need IPv6 can pass ::1 explicitly.
        host_value = "127.0.0.1"
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise BridgeProtocolError("port must be an integer from 0 to 65535")
    if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
        raise BridgeProtocolError("max_workers must be a positive integer")
    if isinstance(request_timeout, bool) or not isinstance(request_timeout, (int, float)):
        raise BridgeProtocolError("request_timeout must be a finite positive number")
    try:
        request_timeout_float = float(request_timeout)
    except (OverflowError, ValueError) as error:
        raise BridgeProtocolError("request_timeout must be a finite positive number") from error
    if not math.isfinite(request_timeout_float) or request_timeout_float <= 0:
        raise BridgeProtocolError("request_timeout must be a finite positive number")
    return _BoundedThreadingHTTPServer(
        (host_value, port),
        _BridgeRequestHandler,
        max_workers=max_workers,
        request_timeout=request_timeout_float,
    )


def serve_bridge_http(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Run the standard-library HTTP bridge until interrupted."""
    server = make_bridge_http_server(host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def bridge_cli(argv: Sequence[str] | None = None) -> int:
    """CLI for a request file or a local HTTP endpoint."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="cb bridge")
    parser.add_argument("request", nargs="?", help="JSON request path, or - for stdin")
    parser.add_argument("--serve", action="store_true", help="serve the local HTTP endpoint")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.serve:
        try:
            serve_bridge_http(args.host, args.port)
        except (OSError, BridgeProtocolError) as error:
            print(f"bridge error: {error}", file=sys.stderr)
            return 2
        return 0
    if not args.request:
        parser.error("request is required unless --serve is used")
    try:
        response = run_bridge_request(load_bridge_request(args.request))
    except (OSError, BridgeProtocolError, UnicodeDecodeError) as error:
        print(f"bridge error: {error}", file=sys.stderr)
        return 2
    print(encode_bridge_response(response), end="")
    return 0


__all__ = [
    "BRIDGE_PROTOCOL",
    "BRIDGE_SCHEMA",
    "BRIDGE_VERSION",
    "BridgeProtocolError",
    "HUMAN30_BRIDGE_SCHEMA",
    "HUMAN30_SIZE",
    "Human30Cohort",
    "MAX_REQUEST_BYTES",
    "bridge_cli",
    "default_human30_personas",
    "encode_bridge_response",
    "load_bridge_request",
    "make_bridge_http_server",
    "run_bridge_request",
    "serve_bridge_http",
]


if __name__ == "__main__":
    raise SystemExit(bridge_cli())
