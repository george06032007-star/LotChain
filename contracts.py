"""Детерминированные контракты сети LotChain. Время и отправителя задаёт блок."""

import re
from dataclasses import dataclass, field

SELLER = "bank"
VALIDATOR = "node"
MAX_PRICE = 1_000_000_000_000
ACCOUNTS = {
    SELLER: ("Банк «Вектор»", 0),
    "georgiy": ("Самофалов Георгий", 5_240_000),
    "anna": ("Анна Петрова", 8_000_000),
    "max": ("Максим Соколов", 9_000_000),
    "ivan": ("Иван Смирнов", 7_000_000),
}
ACTIONS = {
    "genesis": "Создание сети",
    "mint": "Выпуск NFT и долей",
    "open": "Открытие аукциона",
    "bid": "Ставка",
    "close": "Завершение аукциона",
    "gift": "Дарение долей",
    "list": "Продажа долей",
    "buy": "Покупка долей",
    "cancel": "Снятие с продажи",
    "redeem": "Обмен долей на NFT",
}


class Rejected(ValueError):
    """Нарушение условий контракта, при котором транзакция отклоняется."""


def require(condition, message):
    if not condition:
        raise Rejected(message)


def number(value, field_name, lo=1, hi=MAX_PRICE):
    require(
        type(value) is int and lo <= value <= hi,
        f"Поле «{field_name}» должно содержать целое число от {lo} до {hi}.",
    )
    return value


def label(value, field_name, limit=60):
    require(
        isinstance(value, str) and 1 <= len(value.strip()) <= limit and value.isprintable(),
        f"Проверьте поле «{field_name}» (до {limit} знаков).",
    )
    return value.strip()


@dataclass
class Asset:
    id: int
    name: str
    vin: str
    year: int
    mileage: int
    city: str
    case: str
    value: int
    symbol: str
    supply: int
    issued: int
    balances: dict[str, int]
    nft_owner: str = "vault"

    def debit(self, owner, quantity):
        number(quantity, "Количество")
        require(self.balances[owner] >= quantity, "Недостаточно свободных долей.")
        self.balances[owner] -= quantity

    def gift(self, sender, to, quantity):
        require(
            isinstance(to, str) and to in ACCOUNTS and to != sender, "Укажите другого участника платформы."
        )
        self.debit(sender, quantity)
        self.balances[to] += quantity

    def redeem(self, sender):
        require(
            self.nft_owner == "vault" and self.balances[sender] == self.supply,
            "Для получения NFT соберите весь выпуск на одном счёте.",
        )
        self.debit(sender, self.supply)
        self.nft_owner = sender


@dataclass
class Bid:
    bidder: str
    amount: int
    time: int


@dataclass
class Auction:
    id: int
    asset: int
    quantity: int
    start: int
    step: int
    opened: int
    end: int
    bids: list[Bid] = field(default_factory=list)
    closed: int | None = None

    @property
    def top(self):
        return self.bids[-1] if self.bids else None

    @property
    def price(self):
        return self.top.amount if self.top else self.start

    @property
    def minimum(self):
        return self.price + self.step if self.top else self.start

    def bid(self, cash, sender, amount, now):
        require(sender != SELLER, "Продавец не может участвовать в торгах.")
        require(self.closed is None and now < self.end, "Торги уже завершены.")
        number(amount, "Ставка")
        require(amount >= self.minimum, f"Минимальная ставка {self.minimum:,} ₽.".replace(",", " "))
        require((amount - self.start) % self.step == 0, "Сумма должна соответствовать шагу ставки.")
        previous = self.top
        own_hold = previous.amount if previous and previous.bidder == sender else 0
        require(cash[sender] + own_hold >= amount, "Недостаточно средств на счёте.")
        if previous:
            cash[previous.bidder] += previous.amount
        cash[sender] -= amount
        self.bids.append(Bid(sender, amount, now))

    def close(self, asset, cash, sender, now):
        require(self.closed is None, "Расчёт уже выполнен.")
        require(
            sender == SELLER or (sender == VALIDATOR and now >= self.end),
            "Завершить торги досрочно может только продавец в деморежиме.",
        )
        self.closed = now
        if self.top:
            cash[SELLER] += self.top.amount
            asset.balances[self.top.bidder] += self.quantity
        else:
            asset.balances[SELLER] += self.quantity


@dataclass
class Offer:
    id: int
    asset: int
    owner: str
    quantity: int
    price: int
    created: int

    def buy(self, asset, cash, sender, quantity):
        require(
            sender != self.owner and sender != SELLER,
            "Выберите предложение другого участника со счёта покупателя.",
        )
        number(quantity, "Количество", hi=self.quantity)
        amount = self.price * quantity
        require(cash[sender] >= amount, "Недостаточно средств на счёте.")
        cash[sender] -= amount
        cash[self.owner] += amount
        asset.balances[sender] += quantity
        self.quantity -= quantity


