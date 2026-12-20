"""Одноузловая сеть с подписанными блоками и воспроизведением состояния из SQLite."""

import argparse
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from threading import RLock

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from contracts import ACCOUNTS, SELLER, VALIDATOR, Rejected, State

ZERO = "0" * 64


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(encode(data)).hexdigest()


class IntegrityError(RuntimeError):
    """Сохранённая история не прошла проверку."""


def replay(rows, genesis):
    """Проверка по открытым ключам. Применяется и к базе, и к выгруженному журналу."""
    state = State()
    blocks = []
    previous, timestamp = ZERO, 0
    try:
        keys = {
            user: Ed25519PublicKey.from_public_bytes(bytes.fromhex(value))
            for user, value in genesis["keys"].items()
        }
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise IntegrityError("Неверные открытые ключи участников.") from exc
    if set(keys) != {VALIDATOR, *ACCOUNTS}:
        raise IntegrityError("Неполный или неизвестный состав участников.")
    for i, (height, raw) in enumerate(rows):
        try:
            block = json.loads(raw)
            tx = block["tx"]
            payload = {k: tx[k] for k in ("sender", "action", "args", "time", "previous")}
            sender = tx["sender"]
            body = {k: block[k] for k in ("height", "tx", "state_hash")}
            if (
                height != i
                or block["height"] != i
                or tx["previous"] != previous
                or type(tx["time"]) is not int
                or tx["time"] < timestamp
                or digest(body) != block["hash"]
                or encode(block) != raw
                or set(block) != {*body, "hash", "seal"}
                or set(tx) != {*payload, "signature"}
            ):
                raise IntegrityError(f"Нарушена структура блока № {i}.")
            keys[VALIDATOR].verify(bytes.fromhex(block["seal"]), bytes.fromhex(block["hash"]))
            keys[sender].verify(bytes.fromhex(tx["signature"]), encode(payload))
            if i == 0:
                if (
                    sender != VALIDATOR
                    or tx["action"] != "genesis"
                    or encode(tx["args"]) != encode(genesis)
                ):
                    raise IntegrityError("Начальный блок не совпадает с параметрами сети.")
            else:
                state.execute(sender, tx["action"], tx["args"], tx["time"])
            if digest(asdict(state)) != block["state_hash"]:
                raise IntegrityError(f"Неверное состояние после блока № {i}.")
        except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
            raise IntegrityError(f"Не удалось подтвердить блок № {i}.") from exc
        previous, timestamp = block["hash"], tx["time"]
        blocks.append(block)
    if not blocks:
        raise IntegrityError("Начальный блок отсутствует.")
    return state, blocks


def verify_export(path, expected_tip=None):
    try:
        data = json.loads(Path(path).read_bytes())
        public = data[0]["tx"]["args"]["keys"]
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise IntegrityError("Файл не содержит начального блока LotChain.") from exc
    _, blocks = replay(enumerate(map(encode, data)), {"protocol": 1, "keys": public, "accounts": ACCOUNTS})
    tip = blocks[-1]["hash"]
    if expected_tip is not None and expected_tip != tip:
        raise IntegrityError("Последний хеш отличается от контрольного.")
    return len(blocks), tip


def demo_transactions(now):
    car = {
        "name": "Bugatti Chiron",
        "vin": "VF9SP3V38KM795001",
        "year": 2019,
        "mileage": 4200,
        "city": "Москва",
        "case": "КД-042/2025",
        "value": 245_000_000,
        "symbol": "CHR",
        "supply": 10_000,
    }
    yield now - 2400, SELLER, "mint", car
    yield now - 2250, SELLER, "list", {"asset": 1, "quantity": 65, "price": 24_000}
    for i, (user, quantity) in enumerate([("georgiy", 10), ("anna", 30), ("ivan", 25)]):
        yield now - 2200 + i * 60, user, "buy", {"offer": 1, "quantity": quantity}
    yield now - 1950, "anna", "list", {"asset": 1, "quantity": 15, "price": 25_000}
    yield now - 1900, "ivan", "list", {"asset": 1, "quantity": 8, "price": 25_500}
    yield (
        now - 1800,
        SELLER,
        "open",
        {"asset": 1, "quantity": 100, "start": 2_000_000, "step": 50_000, "duration": 86400},
    )
    bids = [
        (1550, "max", 2_000_000),
        (1345, "ivan", 2_100_000),
        (1080, "anna", 2_150_000),
        (867, "max", 2_250_000),
        (598, "ivan", 2_300_000),
        (341, "anna", 2_350_000),
        (129, "max", 2_450_000),
    ]
    for ago, user, amount in bids:
        yield now - ago, user, "bid", {"auction": 1, "amount": amount}


