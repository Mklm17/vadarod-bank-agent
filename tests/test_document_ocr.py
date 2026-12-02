import asyncio
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Request

from assistant_data import _money
from document_ocr import MAX_IMAGE_BYTES, invoice_fields
from main import scan_document


def image_request(media_type: str, *chunks: bytes) -> Request:
    messages = iter({"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
                    for index, chunk in enumerate(chunks))

    async def receive():
        return next(messages)

    return Request({"type": "http", "headers": [(b"content-type", media_type.encode())]}, receive)


async def run_inline(callback, *args):
    return callback(*args)


class DocumentTests(unittest.TestCase):
    def test_extracts_labeled_invoice_fields(self):
        fields = invoice_fields("Счёт на оплату № 42\nООО «Принтком»\nИтого к оплате:\n1 320,50 BYN")
        self.assertEqual(fields, {
            "recipient": "принтком", "amount": "1320,50", "currency": "BYN", "purpose": "Оплата счёта № 42",
        })

    def test_ambiguity_and_missing_currency_are_preserved(self):
        self.assertEqual(invoice_fields("Итого 60 EUR\nК оплате 120 EUR")["amount"], "")
        self.assertEqual(invoice_fields("Итого 60 EUR\nК оплате 120 EUR")["currency"], "EUR")
        self.assertEqual(invoice_fields("Итого 320,50 ВУN")["currency"], "BYN")
        self.assertEqual(invoice_fields("Итого 60 EUR")["currency"], "EUR")
        self.assertEqual(invoice_fields("Итого 60")["currency"], "")
        self.assertEqual(invoice_fields("Назначение 320,50 BYN")["amount"], "")

    @patch("main.run_in_threadpool", new=run_inline)
    def test_upload_returns_preview_without_invoking_chat(self):
        result = {"text": "Счёт № 42", "fields": {"amount": ""}}
        with patch("main.recognize_document", return_value=result) as scan, patch("main.chat") as chat:
            response = asyncio.run(scan_document(image_request("image/png", b"first", b"second")))
        scan.assert_called_once_with(b"firstsecond", "image/png")
        chat.assert_not_called()
        self.assertEqual(response, result)

    def test_rejects_bad_type_empty_and_oversize(self):
        cases = (
            (image_request("text/plain", b"x"), 415),
            (image_request("image/jpeg", b""), 422),
            (image_request("image/webp", b"x" * MAX_IMAGE_BYTES, b"y"), 413),
        )
        for request, status in cases:
            with self.subTest(status=status), self.assertRaises(HTTPException) as error:
                asyncio.run(scan_document(request))
            self.assertEqual(error.exception.status_code, status)

    def test_negative_cashflow_retains_sign(self):
        self.assertEqual(_money(-125025, "EUR"), "−1 250,25 EUR")
        self.assertEqual(_money(125025, "BYN"), "1 250,25 BYN")
