"""Validate independent JavaScript traces against native SlotScan evidence."""

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from web3 import Web3

from app.config import Settings
from app.models.errors import RPCError, TraceNotAvailableError
from app.services.web3_provider import Web3Provider

COMPACT_TRACER = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")


@dataclass(frozen=True)
class CompactTraceEvidence:
    writes: list[dict]
    sha3_operations: list[dict]
    observed_storage: dict[str, dict[str, str | None]]
    observed_storage_complete: bool
    evm_step_count: int


class TraceRPCClient:
    """Reject a comparison if the reference trace is unavailable or malformed."""

    def __init__(
        self,
        web3_provider: Web3Provider,
        settings: Settings | None = None,
    ):
        self.web3_provider = web3_provider
        limits = settings or Settings(_env_file=None)
        self.max_writes = limits.max_sstore_ops
        self.max_steps = limits.max_trace_steps
        self.max_sha3_ops = limits.max_trace_sha3_ops
        self.max_preimage_bytes = limits.max_trace_preimage_bytes
        self.max_prestate_accounts = limits.max_prestate_accounts
        self.max_prestate_storage_entries = limits.max_prestate_storage_entries

    async def execute_compact_trace(
        self,
        chain_id: int,
        tx_hash: str,
    ) -> CompactTraceEvidence:
        options = {"tracer": COMPACT_TRACER, "tracerConfig": self.tracer_config()}
        response = await self.web3_provider.make_request(
            chain_id, "debug_traceTransaction", [tx_hash, options]
        )
        if "error" in response:
            error = response["error"]
            message = error.get("message") if isinstance(error, dict) else None
            raise RPCError("debug_traceTransaction", message or "JS tracer rejected")
        return self._decode_compact_trace_result(response.get("result"))

    def tracer_config(self) -> dict[str, int]:
        return {
            "maxSteps": self.max_steps,
            "maxWrites": self.max_writes,
            "maxSha3Operations": self.max_sha3_ops,
            "maxPreimageBytes": self.max_preimage_bytes,
            "maxObservedStorage": self.max_prestate_storage_entries,
        }

    def _decode_compact_trace_result(
        self,
        result: Any,
    ) -> CompactTraceEvidence:
        if not isinstance(result, dict) or "fatal" not in result:
            raise ValueError("missing compact trace envelope")

        fatal = result["fatal"]
        if fatal is not None:
            if fatal in {
                "limit:steps",
                "limit:writes",
                "limit:sha3",
                "limit:preimage_bytes",
            }:
                raise TraceNotAvailableError("Trace exceeds configured limits")
            if fatal == "tracer:exception":
                raise ValueError("tracer callback failed")
            raise ValueError("unknown tracer fatal marker")

        executable = result.get("executable")
        if not isinstance(executable, bool):
            raise ValueError("invalid executable marker")
        step_count = self._strict_int(result.get("stepCount"), "stepCount")
        hook_enters = self._strict_int(result.get("hookEnters"), "hookEnters")
        hook_exits = self._strict_int(result.get("hookExits"), "hookExits")
        if step_count > self.max_steps:
            raise TraceNotAvailableError("Trace exceeds the configured step limit")
        if hook_enters != hook_exits:
            raise ValueError("unbalanced call hooks")

        frame_stack = result.get("frameStack")
        writes_value = result.get("writes")
        sha3s_value = result.get("sha3s")
        frames_value = result.get("frames")
        observed_storage_complete = result.get("observedStorageComplete")
        if not isinstance(observed_storage_complete, bool):
            raise ValueError("invalid observed-storage completeness marker")
        observed_storage = self._validate_observed_storage(
            result.get("observedStorage")
        )
        if not all(
            isinstance(value, list)
            for value in (frame_stack, writes_value, sha3s_value, frames_value)
        ):
            raise ValueError("compact trace collections must be arrays")

        if not executable:
            if (
                step_count != 0
                or hook_enters != 0
                or frame_stack
                or writes_value
                or sha3s_value
                or frames_value
                or observed_storage
                or not observed_storage_complete
            ):
                raise ValueError("no-op trace contains executable evidence")
            return CompactTraceEvidence(
                writes=[],
                sha3_operations=[],
                observed_storage={},
                observed_storage_complete=True,
                evm_step_count=0,
            )
        if frame_stack != [0]:
            raise ValueError("final frame stack is not root-only")
        if step_count == 0:
            raise ValueError("executable trace has no execution steps")
        last_op = result.get("lastOp")
        if not isinstance(last_op, str) or not last_op or len(last_op) > 64:
            raise ValueError("invalid final opcode")
        self._strict_int(result.get("lastDepth"), "lastDepth")

        frames = self._validate_compact_frames(frames_value)
        writes = self._validate_and_flatten_writes(
            writes_value,
            frames,
            step_count,
        )
        sha3s = self._validate_compact_sha3s(sha3s_value)
        self._validate_reduced_frame_graph(frames, writes)
        persistent_write_keys = {
            (write["address"], write["slot"])
            for write in writes
            if write["namespace"] == "persistent"
        }
        observed_keys = {
            (address, slot)
            for address, storage in observed_storage.items()
            for slot in storage
        }
        if observed_storage_complete:
            if any(
                value is None
                for storage in observed_storage.values()
                for value in storage.values()
            ):
                raise ValueError("complete observed storage contains null values")
            if not persistent_write_keys.issubset(observed_keys):
                raise ValueError(
                    "complete observed storage omitted a persistent write key"
                )

        return CompactTraceEvidence(
            writes=writes,
            sha3_operations=sha3s,
            observed_storage=observed_storage,
            observed_storage_complete=observed_storage_complete,
            evm_step_count=step_count,
        )

    def _validate_observed_storage(
        self,
        observed_value: Any,
    ) -> dict[str, dict[str, str | None]]:
        if not isinstance(observed_value, dict):
            raise ValueError("observed storage must be an object")
        observed: dict[str, dict[str, str | None]] = {}
        count = 0
        for raw_address, raw_storage in observed_value.items():
            if len(observed) >= self.max_prestate_accounts:
                raise TraceNotAvailableError(
                    "Trace exceeds the configured observed-account limit"
                )
            address = self._strict_address(
                raw_address,
                "observed_storage.address",
            )
            if address in observed:
                raise ValueError("duplicate observed-storage address")
            if not isinstance(raw_storage, dict):
                raise ValueError("observed account storage must be an object")
            if not raw_storage:
                raise ValueError("observed account storage must not be empty")
            storage: dict[str, str | None] = {}
            for raw_slot, raw_value in raw_storage.items():
                if not isinstance(raw_slot, str) or not re.fullmatch(
                    r"0x[0-9a-fA-F]{64}",
                    raw_slot,
                ):
                    raise ValueError("observed storage slot must be exactly 32 bytes")
                slot = raw_slot.lower()
                if slot in storage:
                    raise ValueError("duplicate observed-storage slot")
                if raw_value is None:
                    value = None
                elif isinstance(raw_value, str) and re.fullmatch(
                    r"0x[0-9a-fA-F]{64}",
                    raw_value,
                ):
                    value = raw_value.lower()
                else:
                    raise ValueError(
                        "observed storage value must be null or exactly 32 bytes"
                    )
                storage[slot] = value
                count += 1
                if count > self.max_prestate_storage_entries:
                    raise TraceNotAvailableError(
                        "Trace exceeds the configured observation limit"
                    )
            observed[address] = storage
        return observed

    def _validate_compact_frames(
        self,
        frames_value: list[Any],
    ) -> dict[int, dict]:
        frames: dict[int, dict] = {}
        allowed_types = {
            "ROOT",
            "CALL",
            "STATICCALL",
            "DELEGATECALL",
            "CALLCODE",
            "CREATE",
            "CREATE2",
        }
        for raw in frames_value:
            if not isinstance(raw, dict):
                raise ValueError("frame must be an object")
            frame_id = self._strict_int(raw.get("id"), "frame.id")
            if frame_id in frames:
                raise ValueError("duplicate frame id")
            parent_id = raw.get("parent_id")
            if parent_id is not None:
                parent_id = self._strict_int(parent_id, "frame.parent_id")
            frame_type = raw.get("type")
            if frame_type not in allowed_types:
                raise ValueError("unsupported frame type")
            depth = self._strict_int(raw.get("depth"), "frame.depth")
            storage = self._strict_address(
                raw.get("storage_address"),
                "frame.storage_address",
            )
            requested = self._strict_address(
                raw.get("requested_code_address"),
                "frame.requested_code_address",
            )
            target_confirmed = raw.get("target_confirmed")
            faulted = raw.get("faulted")
            completion_validated = raw.get("completion_validated")
            if not all(
                isinstance(value, bool)
                for value in (target_confirmed, faulted, completion_validated)
            ):
                raise ValueError("frame evidence flags must be booleans")
            if not target_confirmed:
                raise ValueError("returned frame target was not confirmed")
            outcome = raw.get("outcome")
            if outcome not in {"succeeded", "failed"}:
                raise ValueError("frame outcome is not terminal")
            exit_error = raw.get("exit_error")
            if exit_error is not None and (
                not isinstance(exit_error, str) or len(exit_error) > 4096
            ):
                raise ValueError("invalid frame exit error")

            attribution = raw.get("code_attribution")
            source = raw.get("code_source")
            designator = raw.get("code_designator")
            code_address = raw.get("code_address")
            if attribution == "exact":
                code_address = self._strict_address(
                    code_address,
                    "frame.code_address",
                )
                if source == "direct":
                    if code_address != requested or designator is not None:
                        raise ValueError("invalid direct code resolution")
                elif source == "eip7702":
                    if (
                        not isinstance(designator, str)
                        or not re.fullmatch(r"0xef0100[0-9a-fA-F]{40}", designator)
                        or code_address != "0x" + designator[8:].lower()
                    ):
                        raise ValueError("invalid EIP-7702 code resolution")
                    designator = designator.lower()
                else:
                    raise ValueError("invalid exact code source")
            elif attribution == "unknown":
                if (
                    code_address is not None
                    or source != "unknown"
                    or designator is not None
                ):
                    raise ValueError("invalid unknown code resolution")
            else:
                raise ValueError("invalid code attribution")

            completion_word = raw.get("completion_word")
            if frame_type == "ROOT":
                if (
                    frame_id != 0
                    or parent_id is not None
                    or not completion_validated
                    or completion_word is not None
                ):
                    raise ValueError("invalid root frame")
            else:
                if parent_id is None or not completion_validated:
                    raise ValueError("child completion was not validated")
                completion_word = self._strict_word(
                    completion_word,
                    "frame.completion_word",
                )
                failed = outcome == "failed"
                if frame_type in {
                    "CALL",
                    "STATICCALL",
                    "DELEGATECALL",
                    "CALLCODE",
                }:
                    if completion_word not in {
                        "0x" + "0" * 64,
                        "0x" + "0" * 63 + "1",
                    }:
                        raise ValueError("invalid call completion word")
                    if failed != (int(completion_word, 16) == 0):
                        raise ValueError("call outcome contradicts completion")
                    if failed != (faulted or exit_error is not None):
                        raise ValueError("call outcome contradicts exit evidence")
                else:
                    if int(completion_word, 16) == 0:
                        if not failed:
                            raise ValueError("creation failure marked successful")
                    else:
                        if (
                            failed
                            or self._word_address(completion_word) != requested
                            or faulted
                            or exit_error is not None
                        ):
                            raise ValueError(
                                "creation success contradicts completion"
                            )

            frames[frame_id] = {
                "id": frame_id,
                "parent_id": parent_id,
                "type": frame_type,
                "depth": depth,
                "storage_address": storage,
                "requested_code_address": requested,
                "code_address": code_address,
                "code_attribution": attribution,
                "code_source": source,
                "code_designator": designator,
                "faulted": faulted,
                "exit_error": exit_error,
                "outcome": outcome,
                "completion_word": completion_word,
            }

        if frames and 0 not in frames:
            raise ValueError("write frame graph has no root")
        for frame in frames.values():
            parent_id = frame["parent_id"]
            if parent_id is None:
                continue
            parent = frames.get(parent_id)
            if parent is None:
                raise ValueError("frame parent is missing")
            if frame["depth"] != parent["depth"] + 1:
                raise ValueError("frame depth does not follow its parent")
            if frame["type"] in {"DELEGATECALL", "CALLCODE"}:
                if frame["storage_address"] != parent["storage_address"]:
                    raise ValueError("delegate frame changed storage context")
            elif frame["storage_address"] != frame["requested_code_address"]:
                raise ValueError("call/create frame storage target mismatch")
        if frames:
            root = frames[0]
            if (
                root["type"] != "ROOT"
                or root["storage_address"] != root["requested_code_address"]
                or (root["outcome"] == "failed")
                != (root["faulted"] or root["exit_error"] is not None)
            ):
                raise ValueError("invalid root storage context")
        self._validate_acyclic_frames(frames)
        return frames

    def _validate_and_flatten_writes(
        self,
        writes_value: list[Any],
        frames: dict[int, dict],
        step_count: int,
    ) -> list[dict]:
        if len(writes_value) > self.max_writes:
            raise TraceNotAvailableError("Trace exceeds the configured write limit")
        writes = []
        previous_index = -1
        for raw in writes_value:
            if not isinstance(raw, dict):
                raise ValueError("write must be an object")
            frame_id = self._strict_int(raw.get("frame_id"), "write.frame_id")
            frame = frames.get(frame_id)
            if frame is None:
                raise ValueError("write references an unknown frame")
            index = self._strict_int(raw.get("index"), "write.index")
            if index <= previous_index or index >= step_count:
                raise ValueError("write index is outside execution order")
            previous_index = index
            pc = self._strict_int(raw.get("pc"), "write.pc")
            depth = self._strict_int(raw.get("depth"), "write.depth")
            if depth != frame["depth"]:
                raise ValueError("write depth contradicts its frame")
            opcode = raw.get("opcode")
            namespace = raw.get("namespace")
            if (opcode, namespace) not in {
                ("SSTORE", "persistent"),
                ("TSTORE", "transient"),
            }:
                raise ValueError("invalid storage-write opcode/namespace")
            if raw.get("old_value") is not None:
                raise ValueError("compact tracer must not guess old values")

            failed_ancestors = []
            current: int | None = frame_id
            while current is not None:
                current_frame = frames[current]
                if current_frame["outcome"] == "failed":
                    failed_ancestors.append(current)
                current = current_frame["parent_id"]
            writes.append(
                {
                    "address": frame["storage_address"],
                    "code_address": frame["code_address"],
                    "code_attribution": frame["code_attribution"],
                    "pc": pc,
                    "slot": self._strict_word(raw.get("slot"), "write.slot"),
                    "value": self._strict_word(raw.get("value"), "write.value"),
                    "old_value": None,
                    "opcode": opcode,
                    "namespace": namespace,
                    "depth": depth,
                    "index": index,
                    "frame_id": frame_id,
                    "frame_parent_id": frame["parent_id"],
                    "frame_failed": frame["outcome"] == "failed",
                    "frame_reverted": bool(failed_ancestors),
                    "rollback_frame_id": (
                        failed_ancestors[0] if failed_ancestors else None
                    ),
                    "rollback_parent_id": (
                        failed_ancestors[1]
                        if len(failed_ancestors) > 1
                        else None
                    ),
                }
            )
        return writes

    def _validate_compact_sha3s(
        self,
        sha3s_value: list[Any],
    ) -> list[dict]:
        if len(sha3s_value) > self.max_sha3_ops:
            raise TraceNotAvailableError("Trace exceeds the configured SHA3 limit")
        sha3s = []
        preimage_bytes = 0
        for raw in sha3s_value:
            if not isinstance(raw, dict):
                raise ValueError("SHA3 evidence must be an object")
            size = self._strict_int(raw.get("size"), "sha3.size")
            if not 32 <= size <= 256:
                raise ValueError("SHA3 evidence size is outside capture range")
            preimage = raw.get("preimage")
            if (
                not isinstance(preimage, str)
                or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", preimage)
                or (len(preimage) - 2) // 2 != size
            ):
                raise ValueError("invalid SHA3 preimage")
            preimage = preimage.lower()
            preimage_bytes += size
            if preimage_bytes > self.max_preimage_bytes:
                raise TraceNotAvailableError(
                    "Trace exceeds the configured preimage limit"
                )
            sha3s.append(
                {
                    "address": self._strict_address(
                        raw.get("address"),
                        "sha3.address",
                    ),
                    "preimage": preimage,
                    "hash": Web3.keccak(
                        bytes.fromhex(preimage.removeprefix("0x"))
                    ).hex(),
                    "size": size,
                    "depth": self._strict_int(raw.get("depth"), "sha3.depth"),
                }
            )
        return sha3s

    @staticmethod
    def _validate_acyclic_frames(frames: dict[int, dict]) -> None:
        for frame_id in frames:
            seen = set()
            current: int | None = frame_id
            while current is not None:
                if current in seen:
                    raise ValueError("frame graph contains a cycle")
                seen.add(current)
                current = frames[current]["parent_id"]

    @staticmethod
    def _validate_reduced_frame_graph(
        frames: dict[int, dict],
        writes: list[dict],
    ) -> None:
        needed = set()
        for write in writes:
            current: int | None = write["frame_id"]
            while current is not None:
                needed.add(current)
                current = frames[current]["parent_id"]
        if needed != set(frames):
            raise ValueError("frame response is not reduced to write ancestors")

    @staticmethod
    def _strict_int(value: Any, field: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{field} must be a nonnegative integer")
        return value

    @staticmethod
    def _strict_address(value: Any, field: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(
            r"0x[0-9a-fA-F]{40}",
            value,
        ):
            raise ValueError(f"{field} must be exactly 20 bytes")
        return value.lower()

    @staticmethod
    def _strict_word(value: Any, field: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(
            r"0x[0-9a-fA-F]{1,64}",
            value,
        ):
            raise ValueError(f"{field} must be a 256-bit word")
        return "0x" + value[2:].lower().zfill(64)

    @staticmethod
    def _word_address(word: str) -> str:
        return "0x" + word[-40:]
