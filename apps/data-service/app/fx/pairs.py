"""
Currency pairs this service monitors, and what each upstream calls them.

A pair is quoted the way CFETS quotes it: units of the second currency per
one unit of the first. AUD/CNY = 4.58 means one Australian dollar costs 4.58
yuan, so a higher number is a stronger Australian dollar.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class PairSpec:
    pair: str            # canonical, e.g. "AUD/CNY"
    base: str            # "AUD"
    quote: str           # "CNY"
    cfets_code: str      # the `currency` parameter CFETS expects
    boc_name: str        # the row label on the Bank of China board
    base_name: str       # for messages: 澳元


PAIRS: Dict[str, PairSpec] = {
    "AUD/CNY": PairSpec(
        pair="AUD/CNY",
        base="AUD",
        quote="CNY",
        cfets_code="AUD/CNY",
        boc_name="澳大利亚元",
        base_name="澳元",
    ),
}


class UnknownPair(ValueError):
    pass


def get_pair(pair: str) -> PairSpec:
    spec = PAIRS.get(pair.upper())
    if spec is None:
        raise UnknownPair(
            f"Unsupported pair '{pair}'. Supported: {', '.join(sorted(PAIRS))}."
        )
    return spec
