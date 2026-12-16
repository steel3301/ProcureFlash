"""Voice interface using Whisper for STT and TTS for narration."""
from __future__ import annotations

import asyncio
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class VoiceResult:
    """Result of voice operation."""
    success: bool
    text: str = ""
    audio_path: str = ""
    latency_ms: float = 0
    error: Optional[str] = None


class VoiceInterface:
    """
    Voice interface using Whisper (STT) and TTS.
    For demo narration and voice commands.
    """

    def __init__(self):
        self._whisper_model = None
        self._tts_engine = None
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize Whisper and TTS."""
        if self._initialized:
            return

        try:
            # Try to import whisper
            import whisper
            self._whisper_model = whisper.load_model("base")
            logger.info("whisper_model_loaded", model="base")
        except ImportError:
            logger.warning("whisper_not_available_using_mock")
        except Exception as e:
            logger.warning("whisper_load_failed", error=str(e))

        try:
            # Try to import TTS
            import pyttsx3
            self._tts_engine = pyttsx3.init()
            self._tts_engine.setProperty('rate', 150)
            self._tts_engine.setProperty('volume', 0.9)
            logger.info("tts_engine_initialized")
        except ImportError:
            logger.warning("pyttsx3_not_available_using_mock")
        except Exception as e:
            logger.warning("tts_init_failed", error=str(e))

        self._initialized = True

    async def transcribe(self, audio_path: str) -> VoiceResult:
        """Transcribe audio file to text using Whisper."""
        start = time.perf_counter()

        if not self._initialized:
            await self.initialize()

        try:
            if self._whisper_model:
                result = self._whisper_model.transcribe(audio_path)
                text = result.get("text", "").strip()
            else:
                # Mock transcription for demo
                await asyncio.sleep(0.5)
                text = "Audit the Acme quote for compliance violations"

            latency = (time.perf_counter() - start) * 1000
            logger.info("transcription_complete", text=text[:50], latency_ms=latency)

            return VoiceResult(
                success=True,
                text=text,
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("transcription_failed", latency_ms=latency, error=str(e))
            return VoiceResult(
                success=False,
                latency_ms=latency,
                error=str(e),
            )

    async def transcribe_bytes(self, audio_bytes: bytes) -> VoiceResult:
        """Transcribe audio bytes to text."""
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(audio_bytes)
            temp_path = f.name

        try:
            return await self.transcribe(temp_path)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    async def synthesize(self, text: str, output_path: Optional[str] = None) -> VoiceResult:
        """Synthesize text to speech using TTS."""
        start = time.perf_counter()

        if not self._initialized:
            await self.initialize()

        try:
            if output_path is None:
                output_path = tempfile.mktemp(suffix=".wav")

            if self._tts_engine:
                self._tts_engine.save_to_file(text, output_path)
                self._tts_engine.runAndWait()
            else:
                # Mock TTS - create silent wav file
                await self._create_mock_audio(output_path, len(text) * 50)

            latency = (time.perf_counter() - start) * 1000
            logger.info("tts_complete", text=text[:50], latency_ms=latency, output=output_path)

            return VoiceResult(
                success=True,
                text=text,
                audio_path=output_path,
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("tts_failed", latency_ms=latency, error=str(e))
            return VoiceResult(
                success=False,
                latency_ms=latency,
                error=str(e),
            )

    async def _create_mock_audio(self, path: str, duration_ms: int) -> None:
        """Create a minimal valid WAV file for mock TTS."""
        import wave
        import struct

        sample_rate = 44100
        num_samples = int(sample_rate * duration_ms / 1000)

        with wave.open(path, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            # Write silence
            wav.writeframes(b'\x00\x00' * num_samples)

    async def narrate_demo_step(self, step: str, details: str = "") -> VoiceResult:
        """Narrate a demo step for the Grand Finale."""
        narrations = {
            "upload": "Uploading vendor quote for compliance audit.",
            "extraction": "Extracting structured data from document using SLM.",
            "retrieval": "Retrieving relevant policies and vendor history.",
            "verdict": "Generating compliance verdicts with citations.",
            "memory_hit": "Historical memory hit: Acme granted 3% discount in Q4 2026.",
            "strategy": "Generating negotiation strategy for escalated violations.",
            "counter_offer": "Sending counter-offer email to vendor.",
            "approval": "Posting approval card to Slack for manager review.",
            "po_submit": "Submitting purchase order to vendor portal via browser automation.",
            "audit": "Exporting complete audit trail with latency metrics.",
            "complete": "Audit complete. All stages within sub-200ms target.",
        }

        text = narrations.get(step, f"Step: {step}")
        if details:
            text += f" {details}"

        return await self.synthesize(text)

    async def cleanup(self) -> None:
        """Cleanup resources."""
        if self._tts_engine:
            try:
                self._tts_engine.stop()
            except Exception:
                pass
        self._initialized = False


# Global instance
_voice_interface: VoiceInterface | None = None


def get_voice_interface() -> VoiceInterface:
    """Get or create global voice interface."""
    global _voice_interface
    if _voice_interface is None:
        _voice_interface = VoiceInterface()
    return _voice_interface