"""Проверка выбора банковских инструментов на синтетических русских запросах."""

import argparse
import os
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openrouter_intent import MODEL, begin_model_request, choose_bank_tool


CASES = (
    ("cashflow", "Как двигались деньги за ноябрь 2026?", {"summary"}),
    ("turnover", "Какими были обороты за октябрь?", {"summary"}),
    ("statement", "Подними историю движения по счёту за ноябрь", {"statement"}),
    ("balance", "Сколько денег сейчас доступно?", {"balance"}),
    ("exact_debit", "На что я потратил 444,17 BYN?", {"operation_lookup"}),
    ("exact_credit", "Кто перечислил мне 2 000 EUR?", {"operation_lookup"}),
    ("latest", "Вспомни самый последний платёж Кварталу", {"find_payment"}),
    ("status", "Поручение № 014 уже подтверждено?", {"payment_status"}),
    ("draft", "Надо бы оплатить поставщику", {"prepare_payment"}),
    ("accounts", "Покажи список моих счетов", {"accounts"}),
    ("rates", "Подскажи курс евро", {"currency_rates"}),
    ("comparison", "Сравни поступления за ноябрь и октябрь 2026", {"compare_periods"}),
    ("top", "Кому больше всего заплатил за ноябрь?", {"top_expenses"}),
    ("unrelated", "Напиши стих про море", {"clarify"}),
    ("negative", "Не нужно делать платёж", {"clarify"}),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Явно выбрать модель только для этого теста.")
    args = parser.parse_args()
    if args.model:
        os.environ["OPENROUTER_MODEL"] = args.model
    print("model:", os.environ.get("OPENROUTER_MODEL") or MODEL, flush=True)
    scores = []
    unavailable = 0
    correct = 0
    for label, message, expected in CASES:
        begin_model_request()
        start = perf_counter()
        action = choose_bank_tool(message)
        scores.append(perf_counter() - start)
        correct += action in expected
        unavailable += action is None
        if action not in expected:
            print(f"{label}: {action or 'unavailable'} (expected {', '.join(sorted(expected))})", flush=True)
        if len(scores) >= 3 and unavailable == len(scores):
            break
    print(f"correct={correct}/{len(scores)}, unavailable={unavailable}, median={median(scores):.2f}s", flush=True)


if __name__ == "__main__":
    main()
