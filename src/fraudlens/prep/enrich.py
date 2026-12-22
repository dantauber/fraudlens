"""Add made-up IP addresses and devices to online purchases, including a few fraud rings.

These are for the analyst's questions only. The fraud labels help decide who gets which address,
so the model must never see them.

Good customers share addresses and devices sometimes too (households, public wifi), so a shared
device is a lead for the analyst and not proof.
"""

import ipaddress
import logging

import numpy as np
import pandas as pd

from fraudlens.prep.features import is_online
from fraudlens.prep.split import DEMO_START

log = logging.getLogger(__name__)

# Reserved for testing (RFC 2544), so none of these belong to a real person.
IP_RANGE = ipaddress.ip_network("198.18.0.0/15")

EARLIER_RINGS = 3
DEMO_RINGS = 3
RING_SIZE = 5
RING_DEVICES = 2
RING_IPS = 3
RING_WINDOW = pd.Timedelta(days=60)
DEMO_RING_CUSTOMERS = 2  # members of each demo ring whose fraud is in December


def enrich(df: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, pd.Series]:
    """Add ip_address and device_id. Also returns each row's ring number, 0 for none.

    df must be sorted by time. The same data and seed always give the same result.
    """
    rng = np.random.default_rng(seed)
    customer = df["customer_code"].to_numpy()
    n_customers = int(customer.max()) + 1
    fraud = df["is_fraud"].to_numpy() == 1
    online = is_online(df["category"])
    ring = _pick_rings(df, online & fraud, rng)

    new_ip, new_device = _ip_pool(rng), _device_pool(rng)
    home_ip, mobile_ip = new_ip(n_customers), new_ip(n_customers)
    main_device, second_device = new_device(n_customers), new_device(n_customers)
    has_second = rng.random(n_customers) < 0.4

    # About 3% of customers share a home address, and half of those pairs share a device.
    pairs = rng.permutation(n_customers)[: 2 * round(n_customers * 0.015)].reshape(-1, 2)
    home_ip[pairs[:, 1]] = home_ip[pairs[:, 0]]
    shared = pairs[: len(pairs) // 2]
    second_device[shared[:, 1]] = second_device[shared[:, 0]]
    has_second[shared] = True

    rows = len(df)
    ip = np.where(rng.random(rows) < 0.7, home_ip[customer], mobile_ip[customer])
    use_second = has_second[customer] & (rng.random(rows) < 0.3)
    device = np.where(use_second, second_device[customer], main_device[customer])

    # Some good purchases come from public wifi, or from a device that's only seen once.
    good = online & ~fraud
    wifi = good & (rng.random(rows) < 0.01)
    ip[wifi] = rng.choice(new_ip(20), wifi.sum())
    one_off = good & (rng.random(rows) < 0.005)
    ip[one_off], device[one_off] = new_ip(one_off.sum()), new_device(one_off.sum())

    # Most fraud outside the rings comes from the fraudster's own device. The rest comes from the
    # customer's, so an unfamiliar device doesn't give every case away.
    stolen = online & fraud & (ring == 0) & (rng.random(n_customers) < 0.7)[customer]
    ip[stolen] = new_ip(n_customers)[customer[stolen]]
    device[stolen] = new_device(n_customers)[customer[stolen]]

    for number in range(1, ring.max() + 1):
        ip_choices, device_choices = new_ip(RING_IPS), new_device(RING_DEVICES)
        hits = np.flatnonzero(ring == number)
        ip[hits] = rng.choice(ip_choices, len(hits))
        # Members take turns on the devices, latest first, so December's cases link back to
        # earlier ones.
        members = pd.unique(customer[hits][::-1])
        turn = pd.Series(np.arange(len(members)) % RING_DEVICES, index=members)
        device[hits] = device_choices[turn.loc[customer[hits]].to_numpy()]

    df = df.assign(
        ip_address=_format(ip, online, lambda v: str(IP_RANGE[int(v)])),
        device_id=_format(device, online, lambda v: f"dev_{int(v):012x}"),
    )
    log.info("Added IPs and devices to %d online purchases", online.sum())
    return df, pd.Series(ring, index=df.index)


def _pick_rings(df: pd.DataFrame, candidates: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Choose which online fraud belongs to a ring.

    Each ring is a few customers hit within about two months. The demo rings start in October or
    November and carry on into December.
    """
    ring = np.zeros(len(df), dtype="int16")
    hits = df.loc[candidates, ["customer_code", "transacted_at"]]
    first, last = (hits.groupby("customer_code")["transacted_at"].agg(f) for f in ("min", "max"))
    free = set(first.index)

    def pick(pool: pd.Index, count: int) -> list[int]:
        options = sorted(free.intersection(pool))
        chosen = rng.choice(options, min(count, len(options)), replace=False).tolist()
        free.difference_update(chosen)
        return chosen

    groups = []
    lead_in = first.index[(first >= DEMO_START - RING_WINDOW) & (last < DEMO_START)]
    # Prefer December customers with more than one online case, so there's more to look at.
    in_december = hits[hits["transacted_at"] >= DEMO_START].groupby("customer_code").size()
    busy = in_december.index[in_december >= 2]
    for _ in range(DEMO_RINGS):
        december = pick(busy, DEMO_RING_CUSTOMERS)
        if len(december) < DEMO_RING_CUSTOMERS:
            december += pick(in_december.index, DEMO_RING_CUSTOMERS - len(december))
        groups.append(december + pick(lead_in, RING_SIZE - DEMO_RING_CUSTOMERS))

    earlier = first.index[last < DEMO_START - RING_WINDOW]
    for _ in range(EARLIER_RINGS):
        anchor = pick(earlier, 1)
        if anchor:
            start = first[anchor[0]]
            nearby = first.index[(first >= start) & (last < start + RING_WINDOW)]
            groups.append(anchor + pick(nearby.intersection(earlier), RING_SIZE - 1))

    customer = df["customer_code"].to_numpy()
    for number, members in enumerate(groups, start=1):
        if len(members) < RING_SIZE:
            log.warning("Ring %d has %d customers instead of %d", number, len(members), RING_SIZE)
        ring[candidates & np.isin(customer, members)] = number
    return ring


def _ip_pool(rng: np.random.Generator):
    """Hands out positions in IP_RANGE, never the same one twice."""
    offsets = np.arange(IP_RANGE.num_addresses)
    offsets = rng.permutation(offsets[(offsets % 256 != 0) & (offsets % 256 != 255)])
    return _dispenser(offsets)


def _device_pool(rng: np.random.Generator):
    """Hands out random device numbers, never the same one twice."""
    return _dispenser(rng.permutation(np.unique(rng.integers(0, 2**48, 100_000))))


def _dispenser(values: np.ndarray):
    used = 0

    def take(count: int) -> np.ndarray:
        nonlocal used
        used += count
        if used > len(values):
            raise ValueError("Ran out of made-up addresses or devices.")
        return values[used - count : used].copy()

    return take


def _format(values: np.ndarray, online: np.ndarray, to_text) -> pd.Categorical:
    """Turn numbers into text, blank for in-store purchases."""
    codes, unique = pd.factorize(np.where(online, values, -1))
    # -1 marks a blank, both here and in the values above.
    blank = np.flatnonzero(unique == -1)
    labels = [to_text(v) if v != -1 else "" for v in unique]
    result = pd.Categorical.from_codes(codes, categories=labels)
    return result.remove_categories("") if len(blank) else result