@dataclass
class State:
    cash: dict[str, int] = field(default_factory=lambda: {k: v[1] for k, v in ACCOUNTS.items()})
    assets: dict[int, Asset] = field(default_factory=dict)
    auctions: dict[int, Auction] = field(default_factory=dict)
    offers: dict[int, Offer] = field(default_factory=dict)
    last_offer: int = 0

    def mint(self, now, name, vin, year, mileage, city, case, value, symbol, supply):
        vin = label(vin, "VIN", 17).upper()
        symbol = label(symbol, "Тикер", 8).upper()
        require(
            bool(re.fullmatch("[A-HJ-NPR-Z0-9]{17}", vin)),
            "VIN должен состоять из 17 латинских букв и цифр без I, O и Q.",
        )
        require(
            bool(re.fullmatch("[A-Z][A-Z0-9]{1,7}", symbol)),
            "Тикер должен содержать 2–8 латинских букв или цифр и начинаться с буквы.",
        )
        require(all(a.vin != vin for a in self.assets.values()), "Этот VIN уже токенизирован.")
        require(all(a.symbol != symbol for a in self.assets.values()), "Этот тикер уже занят.")
        uid = len(self.assets) + 1
        balances = {user: 0 for user in ACCOUNTS}
        balances[SELLER] = number(supply, "Выпуск", 2, 1_000_000)
        self.assets[uid] = Asset(
            uid,
            label(name, "Автомобиль"),
            vin,
            number(year, "Год", 1886, 2100),
            number(mileage, "Пробег", 0, 9_999_999),
            label(city, "Город", 40),
            label(case, "Договор", 40),
            number(value, "Оценка"),
            symbol,
            supply,
            now,
            balances,
        )

    def active(self, aid):
        return next((a for a in self.auctions.values() if a.asset == aid and a.closed is None), None)

    def start_auction(self, asset, now, quantity, start, step, duration):
        require(not self.active(asset.id), "Сначала завершите действующий аукцион по этому объекту.")
        number(start, "Начальная цена")
        number(step, "Шаг ставки", hi=MAX_PRICE - start)
        number(duration, "Время торгов", 10, 7 * 86400)
        asset.debit(SELLER, quantity)
        uid = len(self.auctions) + 1
        self.auctions[uid] = Auction(uid, asset.id, quantity, start, step, now, now + duration)

    def reserved(self, user, aid):
        auction = self.active(aid)
        bidding = auction.quantity if auction and user == SELLER else 0
        selling = sum(o.quantity for o in self.offers.values() if o.asset == aid and o.owner == user)
        return bidding + selling

    def held(self, user):
        return sum(
            a.price for a in self.auctions.values() if a.closed is None and a.top and a.top.bidder == user
        )

    def execute(self, sender, action, args, now):
        require(
            sender in ACCOUNTS or (sender == VALIDATOR and action == "close"), "Неизвестный отправитель."
        )
        if action in ("mint", "open"):
            require(sender == SELLER, "Для этой операции нужен профиль продавца.")
        if action == "mint":
            self.mint(now, **args)
        elif action in ("open", "gift", "list", "redeem"):
            asset = self.assets.get(number(args["asset"], "Объект"))
            require(asset is not None, "Объект не найден.")
            if action == "open":
                self.start_auction(
                    asset, now, args["quantity"], args["start"], args["step"], args["duration"]
                )
            elif action == "gift":
                asset.gift(sender, args["to"], args["quantity"])
            elif action == "redeem":
                asset.redeem(sender)
            else:
                price = number(args["price"], "Цена за токен")
                asset.debit(sender, args["quantity"])
                self.last_offer += 1
                self.offers[self.last_offer] = Offer(
                    self.last_offer,
                    asset.id,
                    sender,
                    args["quantity"],
                    price,
                    now,
                )
        elif action in ("bid", "close"):
            auction = self.auctions.get(number(args["auction"], "Аукцион"))
            require(auction is not None, "Аукцион не найден.")
            if action == "bid":
                auction.bid(self.cash, sender, args["amount"], now)
            else:
                auction.close(self.assets[auction.asset], self.cash, sender, now)
        elif action in ("buy", "cancel"):
            offer = self.offers.get(number(args["offer"], "Предложение"))
            require(offer is not None, "Предложение больше не доступно.")
            asset = self.assets[offer.asset]
            if action == "buy":
                offer.buy(asset, self.cash, sender, args["quantity"])
            else:
                require(sender == offer.owner, "Снять предложение может только его автор.")
                asset.balances[sender] += offer.quantity
                offer.quantity = 0
            if offer.quantity == 0:
                del self.offers[offer.id]
        else:
            raise Rejected("Неизвестная операция.")

        self.check_balances()

    def check_balances(self):
        total = sum(v[1] for v in ACCOUNTS.values())
        if min(self.cash.values()) < 0 or sum(self.cash[u] + self.held(u) for u in ACCOUNTS) != total:
            raise RuntimeError("Нарушен баланс средств")
        for a in self.assets.values():
            expected = a.supply if a.nft_owner == "vault" else 0
            actual = sum(a.balances[u] + self.reserved(u, a.id) for u in ACCOUNTS)
            if actual != expected or min(a.balances.values()) < 0:
                raise RuntimeError("Нарушен баланс токенов")
