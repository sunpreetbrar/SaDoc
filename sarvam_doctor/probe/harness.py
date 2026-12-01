"""Minimal isolated Pipecat harnesses for the live service checks.

Pipecat is imported lazily so the rest of Sarvam Doctor works without it. The
harness only uses documented public service lifecycle APIs and bounds every
wait with a timeout.
"""

from __future__ import annotations

import asyncio
import inspect
import tempfile
import time
import wave
from dataclasses import dataclass, field
from typing import Any

from .environment import DependencyError, DependencyUnavailable, PreparedService
from .errors import ProviderError, classify_error_frame, classify_exception, remediation_for


@dataclass
class STTOutcome:
    connected: bool = False
    audio_sent: bool = False
    audio_bytes_read: int = 0
    audio_bytes_queued: int = 0
    audio_bytes_expected: int = 0
    audio_bytes_transmitted: int = 0
    audio_bytes_pending: int = 0
    audio_frames: int = 0
    audio_input_frame_sizes: list[int] = field(default_factory=list)
    audio_frame_sizes: list[int] = field(default_factory=list)
    audio_transmission_chunks: int = 0
    first_audio_transmission_ms: int | None = None
    last_audio_transmission_ms: int | None = None
    audio_delivery_complete: bool = False
    end_signal_sent: bool = False
    end_signal_elapsed_ms: int | None = None
    vad_events: list[dict[str, object]] = field(default_factory=list)
    transcript_chars: int = 0
    transcript: str = ""
    transcription_events: list[dict[str, object]] = field(default_factory=list)
    finalized_transcription_events: int = 0
    completion_observed: bool = False
    connect_ms: int = 0
    audio_ms: int = 0
    total_ms: int = 0
    error: ProviderError | None = None
    retries: int = 0


@dataclass
class TTSOutcome:
    connected: bool = False
    audio_bytes: int = 0
    audio_frames: int = 0
    audio_duration_ms: int = 0
    audio_sample_rate: int = 24000
    audio_channels: int = 1
    audio_wav_path: str | None = None
    completed: bool = False
    connect_ms: int = 0
    audio_ms: int = 0
    total_ms: int = 0
    error: ProviderError | None = None
    retries: int = 0


@dataclass
class LLMOutcome:
    response_chars: int = 0
    response: str = ""
    total_ms: int = 0
    error: ProviderError | None = None
    retries: int = 0


@dataclass
class _Core:
    Pipeline: type[Any]
    PipelineWorker: type[Any]
    Runner: type[Any]
    PipelineParams: type[Any]
    FrameProcessor: type[Any]
    FrameDirection: type[Any]
    InputAudioRawFrame: type[Any]
    InterimTranscriptionFrame: type[Any]
    TranscriptionFrame: type[Any]
    TTSSpeakFrame: type[Any]
    TTSAudioRawFrame: type[Any]
    TTSStoppedFrame: type[Any]
    LLMContext: type[Any]


@dataclass
class _State:
    errors: list[ProviderError] = field(default_factory=list)
    transcript: str = ""
    transcript_chars: int = 0
    audio_bytes: int = 0
    audio_frames: int = 0
    transcription_events: list[dict[str, object]] = field(default_factory=list)
    finalized_transcripts: list[str] = field(default_factory=list)
    finalized_transcription_events: int = 0
    last_transcription_at: float | None = None
    transcription_signal: asyncio.Event | None = None
    audio_bytes_transmitted: int = 0
    audio_transmission_chunks: int = 0
    audio_input_frame_sizes: list[int] = field(default_factory=list)
    audio_frame_sizes: list[int] = field(default_factory=list)
    first_audio_transmission_at: float | None = None
    last_audio_transmission_at: float | None = None
    end_signal_sent: bool = False
    end_signal_at: float | None = None
    vad_events: list[dict[str, object]] = field(default_factory=list)
    connected: bool = False
    stopped: bool = False
    # TTS-only capture fields.
    audio_chunks: list[bytes] = field(default_factory=list)
    audio_sample_rate: int = 24000
    audio_channels: int = 1


def _elapsed_ms(start: float) -> int:
    return int(round((time.monotonic() - start) * 1000))


