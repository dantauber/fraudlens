"""Shared fixtures. All the data here is made up, and nothing can reach the network."""

import csv
import datetime as dt
import random
import socket

import pytest

from fraudlens.prep.features import CATEGORIES

HEADER = (
    ",trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
    "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud"
).split(",")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("A test tried to use the network.")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture(scope="session")
def card_numbers():
    """60 fake card numbers in the lengths Sparkov has."""
    lengths = [16, 15, 19, 14, 13, 12, 11]
    return [str(4 * 10 ** (lengths[i % 7] - 1) + 987_654 * (i + 1)) for i in range(60)]


@pytest.fixture(scope="session")
def raw_dir(tmp_path_factory, card_numbers):
    """A small Sparkov lookalike: 60 customers, two years, and two days of fraud each."""
    rng = random.Random(7)
    rows = []

    def add(i, when, category, amount, fraud):
        rows.append(
            {
                "trans_date_trans_time": when.strftime("%Y-%m-%d %H:%M:%S"),
                "cc_num": card_numbers[i],
                "merchant": f"fraud_Shop {category} {rng.randrange(3)}",
                "category": category,
                "amt": f"{amount:.2f}",
                "first": f"First{i}",
                "last": f"Last{i}",
                "gender": "FM"[i % 2],
                "street": f"{i} Secret Street",
                "city": f"City{i % 9}",
                "state": "WA",
                "zip": f"{98000 + i}",
                "lat": 47.0 + i / 100,
                "long": -122.0,
                "city_pop": 1000,
                "job": f"Secret Job {i}",
                "dob": f"{1940 + i}-06-15",
                "trans_num": f"{rng.getrandbits(128):032x}",
                "unix_time": 1,
                "merch_lat": 47.5,
                "merch_long": -121.5,
                "is_fraud": int(fraud),
            }
        )

    start = dt.datetime(2019, 1, 1)
    for i in range(60):
        for _ in range(250):
            when = start + dt.timedelta(seconds=rng.randrange(700 * 86400))
            add(i, when, rng.choice(CATEGORIES), rng.uniform(5, 60), False)
        for _ in range(60):  # extra December activity for the demo queue
            when = dt.datetime(2020, 12, 1) + dt.timedelta(seconds=rng.randrange(30 * 86400))
            big = rng.random() < 0.2
            add(i, when, rng.choice(CATEGORIES), rng.uniform(300, 400) if big else 30, False)
        # Ten customers are hit in December, twenty in October or November, the rest earlier.
        if i < 10:
            hit = dt.datetime(2020, 12, 2 + i)
        elif i < 30:
            hit = dt.datetime(2020, 10, 5) + dt.timedelta(days=2 * (i - 10))
        else:
            hit = dt.datetime(2019, 3, 1) + dt.timedelta(days=15 * (i - 30))
        for hour in range(8):
            category = "shopping_net" if hour % 2 else "grocery_pos"
            add(i, hit + dt.timedelta(hours=hour), category, rng.uniform(300, 900), True)

    rows.sort(key=lambda r: r["trans_date_trans_time"])
    folder = tmp_path_factory.mktemp("raw")
    cut = "2020-06-21 12:14:00"
    for name, part in (
        ("fraudTrain.csv", [r for r in rows if r["trans_date_trans_time"] < cut]),
        ("fraudTest.csv", [r for r in rows if r["trans_date_trans_time"] >= cut]),
    ):
        with open(folder / name, "w", newline="") as f:
            writer = csv.DictWriter(f, HEADER)
            writer.writeheader()
            writer.writerows({"": n, **r} for n, r in enumerate(part))
    return folder