class Chain:
    def __init__(self, directory, *, clock=time.time, demo=True):
        self.lock = RLock()
        self.clock = clock
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        self.db = root / "chain.sqlite3"
        self.key_path = root / "wallets.json"
        if not self.key_path.exists():
            if self.db.exists():
                raise IntegrityError("Не найден файл ключей этой сети.")
            keys = {
                k: Ed25519PrivateKey.generate().private_bytes_raw().hex() for k in [VALIDATOR, *ACCOUNTS]
            }
            with self.key_path.open("x", encoding="utf-8") as file:
                json.dump(keys, file)
        raw_keys = json.loads(self.key_path.read_text(encoding="utf-8"))
        self.keys = {
            u: Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key)) for u, key in raw_keys.items()
        }
        self.public = {u: k.public_key().public_bytes_raw().hex() for u, k in self.keys.items()}
        self.genesis = {"protocol": 1, "keys": self.public, "accounts": ACCOUNTS}
        self.blocks = []
        self.state = State()
        if self.db.exists():
            self.state, self.blocks = self._replay()
        else:
            now = int(clock())
            with closing(sqlite3.connect(self.db)) as con, con:
                con.execute("BEGIN IMMEDIATE")
                con.execute("CREATE TABLE blocks (height INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
                self._append(con, VALIDATOR, "genesis", self.genesis, now - 2500 if demo else now)
                if demo:
                    for timestamp, user, action, args in demo_transactions(now):
                        self._append(con, user, action, args, timestamp)

    def _build(self, sender, action, args, now):
        previous = self.blocks[-1]["hash"] if self.blocks else ZERO
        tx = {"sender": sender, "action": action, "args": args, "time": now, "previous": previous}
        signed_tx = {**tx, "signature": self.keys[sender].sign(encode(tx)).hex()}
        state = deepcopy(self.state)
        if action != "genesis":
            state.execute(sender, action, args, now)
        body = {"height": len(self.blocks), "tx": signed_tx, "state_hash": digest(asdict(state))}
        block_hash = digest(body)
        signature = self.keys[VALIDATOR].sign(bytes.fromhex(block_hash)).hex()
        return {**body, "hash": block_hash, "seal": signature}, state

    def _append(self, con, sender, action, args, now):
        block, state = self._build(sender, action, args, now)
        con.execute("INSERT INTO blocks VALUES (?, ?)", (block["height"], encode(block)))
        self.blocks.append(block)
        self.state = state
        return block

    def _replay(self):
        with closing(sqlite3.connect(self.db)) as con:
            return replay(con.execute("SELECT height,payload FROM blocks ORDER BY height"), self.genesis)

    def verify(self):
        with self.lock:
            state, blocks = self._replay()
            if state != self.state or blocks[-1]["hash"] != self.blocks[-1]["hash"]:
                raise IntegrityError("Сохранённая история расходится с состоянием узла.")
            return len(blocks)

    def _commit(self, sender, action, args, now):
        if now < self.blocks[-1]["tx"]["time"]:
            raise Rejected("Системное время отстаёт от последнего блока. Проверьте часы.")
        block, state = self._build(sender, action, deepcopy(args), now)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT payload FROM blocks ORDER BY height DESC LIMIT 1").fetchone()
            if not row or row[0] != encode(self.blocks[-1]):
                raise IntegrityError("Цепочка изменилась вне узла. Проверьте её перед продолжением.")
            con.execute("INSERT INTO blocks VALUES (?, ?)", (block["height"], encode(block)))
        self.blocks.append(block)
        self.state = state
        return block

    def settle(self):
        with self.lock:
            now = int(self.clock())
            for auction in self.state.auctions.values():
                if auction.closed is None and auction.end <= now:
                    self._commit(VALIDATOR, "close", {"auction": auction.id}, now)
            return now

    def submit(self, sender, action, args, expected_hash=None):
        with self.lock:
            now = self.settle()
            if sender not in ACCOUNTS or action == "genesis":
                raise Rejected("Операция недоступна.")
            if expected_hash is not None and expected_hash != self.blocks[-1]["hash"]:
                raise Rejected("Условия изменились. Проверьте свежие данные и повторите операцию.")
            return self._commit(sender, action, args, now)

    def snapshot(self):
        with self.lock:
            now = self.settle()
            return self.state, tuple(self.blocks), now


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Проверка выгрузки LotChain без доступа к кошелькам")
    parser.add_argument("file", type=Path)
    parser.add_argument("--tip", help="Ожидаемый хеш последнего блока")
    options = parser.parse_args()
    try:
        count, tip = verify_export(options.file, options.tip)
    except (IntegrityError, OSError) as exc:
        parser.error(str(exc))
    print(f"Проверено блоков: {count}. Последний хеш: {tip}")
