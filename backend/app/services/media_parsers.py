"""Audio transcription (faster-whisper) and YouTube caption extraction."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
from typing import Any, Callable, Protocol
from urllib.parse import parse_qs, urlparse

from app.config import Settings
from app.schemas import WorkspaceError
from app.services.url_fetcher import DnsResolver, default_dns_resolver, validate_public_http_url

logger = logging.getLogger("workspace.media")

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODELS: dict[str, Any] = {}

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


class AudioTranscriberProtocol(Protocol):
    """Protocol for audio transcription backends (allows deterministic test stubs)."""

    def transcribe_segments(
        self, file_path: str, model_name: str
    ) -> list[tuple[float, float, str]]: ...


def _get_whisper_model(model_name: str) -> Any:
    with _WHISPER_LOCK:
        model = _WHISPER_MODELS.get(model_name)
        if model is None:
            from faster_whisper import WhisperModel

            model = WhisperModel(model_name, device="cpu", compute_type="int8")
            _WHISPER_MODELS[model_name] = model
        return model


class FasterWhisperTranscriber:
    """Memory-bounded local faster-whisper transcriber under a single model lock."""

    def transcribe_segments(
        self, file_path: str, model_name: str
    ) -> list[tuple[float, float, str]]:
        model = _get_whisper_model(model_name)
        with _WHISPER_LOCK:
            segments, _info = model.transcribe(file_path, vad_filter=True)
            return [
                (float(seg.start), float(seg.end), str(seg.text or "").strip())
                for seg in segments
                if str(seg.text or "").strip()
            ]


def _group_timestamped_segments(
    segments: list[tuple[float, float, str]],
    *,
    chunk_tokens: int,
) -> list[tuple[dict[str, Any], str]]:
    """Merge consecutive caption/transcript segments up to chunk_tokens*4 keeping t_start."""
    if not segments:
        return []

    max_chars = max(200, chunk_tokens * 4)
    units: list[tuple[dict[str, Any], str]] = []
    cur_start: float | None = None
    buf: list[str] = []
    cur_chars = 0

    for start_sec, _end_sec, text in segments:
        cleaned = " ".join(text.split())
        if not cleaned:
            continue
        if cur_start is None:
            cur_start = round(max(0.0, float(start_sec)), 2)
        if buf and cur_chars + len(cleaned) + 1 > max_chars:
            units.append(({"t_start": cur_start}, " ".join(buf)))
            cur_start = round(max(0.0, float(start_sec)), 2)
            buf = [cleaned]
            cur_chars = len(cleaned)
        else:
            buf.append(cleaned)
            cur_chars += len(cleaned) + 1

    if buf and cur_start is not None:
        units.append(({"t_start": cur_start}, " ".join(buf)))
    return units


async def extract_audio_units(
    file_path: str,
    *,
    whisper_model: str,
    chunk_tokens: int,
    transcriber: AudioTranscriberProtocol | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """Transcribe an audio file in a background thread into timestamped t_start units."""
    active = transcriber or FasterWhisperTranscriber()
    segments = await asyncio.to_thread(
        active.transcribe_segments, file_path, whisper_model
    )
    return _group_timestamped_segments(segments, chunk_tokens=chunk_tokens)


def extract_youtube_video_id(raw_url: str) -> str:
    """Extract canonical YouTube video ID from watch, youtu.be, shorts, embed, or live URLs."""
    parsed = urlparse(raw_url.strip())
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    video_id = ""
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/", 1)[0]
    elif host in {"youtube.com", "youtube-nocookie.com"}:
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2:
                video_id = parts[1]

    if not video_id or not _VIDEO_ID_RE.match(video_id):
        raise WorkspaceError(
            400,
            "bad_input",
            "Invalid YouTube URL: could not extract a valid video ID.",
        )
    return video_id


def _default_youtube_fetch(video_id: str) -> list[tuple[float, float, str]]:
    from youtube_transcript_api import (
        IpBlocked,
        NoTranscriptFound,
        RequestBlocked,
        TranscriptsDisabled,
        YouTubeTranscriptApi,
        YouTubeTranscriptApiException,
    )

    api = YouTubeTranscriptApi()
    try:
        fetched = api.fetch(video_id)
    except NoTranscriptFound:
        # Fall back to any available transcript language for the video
        try:
            transcript_list = api.list(video_id)
            available = list(transcript_list)
            if not available:
                raise WorkspaceError(
                    400,
                    "bad_input",
                    "No captions/transcripts exist for this YouTube video. Upload the audio file or paste a transcript instead.",
                )
            fetched = available[0].fetch()
        except (IpBlocked, RequestBlocked) as exc:
            raise WorkspaceError(
                400,
                "bad_input",
                "YouTube blocked caption retrieval from this server's IP (common on cloud VPS). Please download and upload the transcript or audio file instead.",
            ) from exc
        except YouTubeTranscriptApiException as exc:
            raise WorkspaceError(
                400,
                "bad_input",
                "YouTube transcript unavailable. Please upload the audio file or paste the transcript text instead.",
            ) from exc
    except (IpBlocked, RequestBlocked) as exc:
        raise WorkspaceError(
            400,
            "bad_input",
            "YouTube blocked caption retrieval from this server's IP (common on cloud VPS). Please download and upload the transcript or audio file instead.",
        ) from exc
    except TranscriptsDisabled as exc:
        raise WorkspaceError(
            400,
            "bad_input",
            "Captions are disabled for this YouTube video. Please upload the audio file or paste the transcript text instead.",
        ) from exc
    except YouTubeTranscriptApiException as exc:
        raise WorkspaceError(
            400,
            "bad_input",
            f"Could not fetch YouTube captions ({type(exc).__name__}). Please upload the transcript or audio file instead.",
        ) from exc

    return [
        (
            float(getattr(snippet, "start", 0.0)),
            float(getattr(snippet, "start", 0.0)) + float(getattr(snippet, "duration", 0.0)),
            str(getattr(snippet, "text", "") or "").strip(),
        )
        for snippet in fetched
        if str(getattr(snippet, "text", "") or "").strip()
    ]


YouTubeTranscriptFetcher = Callable[[str], list[tuple[float, float, str]]]


async def fetch_youtube_transcript_units(
    url: str,
    *,
    settings: Settings,
    resolver: DnsResolver = default_dns_resolver,
    transcript_fetcher: YouTubeTranscriptFetcher | None = None,
) -> tuple[str, str, list[tuple[dict[str, Any], str]], str]:
    """Validate YouTube URL, fetch captions without proxy workarounds, and return t_start units."""
    safe_url = await validate_public_http_url(url, resolver=resolver)
    video_id = extract_youtube_video_id(safe_url)
    fetcher = transcript_fetcher or _default_youtube_fetch

    segments = await asyncio.to_thread(fetcher, video_id)
    units = _group_timestamped_segments(segments, chunk_tokens=settings.chunk_tokens)
    if not units:
        raise WorkspaceError(
            400,
            "bad_input",
            "YouTube returned an empty transcript. Please upload the audio file or paste the transcript text instead.",
        )

    title = f"YouTube ({video_id})"
    joined = "\n".join(text for _, text in units)
    content_hash = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return title, safe_url, units, content_hash
