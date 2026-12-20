"""Последовательная запись и проверка контрольной цепочки во временном каталоге."""

import argparse
from tempfile import TemporaryDirectory
from time import perf_counter

from chain import Chain, encode


def measure(count):
    with TemporaryDirectory() as folder:
        chain = Chain(folder)
        start = perf_counter()
        for index in range(count):
            sender, receiver = ("georgiy", "anna") if index % 2 == 0 else ("anna", "georgiy")
            chain.submit(sender, "gift", {"asset": 1, "to": receiver, "quantity": 1})
        elapsed = perf_counter() - start
        start = perf_counter()
        blocks = chain.verify()
        replay = perf_counter() - start
        mean = sum(len(encode(b)) for b in chain.blocks[-count:]) / count
        print(f"Переводов: {count}, запись: {elapsed:.3f} с, {count / elapsed:.1f} операций/с")
        print(f"Средний размер нового блока: {mean:.0f} байт")
        print(f"Проверено блоков: {blocks}, затрачено: {replay:.3f} с")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("Укажите положительное число операций")
    measure(args.count)