def _timeout_error(stage: str, seconds: float) -> ProviderError:
    return ProviderError(
        kind="timeout",
        message=f"Timed out after {seconds:g}s waiting for {stage}.",
        remediation=remediation_for("timeout"),
    )


def _empty_output_error(stage: str) -> ProviderError:
    return ProviderError(
        kind="empty_output",
        message=f"The service completed without producing {stage}.",
        remediation=remediation_for("empty_output"),
    )


def _save_tts_wav(state: _State) -> str | None:
    """Save captured raw PCM as a playable temporary WAV for live diagnosis."""
    if not state.audio_chunks:
        return None
    try:
        handle = tempfile.NamedTemporaryFile(
            prefix="sarvam-doctor-tts-",
            suffix=".wav",
            delete=False,
        )
        path = handle.name
        handle.close()
        with wave.open(path, "wb") as wav:
            wav.setnchannels(state.audio_channels)
            wav.setsampwidth(2)  # Pipecat TTSAudioRawFrame is 16-bit PCM.
            wav.setframerate(state.audio_sample_rate)
            wav.writeframes(b"".join(state.audio_chunks))
        return path
    except (OSError, wave.Error):
        return None


def _load_core() -> _Core:
    try:
        from pipecat.frames.frames import (
            InputAudioRawFrame,
            InterimTranscriptionFrame,
            TTSAudioRawFrame,
            TTSSpeakFrame,
            TTSStoppedFrame,
            TranscriptionFrame,
        )
        from pipecat.pipeline.pipeline import Pipeline
        from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    except ImportError as exc:
        if "pipecat" in str(exc):
            raise DependencyUnavailable(
                "Pipecat is not installed, so the transport check cannot run."
            ) from exc
        raise DependencyError(f"Pipecat could not be imported: {exc}") from exc

    try:
        from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    except ImportError:
        try:
            from pipecat.pipeline.task import PipelineParams, PipelineTask as PipelineWorker
        except ImportError as exc:
            raise DependencyError(
                "The installed Pipecat version has no supported pipeline worker."
            ) from exc

    try:
        from pipecat.workers.runner import WorkerRunner as Runner
    except ImportError:
        try:
            from pipecat.pipeline.runner import PipelineRunner as Runner
        except ImportError as exc:
            raise DependencyError(
                "The installed Pipecat version has no supported pipeline runner."
            ) from exc

    try:
        from pipecat.processors.aggregators.llm_context import LLMContext
    except ImportError:
        try:
            from pipecat.processors.aggregators.openai_llm_context import LLMContext
        except ImportError as exc:
            raise DependencyError(
                "The installed Pipecat version has no supported LLM context."
            ) from exc

    return _Core(
        Pipeline=Pipeline,
        PipelineWorker=PipelineWorker,
        Runner=Runner,
        PipelineParams=PipelineParams,
        FrameProcessor=FrameProcessor,
        FrameDirection=FrameDirection,
        InputAudioRawFrame=InputAudioRawFrame,
        InterimTranscriptionFrame=InterimTranscriptionFrame,
        TranscriptionFrame=TranscriptionFrame,
        TTSSpeakFrame=TTSSpeakFrame,
        TTSAudioRawFrame=TTSAudioRawFrame,
        TTSStoppedFrame=TTSStoppedFrame,
        LLMContext=LLMContext,
    )


