"""Shared source-verification lookup, caching, and request coalescing."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.config import Settings
from app.models.domain import VerificationResult
from app.models.errors import VerificationProviderError
from app.repositories.source_cache import SourceCacheRepository
from app.utils.call_pacer import CallPacer


logger = logging.getLogger(__name__)

SourceIdentity = tuple[int, str, str]

# Sourcify asks for this much rest once it has refused a request.
SOURCIFY_REST_SECONDS = 60
ETHERSCAN_WINDOW_SECONDS = 1.0
# Other programs may be using the same key.
ETHERSCAN_ATTEMPTS = 4


def _vyper_compilation_target(
    contract_name: str | None,
    compiler_settings: dict | None,
    sources: dict[str, str] | None,
) -> dict[str, str] | None:
    """Return the single Vyper entry source proven by verifier metadata."""
    if not isinstance(compiler_settings, dict) or not sources:
        return None

    target = compiler_settings.get("compilationTarget")
    if isinstance(target, str):
        if target in sources and target.endswith(".vy"):
            return {target: contract_name or target.rsplit("/", 1)[-1][:-3]}
    elif isinstance(target, dict) and len(target) == 1:
        filename, target_name = next(iter(target.items()))
        if (
            isinstance(filename, str)
            and filename in sources
            and filename.endswith(".vy")
        ):
            return {
                filename: (
                    str(target_name)
                    if target_name
                    else contract_name or filename.rsplit("/", 1)[-1][:-3]
                )
            }

    output_selection = compiler_settings.get("outputSelection")
    if not isinstance(output_selection, dict):
        return None
    candidates = [
        filename
        for filename in output_selection
        if (
            isinstance(filename, str)
            and filename in sources
            and filename.endswith(".vy")
        )
    ]
    if len(candidates) != 1:
        return None
    filename = candidates[0]
    return {filename: contract_name or filename.rsplit("/", 1)[-1][:-3]}


@dataclass(frozen=True)
class _CachedAnswer:
    result: VerificationResult | None = None
    is_usable: bool = False
    # The stored answer is too old to use, but it says what to expect.
    was_unverified: bool = False


class VerificationService:
    """Resolve normalized provider data once per exact runtime-code identity."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient,
    ):
        self.settings = settings
        self.http_client = http_client
        self._sourcify_slots = asyncio.Semaphore(
            max(1, settings.max_parallel_sourcify_requests)
        )
        self._sourcify_rests_until = 0.0
        self._etherscan_pacer = CallPacer(
            settings.etherscan_calls_per_second,
            ETHERSCAN_WINDOW_SECONDS,
        )
        self._in_flight: dict[
            SourceIdentity,
            asyncio.Future[VerificationResult | None],
        ] = {}

    async def resolve(
        self,
        chain_id: int,
        code_address: str,
        code_hash: str,
        cache_repo: SourceCacheRepository,
    ) -> VerificationResult | None:
        """Return a cached result or coalesce one provider lookup for the key."""
        key = (chain_id, code_address.lower(), code_hash.lower())
        cached = await self._read_cache(key, cache_repo)
        if cached.is_usable:
            return cached.result

        in_flight = self._in_flight.get(key)
        if in_flight is not None:
            logger.info(
                "verification single-flight join",
                extra={
                    "chain_id": chain_id,
                    "code_address": key[1],
                    "code_hash": key[2],
                },
            )
            return await asyncio.shield(in_flight)

        leader_result = asyncio.get_running_loop().create_future()
        self._in_flight[key] = leader_result
        try:
            result = await self._resolve_as_leader(key, cache_repo)
        except asyncio.CancelledError:
            leader_result.cancel()
            raise
        except BaseException as exc:
            leader_result.set_exception(exc)
            # The leader also raises directly. Mark the future's exception as
            # observed in case no follower joined it.
            leader_result.exception()
            raise
        else:
            leader_result.set_result(result)
            return result
        finally:
            if self._in_flight.get(key) is leader_result:
                self._in_flight.pop(key, None)

    async def _resolve_as_leader(
        self,
        key: SourceIdentity,
        cache_repo: SourceCacheRepository,
    ) -> VerificationResult | None:
        cached = await self._read_cache(key, cache_repo)
        if cached.is_usable:
            return cached.result

        chain_id, code_address, code_hash = key
        fetch = (
            self._recheck_unverified
            if cached.was_unverified
            else self._fetch_verification
        )
        result = await fetch(chain_id, code_address)

        if result is not None:
            await cache_repo.save_verified(
                chain_id,
                code_address,
                code_hash,
                result,
            )
            logger.info(
                "verification cache write",
                extra={
                    "cache_status": "verified",
                    "chain_id": chain_id,
                    "code_address": code_address,
                    "code_hash": code_hash,
                    "provider": result.source,
                },
            )
            return result

        await cache_repo.save_not_found(chain_id, code_address, code_hash)
        logger.info(
            "verification cache write",
            extra={
                "cache_status": "not_found",
                "chain_id": chain_id,
                "code_address": code_address,
                "code_hash": code_hash,
            },
        )
        return None

    async def _read_cache(
        self,
        key: SourceIdentity,
        cache_repo: SourceCacheRepository,
    ) -> _CachedAnswer:
        chain_id, code_address, code_hash = key
        row = await cache_repo.get(chain_id, code_address, code_hash)
        if row is None:
            return _CachedAnswer()
        if row.status == "verified":
            if not isinstance(row.result, dict):
                raise ValueError("verified source cache entry has no result")
            logger.info(
                "verification cache hit",
                extra={
                    "cache_status": "verified",
                    "chain_id": chain_id,
                    "code_address": code_address,
                    "code_hash": code_hash,
                },
            )
            result = VerificationResult.from_dict(row.result)
            if result.language == "Vyper" and not result.compilation_target:
                result.compilation_target = _vyper_compilation_target(
                    result.name,
                    result.compiler_settings,
                    result.sources,
                )
            return _CachedAnswer(result, is_usable=True)
        if row.status == "not_found" and self._negative_is_fresh(row.checked_at):
            logger.info(
                "verification cache hit",
                extra={
                    "cache_status": "not_found",
                    "chain_id": chain_id,
                    "code_address": code_address,
                    "code_hash": code_hash,
                },
            )
            return _CachedAnswer(is_usable=True)
        if row.status == "not_found":
            logger.info(
                "verification cache expired",
                extra={
                    "cache_status": "not_found",
                    "chain_id": chain_id,
                    "code_address": code_address,
                    "code_hash": code_hash,
                },
            )
            return _CachedAnswer(was_unverified=True)
        raise ValueError(f"unknown source cache status: {row.status}")

    def _negative_is_fresh(self, checked_at: datetime) -> bool:
        age = datetime.utcnow() - checked_at
        return age.total_seconds() <= self.settings.no_source_cache_ttl_seconds

    async def _fetch_verification(
        self,
        chain_id: int,
        address: str,
    ) -> VerificationResult | None:
        """Ask Sourcify, and Etherscan only if Sourcify has nothing."""
        return await self._first_verified(
            lambda: self._try_sourcify(chain_id, address),
            lambda: self._try_etherscan(chain_id, address),
        )

    async def _recheck_unverified(
        self,
        chain_id: int,
        address: str,
    ) -> VerificationResult | None:
        """Ask both at once about a contract that neither knew last time.

        It is probably still unverified, which takes both answers to say.
        """
        sourcify = asyncio.create_task(self._try_sourcify(chain_id, address))
        etherscan = asyncio.create_task(self._try_etherscan(chain_id, address))
        # Nobody reads the second answer when the first one settles it.
        etherscan.add_done_callback(lambda done: done.cancelled() or done.exception())
        try:
            return await self._first_verified(lambda: sourcify, lambda: etherscan)
        finally:
            sourcify.cancel()
            etherscan.cancel()

    @staticmethod
    async def _first_verified(
        *providers: Callable[[], Awaitable[VerificationResult | None]],
    ) -> VerificationResult | None:
        """Return the first match. A failed provider matters only without one."""
        failures: list[str] = []
        for ask in providers:
            try:
                result = await ask()
            except VerificationProviderError as exc:
                failures.extend(exc.errors)
            else:
                if result:
                    return result
        if failures:
            raise VerificationProviderError(failures)
        return None

    async def _try_sourcify(
        self,
        chain_id: int,
        address: str,
    ) -> VerificationResult | None:
        try:
            status_code, data = await self._ask_sourcify(chain_id, address)
            if status_code == 404:
                return None
            if status_code != 200:
                raise VerificationProviderError(
                    [f"sourcify HTTP {status_code}"]
                )

            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            compilation = data.get("compilation") or {}
            if not isinstance(compilation, dict):
                raise ValueError("expected compilation metadata to be an object")
            fully_qualified_name = compilation.get("fullyQualifiedName") or ""
            compilation_target = None
            target_name = None
            if ":" in fully_qualified_name:
                source_path, target_name = fully_qualified_name.rsplit(":", 1)
                compilation_target = {source_path: target_name}

            raw_sources = data.get("sources") or {}
            if not isinstance(raw_sources, dict):
                raise ValueError("expected sources to be an object")
            sources: dict[str, str] = {}
            for filename, source in raw_sources.items():
                if isinstance(source, str):
                    sources[filename] = source
                elif isinstance(source, dict) and isinstance(
                    source.get("content"),
                    str,
                ):
                    sources[filename] = source["content"]

            return VerificationResult(
                source="sourcify",
                match_type=data.get("match") or "unknown",
                name=compilation.get("name") or target_name,
                compilation_target=compilation_target,
                compiler_version=compilation.get("compilerVersion"),
                compiler_settings=compilation.get("compilerSettings"),
                sources=sources or None,
                storage_layout=data.get("storageLayout"),
                language=compilation.get("language") or "Solidity",
            )
        except httpx.RequestError as exc:
            logger.warning("Sourcify request failed: %s", exc)
            raise VerificationProviderError(
                [f"sourcify {type(exc).__name__}"]
            ) from exc
        except (TypeError, ValueError) as exc:
            logger.warning("Invalid Sourcify response for %s: %s", address, exc)
            raise VerificationProviderError(["sourcify invalid response"]) from exc

    async def _ask_sourcify(self, chain_id: int, address: str) -> tuple[int, object]:
        async with self._sourcify_slots:
            loop = asyncio.get_running_loop()
            if loop.time() < self._sourcify_rests_until:
                raise VerificationProviderError(["sourcify rate limited"])
            try:
                status_code, data = await asyncio.wait_for(
                    self._get_json_bounded(
                        f"https://sourcify.dev/server/v2/contract/{chain_id}/{address}",
                        params={"fields": "sources,storageLayout,compilation"},
                        provider="sourcify",
                    ),
                    self.settings.sourcify_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                logger.warning("Sourcify took too long for %s", address)
                raise VerificationProviderError(["sourcify timeout"]) from exc
            if status_code == 429:
                logger.warning("Sourcify is rate limiting; resting")
                self._sourcify_rests_until = loop.time() + SOURCIFY_REST_SECONDS
            return status_code, data

    async def _ask_etherscan(self, base_url: str, params: dict) -> tuple[int, object]:
        """Ask at the pace the key allows, and again if it was still too fast."""
        async with self._etherscan_pacer.turn():
            for attempt in range(1, ETHERSCAN_ATTEMPTS + 1):
                status_code, data = await self._get_json_bounded(
                    base_url,
                    params=params,
                    provider="etherscan",
                )
                # The daily limit is worded differently, and no wait helps there.
                if attempt == ETHERSCAN_ATTEMPTS or not (
                    isinstance(data, dict)
                    and "calls per sec" in str(data.get("result", "")).lower()
                ):
                    break
                logger.info("Etherscan is rate limiting, attempt %s", attempt)
                await asyncio.sleep(ETHERSCAN_WINDOW_SECONDS)
        return status_code, data

    async def _try_etherscan(
        self,
        chain_id: int,
        address: str,
    ) -> VerificationResult | None:
        api_key = self.settings.etherscan_keys.get(chain_id)
        base_url = self.settings.etherscan_urls.get(chain_id)
        if not api_key or not base_url:
            return None

        params = {
            "chainid": str(chain_id),
            "module": "contract",
            "action": "getsourcecode",
            "address": address,
            "apikey": api_key,
        }
        try:
            status_code, data = await self._ask_etherscan(base_url, params)
            if status_code != 200:
                raise VerificationProviderError(
                    [f"etherscan HTTP {status_code}"]
                )

            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            if data.get("status") != "1":
                detail = f"{data.get('message', '')} {data.get('result', '')}"
                normalized = detail.lower()
                if "not verified" in normalized or "no data found" in normalized:
                    return None
                raise VerificationProviderError(["etherscan unavailable"])

            results = data.get("result")
            if not isinstance(results, list) or not results:
                raise ValueError("expected a non-empty result list")
            result = results[0]
            if not isinstance(result, dict):
                raise ValueError("expected a result object")
            if not result.get("SourceCode"):
                return None
            match_type = "exact_match"
            if result.get("SimilarMatch"):
                logger.info(
                    "Accepting Etherscan SimilarMatch for %s",
                    address,
                )
                match_type = "similar_match"
            return self._parse_etherscan_response(
                result,
                match_type=match_type,
            )
        except httpx.RequestError as exc:
            logger.warning("Etherscan request failed: %s", exc)
            raise VerificationProviderError(
                [f"etherscan {type(exc).__name__}"]
            ) from exc
        except (TypeError, ValueError, KeyError) as exc:
            logger.warning("Invalid Etherscan response for %s: %s", address, exc)
            raise VerificationProviderError(["etherscan invalid response"]) from exc

    async def _get_json_bounded(
        self,
        url: str,
        *,
        params: dict,
        provider: str,
    ) -> tuple[int, object]:
        limit = self.settings.max_verification_response_bytes
        started_at = time.perf_counter()
        async with self.http_client.stream("GET", url, params=params) as response:
            content_length = response.headers.get("content-length")
            if content_length is not None:
                try:
                    if int(content_length) > limit:
                        raise VerificationProviderError(
                            [f"{provider} response too large"]
                        )
                except ValueError:
                    pass

            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > limit:
                    raise VerificationProviderError(
                        [f"{provider} response too large"]
                    )
                body.extend(chunk)

            logger.info(
                "%s answered %s with %s bytes in %.0f ms",
                provider,
                response.status_code,
                len(body),
                (time.perf_counter() - started_at) * 1000,
            )
            if response.status_code != 200:
                return response.status_code, None
            return response.status_code, json.loads(body)

    @staticmethod
    def _parse_etherscan_response(
        result: dict,
        *,
        match_type: str,
    ) -> VerificationResult:
        source_code = result.get("SourceCode", "")
        contract_name = result.get("ContractName", "")
        compiler_version = result.get("CompilerVersion", "")
        evm_version = str(result.get("EVMVersion") or "").strip().lower()

        is_vyper = "vyper" in compiler_version.lower()
        language = "Vyper" if is_vyper else "Solidity"
        file_extension = ".vy" if is_vyper else ".sol"
        sources = {}
        metadata_settings = {
            "optimizer": {
                "enabled": result.get("OptimizationUsed") == "1",
                "runs": int(result.get("Runs", "200")),
            }
        }
        if evm_version and evm_version != "default":
            metadata_settings["evmVersion"] = evm_version

        if source_code.startswith("{{"):
            try:
                source_code = source_code[1:-1]
                parsed = json.loads(source_code)
                if "sources" in parsed:
                    for filename, content in parsed["sources"].items():
                        sources[filename] = content.get("content", "")
                if "settings" in parsed:
                    metadata_settings.update(parsed["settings"])
            except json.JSONDecodeError:
                sources[f"{contract_name}{file_extension}"] = source_code
        elif source_code.startswith("{"):
            try:
                parsed = json.loads(source_code)
                if "sources" in parsed:
                    for filename, content in parsed["sources"].items():
                        sources[filename] = content.get("content", "")
                if "settings" in parsed:
                    metadata_settings.update(parsed["settings"])
            except json.JSONDecodeError:
                sources[f"{contract_name}{file_extension}"] = source_code
        else:
            sources[f"{contract_name}{file_extension}"] = source_code

        if not is_vyper and any(filename.endswith(".vy") for filename in sources):
            language = "Vyper"

        compilation_target = (
            _vyper_compilation_target(
                contract_name,
                metadata_settings,
                sources,
            )
            if language == "Vyper"
            else None
        )

        return VerificationResult(
            source="etherscan",
            match_type=match_type,
            name=contract_name,
            compilation_target=compilation_target,
            compiler_version=compiler_version,
            compiler_settings=metadata_settings,
            sources=sources,
            language=language,
        )
