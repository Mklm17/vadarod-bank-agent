import asyncio
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Request

from main import transcribe, voice_status
from voice import MAX_AUDIO_BYTES, VoiceError, normalize_spoken_amount


def voice_request(media_type: str, *chunks: bytes) -> Request:
    messages = iter({"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
                    for index, chunk in enumerate(chunks))

    async def receive():
        return next(messages)

    return Request({"type": "http", "headers": [(b"content-type", media_type.encode())]}, receive)


async def run_inline(callback, *args):
    return callback(*args)


@patch("main.run_in_threadpool", new=run_inline)
class VoiceEndpointTests(unittest.TestCase):
    def test_numeric_rubles_and_kopecks_keep_the_fraction(self):
        self.assertEqual(normalize_spoken_amount("Переведи 320 рублей 5 копеек."), "Переведи 320,05 рублей.")
        self.assertEqual(normalize_spoken_amount("Переведи 320,50 BYN."), "Переведи 320,50 BYN.")
        self.assertEqual(normalize_spoken_amount("320 российских рублей 50 копеек"), "320 российских рублей 50 копеек")

    def test_decodes_browser_mime_and_returns_editable_text(self):
        with patch("main.transcribe_voice", return_value="Какой остаток на счёте?") as speech:
            response = asyncio.run(transcribe(voice_request("audio/webm;codecs=opus", b"first", b"second")))
        speech.assert_called_once_with(b"firstsecond", "audio/webm")
        self.assertEqual(response, {"text": "Какой остаток на счёте?"})

    def test_rejects_bad_type_empty_and_oversize_before_decoding(self):
        cases = (
            (voice_request("text/plain", b"x"), 415),
            (voice_request("audio/ogg", b""), 422),
            (voice_request("audio/mp4", b"x" * MAX_AUDIO_BYTES, b"y"), 413),
        )
        with patch("main.transcribe_voice") as speech:
            for request, status in cases:
                with self.subTest(status=status), self.assertRaises(HTTPException) as error:
                    asyncio.run(transcribe(request))
                self.assertEqual(error.exception.status_code, status)
        speech.assert_not_called()

    def test_model_unavailable_keeps_voice_optional(self):
        with patch("main.voice_ready", return_value=False):
            self.assertEqual(voice_status(), {"available": False})
        with patch("main.transcribe_voice", side_effect=VoiceError(503, "Модель недоступна")):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(transcribe(voice_request("audio/wav", b"data")))
        self.assertEqual(error.exception.status_code, 503)
