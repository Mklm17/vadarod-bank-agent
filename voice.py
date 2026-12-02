"""Локальное распознавание русской речи в коротких сообщениях."""

import importlib.util
import os
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock


MODEL_ID = "Systran/faster-whisper-base"
MODEL_DIR = Path(__file__).with_name(".voice-model")
MAX_AUDIO_BYTES = 4 * 1024 * 1024
MAX_AUDIO_SECONDS = 32
SAMPLE_RATE = 16000
AUDIO_FORMATS = {
    "audio/webm": "matroska", "audio/ogg": "ogg", "audio/mp4": "mov",
    "audio/wav": "wav", "audio/x-wav": "wav",
}
_decode_lock = Lock()
SPOKEN_MINOR = re.compile(
    r"(?<![\d,.])(\d[\d \u00a0\u202f]*?)\s+((?:белорусских\s+)?руб(?:ль|ля|лей)|BYN)"
    r"\s*[,]?\s*(\d{1,2})\s+копе(?:йка|йки|ек)\b",
    re.IGNORECASE,
)


def normalize_spoken_amount(text: str) -> str:
    return SPOKEN_MINOR.sub(lambda match: f"{match[1]},{int(match[3]):02d} {match[2]}", text)


def normalize_transcript(text: str) -> str:
    text = re.sub(r"^вереведи\b", lambda match: "Переведи" if match[0][0].isupper() else "переведи",
                  text, flags=re.IGNORECASE)
    return normalize_spoken_amount(text)


class VoiceError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def voice_ready() -> bool:
    return (
        os.environ.get("VADAROD_ENABLE_VOICE", "1") != "0"
        and all((MODEL_DIR / name).is_file() for name in ("config.json", "model.bin", "tokenizer.json"))
        and importlib.util.find_spec("faster_whisper") is not None
    )


@lru_cache(maxsize=1)
def _recognizer():
    from faster_whisper import WhisperModel

    return WhisperModel(str(MODEL_DIR), device="cpu", compute_type="int8", local_files_only=True)


def _decode_audio(payload: bytes, media_type: str):
    import av
    import numpy as np

    try:
        with av.open(BytesIO(payload), format=AUDIO_FORMATS[media_type], options={"probesize": "1048576"}) as source:
            if not source.streams.audio:
                raise VoiceError(422, "В записи нет звука.")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            samples = []
            total = 0
            for frame in source.decode(audio=0):
                for converted in resampler.resample(frame):
                    total += converted.samples
                    if total > MAX_AUDIO_SECONDS * SAMPLE_RATE:
                        raise VoiceError(413, "Запишите сообщение длиной до 30 секунд.")
                    samples.append(converted.to_ndarray().reshape(-1))
            samples.extend(frame.to_ndarray().reshape(-1) for frame in resampler.resample(None))
    except (av.error.FFmpegError, OSError, EOFError) as error:
        raise VoiceError(422, "Не удалось прочитать аудиозапись. Запишите сообщение ещё раз.") from error
    if not samples or total < SAMPLE_RATE // 4:
        raise VoiceError(422, "Запись слишком короткая. Произнесите вопрос и повторите.")
    return np.concatenate(samples).astype(np.float32) / 32768.0


def transcribe_voice(payload: bytes, media_type: str) -> str:
    if not voice_ready():
        raise VoiceError(503, "Голосовой ввод недоступен. Можно написать вопрос в чате.")
    if not _decode_lock.acquire(blocking=False):
        raise VoiceError(429, "Распознаётся другая запись. Повторите через несколько секунд.")
    try:
        audio = _decode_audio(payload, media_type)
        segments, _ = _recognizer().transcribe(
            audio, language="ru", beam_size=5, vad_filter=True, condition_on_previous_text=False,
            hotwords="зарплата, переведи, поручение, получатель, контрагент, выписка, белорусских рублей, копеек",
        )
        text = " ".join(segment.text.strip() for segment in segments if segment.text.strip())
        if not text:
            raise VoiceError(422, "Речь в записи не распознана. Попробуйте ещё раз.")
        return normalize_transcript(text)[:1000]
    except (OSError, RuntimeError) as error:
        raise VoiceError(503, "Не удалось распознать речь. Можно написать вопрос в чате.") from error
    finally:
        _decode_lock.release()


if __name__ == "__main__":
    from huggingface_hub import snapshot_download

    snapshot_download(
        MODEL_ID,
        local_dir=MODEL_DIR,
        allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"],
        token=False,
    )