def _filter_kwargs(target: type[Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    try:
        signature = inspect.signature(target.__init__)
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    ):
        return dict(kwargs)
    return {
        key: value
        for key, value in kwargs.items()
        if key in signature.parameters
    }


def _make_params(core: _Core, **values: Any) -> Any:
    fields = getattr(core.PipelineParams, "model_fields", None)
    if isinstance(fields, dict):
        values = {key: value for key, value in values.items() if key in fields}
    return core.PipelineParams(**values)


def _instantiate(
    prepared: PreparedService,
    *,
    api_key: str,
    extra: dict[str, Any] | None = None,
) -> Any:
    kwargs: dict[str, Any] = {"api_key": api_key}
    kwargs.update(prepared.leftover)
    if prepared.settings is not None:
        kwargs["settings"] = prepared.settings
    if extra:
        kwargs.update(extra)
    return prepared.service_class(**_filter_kwargs(prepared.service_class, kwargs))


def _register(service: Any, name: str, handler: Any) -> None:
    try:
        service.event_handler(name)(handler)
    except Exception:
        return


def _make_collector(core: _Core, callback: Any) -> Any:
    class _Collector(core.FrameProcessor):  # type: ignore[misc, valid-type]
        async def process_frame(self, frame: Any, direction: Any) -> None:
            await super().process_frame(frame, direction)
            callback(frame)
            await self.push_frame(frame, direction)

    return _Collector()


async def _wait_any(
    events: dict[str, asyncio.Event], timeout: float
) -> set[str]:
    if timeout <= 0:
        return set()
    tasks = {
        name: asyncio.create_task(event.wait())
        for name, event in events.items()
    }
    done, pending = await asyncio.wait(
        tasks.values(),
        timeout=timeout,
        return_when=asyncio.FIRST_COMPLETED,
    )
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    return {
        name
        for name, task in tasks.items()
        if task in done and not task.cancelled() and task.result()
    }


async def _start_runner(runner: Any, worker: Any) -> asyncio.Task[Any]:
    add_workers = getattr(runner, "add_workers", None)
    if add_workers is not None:
        await add_workers(worker)
        return asyncio.create_task(runner.run())
    return asyncio.create_task(runner.run(worker))


async def _stop_runner(runner: Any, worker: Any, run_task: asyncio.Task[Any]) -> None:
    try:
        cancel = getattr(runner, "cancel", None)
        if cancel is not None:
            await cancel()
        else:
            worker_cancel = getattr(worker, "cancel", None)
            if worker_cancel is not None:
                await worker_cancel()
            else:
                run_task.cancel()
    except Exception:
        run_task.cancel()

    if run_task.done():
        try:
            run_task.result()
        except Exception:
            pass
        return
    try:
        await asyncio.wait_for(run_task, timeout=5.0)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        pass
    except Exception:
        pass


def _first_error(state: _State) -> ProviderError | None:
    return state.errors[0] if state.errors else None


class PipecatRuntime:
    """Runs one bounded live check through the configured Pipecat service."""

    def run_stt(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        sample_rate: int,
        pcm: bytes,
        timeout_s: float,
        connect_only: bool = False,
    ) -> STTOutcome:
        return asyncio.run(
            self._run_stt_async(
                prepared,
                api_key=api_key,
                sample_rate=sample_rate,
                pcm=pcm,
                timeout_s=timeout_s,
                connect_only=connect_only,
            )
        )

    def run_tts(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        text: str,
        sample_rate: int | None,
        timeout_s: float,
    ) -> TTSOutcome:
        return asyncio.run(
            self._run_tts_async(
                prepared,
                api_key=api_key,
                text=text,
                sample_rate=sample_rate,
                timeout_s=timeout_s,
            )
        )

    def run_llm(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        prompt: str,
        max_tokens: int,
        timeout_s: float,
    ) -> LLMOutcome:
        return asyncio.run(
            self._run_llm_async(
                prepared,
                api_key=api_key,
                prompt=prompt,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
            )
        )

    async def _run_stt_async(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        sample_rate: int,
        pcm: bytes,
        timeout_s: float,
        connect_only: bool = False,
    ) -> STTOutcome:
        core = _load_core()
        outcome = STTOutcome()
        state = _State()
        connected_event = asyncio.Event()
        error_event = asyncio.Event()
        transcript_event = asyncio.Event()
        state.transcription_signal = transcript_event
        start = time.monotonic()

        service = _instantiate(
            prepared,
            api_key=api_key,
            extra={"sample_rate": sample_rate, "reconnect_on_error": False},
        )

        send_audio_chunk = getattr(service, "_send_audio_chunk", None)
        if send_audio_chunk is not None:
            async def tracked_send_audio_chunk(chunk: bytes) -> Any:
                before = getattr(service, "_audio_position_bytes", 0)
                result = await send_audio_chunk(chunk)
                after = getattr(service, "_audio_position_bytes", before)
                sent_bytes = (
                    after - before
                    if isinstance(before, int) and isinstance(after, int)
                    else 0
                )
                if sent_bytes <= 0:
                    return result
                now = time.monotonic()
                state.audio_bytes_transmitted += sent_bytes
                state.audio_transmission_chunks += 1
                state.audio_frame_sizes.append(sent_bytes)
                if state.first_audio_transmission_at is None:
                    state.first_audio_transmission_at = now
                state.last_audio_transmission_at = now
                return result

            service._send_audio_chunk = tracked_send_audio_chunk

        send_json = getattr(service, "_send_json", None)
        if send_json is not None:
            async def tracked_send_json(payload: dict[str, Any]) -> Any:
                result = await send_json(payload)
                event_name = payload.get("event")
                if event_name in {"vad.speech_start", "vad.speech_end", "end"}:
                    now = time.monotonic()
                    if event_name == "end":
                        state.end_signal_sent = True
                        state.end_signal_at = now
                    state.vad_events.append(
                        {
                            "sequence": len(state.vad_events) + 1,
                            "elapsed_ms": _elapsed_ms(start),
                            "direction": "sent",
                            "event": event_name,
                        }
                    )
                return result

            service._send_json = tracked_send_json

        async def on_connected(_service: Any) -> None:
            state.connected = True
            connected_event.set()

        async def on_connection_error(_service: Any, error: Any) -> None:
            if isinstance(error, BaseException):
                state.errors.append(classify_exception(error, api_key=api_key))
            else:
                from .errors import classify_text

                state.errors.append(classify_text(str(error), api_key=api_key))
            error_event.set()

        def on_error(_service: Any, frame: Any) -> None:
            state.errors.append(classify_error_frame(frame, api_key=api_key))
            error_event.set()

        _register(service, "on_connected", on_connected)
        _register(service, "on_connection_error", on_connection_error)
        _register(service, "on_error", on_error)

        def on_frame(frame: Any) -> None:
            frame_name = type(frame).__name__
            if "Speaking" in frame_name:
                state.vad_events.append(
                    {
                        "sequence": len(state.vad_events) + 1,
                        "elapsed_ms": _elapsed_ms(start),
                        "direction": "received",
                        "event": frame_name,
                    }
                )
            if isinstance(
                frame,
                (core.InterimTranscriptionFrame, core.TranscriptionFrame),
            ):
                text = getattr(frame, "text", "") or ""
                if not text.strip():
                    return
                finalized = isinstance(frame, core.TranscriptionFrame) and bool(
                    getattr(frame, "finalized", False)
                )
                event = {
                    "sequence": len(state.transcription_events) + 1,
                    "elapsed_ms": _elapsed_ms(start),
                    "frame_type": type(frame).__name__,
                    "timestamp": getattr(frame, "timestamp", ""),
                    "finalized": finalized,
                    "text": text.strip(),
                }
                result = getattr(frame, "result", None)
                if isinstance(result, dict):
                    audio_position = result.get("speech_end_audio_position_s")
                    if isinstance(audio_position, (int, float)):
                        event["speech_end_audio_position_s"] = audio_position
                state.transcription_events.append(event)
                state.last_transcription_at = time.monotonic()
                if finalized:
                    state.finalized_transcription_events += 1
                    if not state.finalized_transcripts or (
                        state.finalized_transcripts[-1] != text.strip()
                    ):
                        state.finalized_transcripts.append(text.strip())
                transcript_event.set()

        collector = _make_collector(core, on_frame)
        pipeline = core.Pipeline([service, collector])
        params = _make_params(
            core,
            audio_in_sample_rate=sample_rate,
            audio_out_sample_rate=24000,
        )
        worker = core.PipelineWorker(pipeline, params=params)
        runner = core.Runner()

        run_task = await _start_runner(runner, worker)
        try:
            connect_timeout = min(10.0, timeout_s)
            await _wait_any(
                {"connected": connected_event, "error": error_event},
                connect_timeout,
            )
            outcome.connect_ms = _elapsed_ms(start)

            error = _first_error(state)
            if error is not None:
                outcome.error = error
                return outcome
            if not state.connected:
                outcome.error = _timeout_error(
                    "the Sarvam realtime STT connection", connect_timeout
                )
                return outcome
            outcome.connected = True

            if connect_only:
                return outcome

            chunk_size = max(2, int(sample_rate * 0.05) * 2)
            chunks = [
                pcm[index : index + chunk_size]
                for index in range(0, len(pcm), chunk_size)
            ]
            # A short tail of silence lets the server's VAD close the utterance.
            chunks.append(b"\x00\x00" * int(sample_rate * 1.0))

            try:
                for index, chunk in enumerate(chunks):
                    frame = core.InputAudioRawFrame(
                        audio=chunk,
                        sample_rate=sample_rate,
                        num_channels=1,
                    )
                    await worker.queue_frame(frame)
                    state.audio_input_frame_sizes.append(len(chunk))
                    if index % 10 == 9:
                        await asyncio.sleep(0)
            except Exception as exc:
                outcome.error = classify_exception(exc, api_key=api_key)
                return outcome

            silence_bytes = len(chunks[-1])
            expected_bytes = len(pcm) + silence_bytes
            outcome.audio_bytes_read = len(pcm)
            outcome.audio_bytes_queued = len(pcm)
            outcome.audio_bytes_expected = expected_bytes
            outcome.audio_frames = len(chunks)
            delivery_deadline = start + timeout_s
            transmitted = 0
            pending = 0
            while time.monotonic() < delivery_deadline:
                candidate = getattr(service, "_audio_position_bytes", 0)
                buffered = getattr(service, "_audio_buffer", b"")
                transmitted = candidate if isinstance(candidate, int) else 0
                pending = len(buffered) if isinstance(buffered, (bytes, bytearray)) else 0
                if transmitted + pending >= expected_bytes:
                    flush_audio_buffer = getattr(service, "_flush_audio_buffer", None)
                    if flush_audio_buffer is not None and pending:
                        await flush_audio_buffer()
                    transmitted = getattr(service, "_audio_position_bytes", transmitted)
                    pending_buffer = getattr(service, "_audio_buffer", b"")
                    pending = (
                        len(pending_buffer)
                        if isinstance(pending_buffer, (bytes, bytearray))
                        else 0
                    )
                    if transmitted >= expected_bytes and pending == 0:
                        outcome.audio_delivery_complete = True
                        break
                await asyncio.sleep(0.01)
            outcome.audio_bytes_transmitted = state.audio_bytes_transmitted
            if not outcome.audio_bytes_transmitted:
                outcome.audio_bytes_transmitted = transmitted
            outcome.audio_bytes_pending = pending
            outcome.audio_sent = outcome.audio_delivery_complete
            outcome.audio_ms = _elapsed_ms(start)

            if not outcome.audio_delivery_complete:
                outcome.error = _timeout_error(
                    "the complete STT audio stream to reach Sarvam",
                    timeout_s,
                )
                return outcome

            # Sarvam emits one finalized transcript per VAD utterance. Wait
            # until the complete audio stream has been sent and no more
            # transcription frames have arrived for the settle interval.
            settle_s = 2.0
            delivery_completed_at = time.monotonic()
            completion_deadline = start + timeout_s
            while time.monotonic() < completion_deadline:
                now = time.monotonic()
                quiet_since = state.last_transcription_at or now
                if (
                    state.finalized_transcription_events > 0
                    and now - delivery_completed_at >= settle_s
                    and now - quiet_since >= settle_s
                ):
                    outcome.completion_observed = True
                    break
                transcript_event.clear()
                wait_for = min(
                    max(0.05, settle_s - (now - quiet_since)),
                    max(0.05, completion_deadline - now),
                )
                try:
                    await asyncio.wait_for(
                        transcript_event.wait(), timeout=wait_for
                    )
                except asyncio.TimeoutError:
                    pass

            error = _first_error(state)
            if error is not None:
                outcome.error = error
                return outcome
            if state.finalized_transcripts:
                state.transcript = " ".join(state.finalized_transcripts)
                state.transcript_chars = len(state.transcript)
                outcome.transcript = state.transcript
                outcome.transcript_chars = state.transcript_chars
                outcome.transcription_events = list(state.transcription_events)
                outcome.finalized_transcription_events = (
                    state.finalized_transcription_events
                )
                outcome.completion_observed = (
                    outcome.completion_observed
                    and state.finalized_transcription_events > 0
                )
                return outcome

            outcome.transcription_events = list(state.transcription_events)
            outcome.finalized_transcription_events = (
                state.finalized_transcription_events
            )
            outcome.error = _timeout_error("a final transcript", timeout_s)
            return outcome
        finally:
            outcome.total_ms = _elapsed_ms(start)
            await _stop_runner(runner, worker, run_task)
            outcome.audio_bytes_transmitted = max(
                outcome.audio_bytes_transmitted,
                state.audio_bytes_transmitted,
            )
            outcome.audio_transmission_chunks = state.audio_transmission_chunks
            outcome.audio_input_frame_sizes = list(state.audio_input_frame_sizes)
            outcome.audio_frame_sizes = list(state.audio_frame_sizes)
            if state.first_audio_transmission_at is not None:
                outcome.first_audio_transmission_ms = round(
                    (state.first_audio_transmission_at - start) * 1000
                )
            if state.last_audio_transmission_at is not None:
                outcome.last_audio_transmission_ms = round(
                    (state.last_audio_transmission_at - start) * 1000
                )
            outcome.end_signal_sent = state.end_signal_sent
            if state.end_signal_at is not None:
                outcome.end_signal_elapsed_ms = round(
                    (state.end_signal_at - start) * 1000
                )
            outcome.vad_events = list(state.vad_events)
            candidate = getattr(service, "_audio_position_bytes", None)
            if isinstance(candidate, int):
                outcome.audio_bytes_transmitted = max(
                    outcome.audio_bytes_transmitted,
                    candidate,
                )
            buffered = getattr(service, "_audio_buffer", b"")
            if outcome.audio_delivery_complete and isinstance(
                buffered, (bytes, bytearray)
            ):
                outcome.audio_bytes_pending = len(buffered)
            outcome.transcription_events = list(state.transcription_events)
            outcome.finalized_transcription_events = (
                state.finalized_transcription_events
            )

    async def _run_tts_async(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        text: str,
        sample_rate: int | None,
        timeout_s: float,
    ) -> TTSOutcome:
        core = _load_core()
        outcome = TTSOutcome()
        state = _State()
        if sample_rate is not None:
            state.audio_sample_rate = sample_rate
        connected_event = asyncio.Event()
        error_event = asyncio.Event()
        audio_event = asyncio.Event()
        stopped_event = asyncio.Event()

        extra: dict[str, Any] = {}
        if sample_rate is not None:
            extra["sample_rate"] = sample_rate
        try:
            signature = inspect.signature(prepared.service_class.__init__)
            if "reconnect_on_error" in signature.parameters:
                extra["reconnect_on_error"] = False
        except (TypeError, ValueError):
            pass

        service = _instantiate(prepared, api_key=api_key, extra=extra)

        async def on_connected(_service: Any) -> None:
            state.connected = True
            connected_event.set()

        async def on_connection_error(_service: Any, error: Any) -> None:
            if isinstance(error, BaseException):
                state.errors.append(classify_exception(error, api_key=api_key))
            else:
                from .errors import classify_text

                state.errors.append(classify_text(str(error), api_key=api_key))
            error_event.set()

        def on_error(_service: Any, frame: Any) -> None:
            state.errors.append(classify_error_frame(frame, api_key=api_key))
            error_event.set()

        _register(service, "on_connected", on_connected)
        _register(service, "on_connection_error", on_connection_error)
        _register(service, "on_error", on_error)

        def on_frame(frame: Any) -> None:
            if isinstance(frame, core.TTSAudioRawFrame):
                audio = getattr(frame, "audio", b"") or b""
                state.audio_frames += 1
                state.audio_bytes += len(audio)
                if audio:
                    state.audio_chunks.append(audio)
                frame_rate = getattr(frame, "sample_rate", None)
                frame_channels = getattr(frame, "num_channels", None)
                if isinstance(frame_rate, int) and frame_rate > 0:
                    state.audio_sample_rate = frame_rate
                if isinstance(frame_channels, int) and frame_channels > 0:
                    state.audio_channels = frame_channels
                if state.audio_bytes > 0:
                    audio_event.set()
            elif isinstance(frame, core.TTSStoppedFrame):
                state.stopped = True
                stopped_event.set()

        collector = _make_collector(core, on_frame)
        pipeline = core.Pipeline([service, collector])
        params = _make_params(
            core,
            audio_in_sample_rate=16000,
            audio_out_sample_rate=24000,
        )
        worker = core.PipelineWorker(pipeline, params=params)
        runner = core.Runner()

        start = time.monotonic()
        run_task = await _start_runner(runner, worker)
        try:
            connect_timeout = min(10.0, timeout_s)
            await _wait_any(
                {"connected": connected_event, "error": error_event},
                connect_timeout,
            )
            outcome.connect_ms = _elapsed_ms(start)

            error = _first_error(state)
            if error is not None:
                outcome.error = error
                return outcome
            if not state.connected:
                outcome.error = _timeout_error(
                    "the Sarvam TTS WebSocket connection", connect_timeout
                )
                return outcome
            outcome.connected = True

            try:
                await worker.queue_frame(core.TTSSpeakFrame(text=text))
            except Exception as exc:
                outcome.error = classify_exception(exc, api_key=api_key)
                return outcome

            remaining = max(1.0, timeout_s - (time.monotonic() - start))
            await _wait_any(
                {
                    "audio": audio_event,
                    "stopped": stopped_event,
                    "error": error_event,
                },
                remaining,
            )
            outcome.audio_ms = _elapsed_ms(start)

            error = _first_error(state)
            if error is not None:
                outcome.error = error
                return outcome

            if state.audio_bytes > 0:
                outcome.audio_bytes = state.audio_bytes
                # Continue waiting through the configured synthesis deadline
                # so timeout_s also bounds delivery of the completion event.
                if not state.stopped:
                    grace = max(0.0, timeout_s - (time.monotonic() - start))
                    if grace > 0:
                        await _wait_any(
                            {"stopped": stopped_event, "error": error_event},
                            grace,
                        )
                        error = _first_error(state)
                        if error is not None:
                            outcome.error = error
                            return outcome
                outcome.completed = state.stopped
                return outcome

            if state.stopped:
                outcome.error = _empty_output_error("audio")
                return outcome

            outcome.error = _timeout_error("TTS audio", remaining)
            return outcome
        finally:
            outcome.total_ms = _elapsed_ms(start)
            await _stop_runner(runner, worker, run_task)
            outcome.audio_bytes = state.audio_bytes
            outcome.audio_frames = state.audio_frames
            outcome.audio_sample_rate = state.audio_sample_rate
            outcome.audio_channels = state.audio_channels
            bytes_per_second = (
                state.audio_sample_rate * state.audio_channels * 2
            )
            if bytes_per_second:
                outcome.audio_duration_ms = round(
                    state.audio_bytes * 1000 / bytes_per_second
                )
            outcome.audio_wav_path = _save_tts_wav(state)

    async def _run_llm_async(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        prompt: str,
        max_tokens: int,
        timeout_s: float,
    ) -> LLMOutcome:
        core = _load_core()
        outcome = LLMOutcome()
        state = _State()

        service = _instantiate(prepared, api_key=api_key)

        def on_error(_service: Any, frame: Any) -> None:
            state.errors.append(classify_error_frame(frame, api_key=api_key))

        _register(service, "on_error", on_error)

        run_inference = getattr(service, "run_inference", None)
        if run_inference is None:
            raise DependencyError(
                f"`{prepared.service}` does not expose `run_inference`; the "
                "installed Pipecat version is unsupported."
            )

        context = core.LLMContext(
            messages=[{"role": "user", "content": prompt}]
        )

        start = time.monotonic()
        try:
            response = await asyncio.wait_for(
                run_inference(context, max_tokens=max_tokens),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            outcome.error = _timeout_error("the LLM response", timeout_s)
            return outcome
        except Exception as exc:
            error = _first_error(state)
            outcome.error = error or classify_exception(exc, api_key=api_key)
            return outcome
        finally:
            outcome.total_ms = _elapsed_ms(start)

        error = _first_error(state)
        if error is not None:
            outcome.error = error
            return outcome
        if not isinstance(response, str) or not response.strip():
            outcome.error = _empty_output_error("a response")
            return outcome
        outcome.response = response.strip()
        outcome.response_chars = len(outcome.response)
        return outcome
