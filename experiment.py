"""Сравнение шага аукциона на одинаковых наборах предельных цен участников."""

import csv
from math import sqrt
from pathlib import Path
from random import Random
from statistics import mean, stdev

from contracts import ACCOUNTS, SELLER, Auction

OUT = Path(__file__).parent / "results"
BUYERS = tuple(name for name in ACCOUNTS if name != SELLER)
STEPS = (25_000, 50_000, 100_000, 200_000)
START = 2_000_000
SEED = 5252
TRIALS = 10_000


def run_auction(limits, step):
    """Каждый участник по очереди ставит минимум, если он ещё не лидер."""
    auction = Auction(1, 1, 100, START, step, 0, 86_400)
    cash = {name: data[1] for name, data in ACCOUNTS.items()}
    while True:
        before = len(auction.bids)
        for name, limit in zip(BUYERS, limits, strict=True):
            if auction.top and auction.top.bidder == name:
                continue
            if auction.minimum <= limit:
                auction.bid(cash, name, auction.minimum, len(auction.bids))
        if before == len(auction.bids):
            break
    if not auction.top:
        return 0, 0, ""
    return auction.price, len(auction.bids), auction.top.bidder


def main():
    rng = Random(SEED)
    OUT.mkdir(exist_ok=True)
    prices = {step: [] for step in STEPS}
    counts = {step: [] for step in STEPS}
    best = {step: 0 for step in STEPS}
    with (OUT / "auctions.csv").open("w", newline="", encoding="utf-8") as file:
        rows = csv.writer(file)
        rows.writerow(["trial", *BUYERS, "step_rub", "revenue_rub", "bids", "winner"])
        for trial in range(1, TRIALS + 1):
            # Во всех четырёх вариантах меняется только шаг, оценки остаются теми же.
            limits = [rng.randint(1_800_000, 3_000_000) for _ in BUYERS]
            for step in STEPS:
                price, bids, winner = run_auction(limits, step)
                prices[step].append(price)
                counts[step].append(bids)
                if winner and limits[BUYERS.index(winner)] == max(limits):
                    best[step] += 1
                rows.writerow([trial, *limits, step, price, bids, winner])

    with (OUT / "summary.csv").open("w", newline="", encoding="utf-8") as file:
        rows = csv.writer(file)
        rows.writerow(["step_rub", "sold", "mean_revenue_rub", "mean_bids", "top_limit_pct",
                       "delta_vs_50000_rub", "ci95_low_rub", "ci95_high_rub",
                       "delta_vs_50000_bids", "ci95_low_bids", "ci95_high_bids"])
        for step in STEPS:
            sold = sum(value > 0 for value in prices[step])
            measures = [mean(prices[step]), mean(counts[step]), 100 * best[step] / sold]
            for series in (prices, counts):
                # Интервал для средней парной разности по независимым группам.
                diff = [a - b for a, b in zip(series[step], series[50_000], strict=True)]
                delta = mean(diff)
                margin = 1.96 * stdev(diff) / sqrt(TRIALS)
                measures.extend((delta, delta - margin, delta + margin))
            row = [step, sold, *(round(x, 4) for x in measures)]
            rows.writerow(row)
            print(*row)


if __name__ == "__main__":
    main()
