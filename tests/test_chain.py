import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy

import pytest

from chain import Chain, IntegrityError, demo_transactions, encode, verify_export
from contracts import ACCOUNTS, Rejected, State

NOW = 1_800_000_000


@pytest.fixture
def chain(tmp_path):
    return Chain(tmp_path, clock=lambda: NOW)


def vehicle():
    return next(demo_transactions(NOW))[3] | {"vin": "VF9SP3V38KM795002", "symbol": "BGT", "supply": 100}


def test_seed_and_restart(chain, tmp_path):
    assert chain.verify() == 16
    assert chain.state.assets[1].supply == 10000
    assert chain.state.assets[1].balances["georgiy"] == 10
    assert chain.state.cash["georgiy"] == 5_000_000
    assert chain.state.held("max") == 2_450_000
    chain.submit("georgiy", "bid", {"auction": 1, "amount": 2_500_000})
    saved = Chain(tmp_path, clock=lambda: NOW)
    assert saved.state == chain.state
    assert saved.blocks[-1] == chain.blocks[-1]
    assert saved.verify() == 17


def test_refund_raise_and_early_settlement(chain):
    bank_before = chain.state.cash["bank"]
    chain.submit("georgiy", "bid", {"auction": 1, "amount": 3_000_000})
    assert chain.state.cash["max"] == ACCOUNTS["max"][1]
    chain.submit("georgiy", "bid", {"auction": 1, "amount": 5_000_000})
    assert chain.state.cash["georgiy"] == 0
    assert chain.state.held("georgiy") == 5_000_000
    chain.submit("bank", "close", {"auction": 1})
    assert chain.state.cash["bank"] == bank_before + 5_000_000
    assert chain.state.held("georgiy") == 0
    assert chain.state.assets[1].balances["georgiy"] == 110
    with pytest.raises(Rejected):
        chain.submit("bank", "close", {"auction": 1})
    with pytest.raises(Rejected):
        chain.submit("anna", "bid", {"auction": 1, "amount": 6_000_000})
    assert chain.verify() == 19


@pytest.mark.parametrize(
    ("sender", "action", "args"),
    [
        ("bank", "bid", {"auction": 1, "amount": 2_500_000}),
        ("georgiy", "bid", {"auction": 1, "amount": 2_450_000}),
        ("georgiy", "bid", {"auction": 1, "amount": 2_500_001}),
        ("georgiy", "bid", {"auction": 1, "amount": 5_050_000}),
        ("georgiy", "close", {"auction": 1}),
        ("georgiy", "list", {"asset": 1, "price": 100, "quantity": -1}),
        ("georgiy", "list", {"asset": 1, "price": 0, "quantity": 2}),
        ("georgiy", "gift", {"asset": 1, "to": "anna", "quantity": 11}),
        ("georgiy", "gift", {"asset": 1, "to": "georgiy", "quantity": 1}),
        ("georgiy", "gift", {"asset": 1, "to": "unregistered", "quantity": 1}),
        ("georgiy", "gift", {"asset": 1, "to": "anna", "quantity": True}),
        ("georgiy", "gift", {"asset": 1, "to": "anna", "quantity": 0.1}),
        ("georgiy", "redeem", {"asset": 1}),
        ("georgiy", "cancel", {"offer": 2}),
        ("anna", "buy", {"offer": 2, "quantity": 1}),
        ("georgiy", "buy", {"offer": 2, "quantity": 16}),
        ("bank", "buy", {"offer": 2, "quantity": 1}),
        ("anna", "mint", vehicle()),
        ("bank", "mint", vehicle() | {"vin": "VF9SP3V38KM795001"}),
        ("bank", "mint", vehicle() | {"vin": "INVALID"}),
        ("bank", "mint", vehicle() | {"symbol": "CHR"}),
        ("bank", "mint", vehicle() | {"supply": 1}),
        ("bank", "open", {"asset": 1, "quantity": 1, "start": 10, "step": 1, "duration": 30}),
        ("node", "close", {"auction": 1}),
        ("georgiy", "genesis", {}),
    ],
)
def test_atomic_rejection(chain, sender, action, args):
    old = deepcopy(chain.state)
    with pytest.raises(Rejected):
        chain.submit(sender, action, args)
    assert chain.state == old
    assert chain.verify() == 16


def test_exact_deadline_automatic_and_once(chain):
    deadline = chain.state.auctions[1].end
    chain.clock = lambda: deadline
    with pytest.raises(Rejected):
        chain.submit("anna", "bid", {"auction": 1, "amount": 2_500_000})
    assert chain.state.auctions[1].closed == deadline
    assert chain.state.assets[1].balances["max"] == 100
    assert chain.blocks[-1]["tx"]["sender"] == "node"
    chain.settle()
    assert chain.verify() == 17


