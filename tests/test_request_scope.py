import asyncio

import pytest

from compliance_planner.resilience import Caps, CostLedger, RequestCapExceeded, request_scope


def make_ledger() -> CostLedger:
    return CostLedger(Caps(total_usd=5.0, per_request_usd=0.05))


async def test_cap_counts_all_calls_in_one_request():
    ledger = make_ledger()
    with request_scope(0.03):
        await ledger.reserve(0.02)
        await ledger.settle(0.02, 0.02, 10, 10)
        with pytest.raises(RequestCapExceeded):
            await ledger.reserve(0.02)  # 0.02 spent + 0.02 more > 0.03
    assert ledger.spent_usd == pytest.approx(0.02)
    assert ledger.reserved_usd == pytest.approx(0.0)


async def test_release_frees_room_in_the_request():
    ledger = make_ledger()
    with request_scope(0.03):
        await ledger.reserve(0.02)
        await ledger.release(0.02)
        await ledger.reserve(0.02)  # allowed again after the release
        await ledger.release(0.02)
    assert ledger.reserved_usd == pytest.approx(0.0)


async def test_outside_a_request_only_single_calls_are_capped():
    ledger = make_ledger()
    await ledger.reserve(0.04)
    await ledger.reserve(0.04)
    with pytest.raises(RequestCapExceeded):
        await ledger.reserve(0.06)


async def test_parallel_requests_have_separate_tallies():
    ledger = make_ledger()

    async def one_request() -> None:
        with request_scope(0.03):
            await ledger.reserve(0.02)
            await asyncio.sleep(0)
            await ledger.settle(0.02, 0.02, 0, 0)

    await asyncio.gather(one_request(), one_request())  # 0.04 in total, but 0.02 per request
    assert ledger.spent_usd == pytest.approx(0.04)