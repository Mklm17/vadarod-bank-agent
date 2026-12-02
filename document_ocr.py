"""Локальное распознавание фотографий документов и извлечение полей счёта."""

import importlib.util
import os
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock

from assistant_data import AMOUNT_NUMBER
from bank_mock import counterparty_in_message


MODEL_DIR = Path(__file__).with_name(".ocr-model")
READY_MARKER = MODEL_DIR / "ready"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
IMAGE_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
OCR_LOCK = Lock()

TOTAL = re.compile(
    rf"\b(?:итого\s+к\s+оплате|всего\s+к\s+оплате|сумма\s+к\s+оплате|к\s+оплате|итого)"
    rf"[ \t]*[:=]?[ \t]*(?:\r?\n[ \t]*)?({AMOUNT_NUMBER})(?![\d,.])"
    r"[ \t]*([BВ][YУ][NН]|EUR|USD|RUB|бел\.?\s*руб\.?|белорусских рублей)?",
    re.IGNORECASE,
)
INVOICE = re.compile(r"\bсч[её]т(?:-фактура)?(?:\s+на оплату)?\s*(?:№|номер|N[°ºo])\s*([\w/-]{1,32})", re.IGNORECASE)


class DocumentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def document_ready() -> bool:
    weights = ("PP-OCRv6_det_small.onnx", "ch_ppocr_mobile_v2.0_cls_mobile.onnx", "cyrillic_PP-OCRv5_rec_mobile.onnx")
    return (
        os.environ.get("VADAROD_ENABLE_OCR", "1") != "0"
        and READY_MARKER.is_file()
        and all((MODEL_DIR / name).is_file() for name in weights)
        and all(importlib.util.find_spec(name) for name in ("rapidocr", "PIL", "onnxruntime"))
    )


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

    return RapidOCR(params={
        "Global.model_root_dir": str(MODEL_DIR),
        "Det.engine_type": EngineType.ONNXRUNTIME,
        "Cls.engine_type": EngineType.ONNXRUNTIME,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Rec.lang_type": LangRec.CYRILLIC,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Rec.model_type": ModelType.MOBILE,
    })


def invoice_fields(text: str) -> dict:
    totals = set()
    for amount, currency in TOTAL.findall(text):
        value = "".join(amount.split()).replace(".", ",")
        code = currency.upper() if currency.upper() in ("EUR", "USD", "RUB") else "BYN" if currency else ""
        totals.add((value, code))
    amount = next(iter(totals))[0] if len(totals) == 1 else ""
    codes = {code for _, code in totals}
    currency = next(iter(codes)) if len(codes) == 1 else ""
    invoice = INVOICE.search(text)
    return {
        "recipient": counterparty_in_message(text) or "",
        "amount": amount,
        "currency": currency,
        "purpose": f"Оплата счёта № {invoice[1]}" if invoice else "",
    }


def recognize_document(payload: bytes, media_type: str) -> dict:
    if not document_ready():
        raise DocumentError(503, "Модель распознавания документов ещё не установлена.")
    if not OCR_LOCK.acquire(blocking=False):
        raise DocumentError(429, "Распознаётся другой документ. Повторите через несколько секунд.")
    try:
        import numpy as np
        from PIL import Image, ImageOps, UnidentifiedImageError

        try:
            with Image.open(BytesIO(payload), formats=[IMAGE_FORMATS[media_type]]) as source:
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise DocumentError(413, "Разрешение снимка слишком большое. Уменьшите фото.")
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((2200, 2200))
        except Image.DecompressionBombError as error:
            raise DocumentError(413, "Разрешение снимка слишком большое. Уменьшите фото.") from error
        except (UnidentifiedImageError, OSError, ValueError) as error:
            raise DocumentError(422, "Файл не удалось прочитать. Выберите фотографию JPEG, PNG или WebP.") from error

        try:
            result = _engine()(np.asarray(image)[:, :, ::-1].copy())
        except (OSError, RuntimeError, ValueError) as error:
            raise DocumentError(503, "Распознавание временно недоступно.") from error
        text = "\n".join(result.txts or ()).strip()[:8000]
        if not text:
            raise DocumentError(422, "На снимке не найден читаемый текст. Сфотографируйте документ при хорошем свете.")
        return {"text": text, "fields": invoice_fields(text)}
    finally:
        OCR_LOCK.release()


if __name__ == "__main__":
    MODEL_DIR.mkdir(exist_ok=True)
    sample = Path(__file__).with_name("static") / "demo-invoice.png"
    result = _engine()(str(sample))
    if not result.txts:
        raise SystemExit("Проверочный счёт не распознан.")
    READY_MARKER.touch()