def test_unsold_and_full_redemption(chain):
    chain.submit("bank", "mint", vehicle())
    auction = {"asset": 2, "quantity": 100, "start": 500_000, "step": 5000, "duration": 30}
    chain.submit("bank", "open", auction)
    assert chain.state.assets[2].balances["bank"] == 0
    chain.clock = lambda: NOW + 30
    chain.settle()
    assert chain.state.assets[2].balances["bank"] == 100
    chain.submit("bank", "open", auction)
    chain.submit("georgiy", "bid", {"auction": 3, "amount": 500_000})
    chain.clock = lambda: NOW + 60
    chain.settle()
    chain.submit("georgiy", "redeem", {"asset": 2})
    assert chain.state.assets[2].nft_owner == "georgiy"
    assert sum(chain.state.assets[2].balances.values()) == 0
    assert chain.state.assets[1].nft_owner == "vault"
    with pytest.raises(Rejected):
        chain.submit("georgiy", "redeem", {"asset": 2})
    assert chain.verify() == 23


def test_gift_partial_sale_and_cancel(chain):
    anna_cash = chain.state.cash["anna"]
    chain.submit("georgiy", "gift", {"asset": 1, "to": "anna", "quantity": 2})
    chain.submit("georgiy", "list", {"asset": 1, "quantity": 8, "price": 100_000})
    assert chain.state.reserved("georgiy", 1) == 8
    with pytest.raises(Rejected):
        chain.submit("georgiy", "gift", {"asset": 1, "to": "anna", "quantity": 1})
    chain.submit("anna", "buy", {"offer": 4, "quantity": 3})
    assert chain.state.offers[4].quantity == 5
    assert chain.state.cash["anna"] == anna_cash - 300_000
    assert chain.state.cash["georgiy"] == 5_300_000
    assert chain.state.assets[1].balances["anna"] == 20
    chain.submit("georgiy", "cancel", {"offer": 4})
    assert chain.state.assets[1].balances["georgiy"] == 5
    assert 4 not in chain.state.offers
    assert chain.verify() == 20


def test_parallel_bids_only_one_wins(chain):
    tip = chain.blocks[-1]["hash"]

    def bid(sender):
        try:
            chain.submit(sender, "bid", {"auction": 1, "amount": 2_500_000}, tip)
        except Rejected:
            return False
        return True

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(bid, ["georgiy", "ivan", "anna"])) == 1
    assert chain.verify() == 17


def test_parallel_buy_no_double_spending(chain):
    def buy(sender):
        try:
            chain.submit(sender, "buy", {"offer": 2, "quantity": 15})
        except Rejected:
            return False
        return True

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(buy, ["georgiy", "ivan", "max"])) == 1
    assert 2 not in chain.state.offers
    assert chain.verify() == 17


@pytest.mark.parametrize("damage", ["tx", "seal", "missing", "json"])
def test_damage_detected(chain, tmp_path, damage):
    with closing(sqlite3.connect(chain.db)) as con, con:
        block = json.loads(con.execute("SELECT payload FROM blocks WHERE height=5").fetchone()[0])
        if damage == "missing":
            con.execute("DELETE FROM blocks WHERE height=5")
        else:
            if damage == "tx":
                block["tx"]["args"]["quantity"] = 1
            if damage == "seal":
                block["seal"] = "00" * 64
            raw = b"invalid" if damage == "json" else encode(block)
            con.execute("UPDATE blocks SET payload=? WHERE height=5", (raw,))
    with pytest.raises(IntegrityError):
        chain.verify()
    with pytest.raises(IntegrityError):
        Chain(tmp_path)


def test_balance_invariant():
    state = State()
    state.cash["georgiy"] += 1
    with pytest.raises(RuntimeError, match="баланс средств"):
        state.check_balances()


def test_offline_verification(chain, tmp_path):
    export = tmp_path / "lotchain.json"
    export.write_bytes(encode(chain.blocks))
    tip = chain.blocks[-1]["hash"]
    assert verify_export(export, tip) == (16, tip)
    export.write_bytes(encode(chain.blocks[:-1]))
    with pytest.raises(IntegrityError, match="контрольного"):
        verify_export(export, tip)
    data = deepcopy(chain.blocks)
    data[8]["tx"]["args"]["start"] += 1
    export.write_bytes(encode(data))
    with pytest.raises(IntegrityError, match="8"):
        verify_export(export)
