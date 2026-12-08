"""Live-update room manager and rate limiter (pure logic)."""
import asyncio
import threading

from app.ratelimit import ConnectionCap, RateLimiter
from app.realtime import ConnectionManager


def test_notify_from_another_thread_reaches_the_spectator():
    async def main():
        mgr = ConnectionManager()
        conn = mgr.connect(5)
        threading.Thread(target=lambda: mgr.notify(5, "ball")).start()
        msg = await asyncio.wait_for(conn.queue.get(), 2)
        assert msg == {"type": "update", "match_id": 5, "kind": "ball", "seq": 1}
    asyncio.run(main())


def test_rooms_are_separate_and_everyone_in_a_room_is_told():
    async def main():
        mgr = ConnectionManager()
        a1, a2, b = mgr.connect(1), mgr.connect(1), mgr.connect(2)
        assert (mgr.count(), mgr.count(1), mgr.count(2)) == (3, 2, 1)
        assert mgr.notify(1) == 2
        assert (await asyncio.wait_for(a1.queue.get(), 1))["match_id"] == 1
        assert (await asyncio.wait_for(a2.queue.get(), 1))["seq"] == 1
        await asyncio.sleep(0.05)
        assert b.queue.empty()
    asyncio.run(main())


def test_disconnect_removes_the_spectator_and_the_empty_room():
    async def main():
        mgr = ConnectionManager()
        conn = mgr.connect(7)
        mgr.disconnect(7, conn)
        mgr.disconnect(7, conn)                        # twice is fine
        assert mgr.count() == 0 and mgr.notify(7) == 0
    asyncio.run(main())


def test_sequence_numbers_keep_counting():
    async def main():
        mgr = ConnectionManager()
        conn = mgr.connect(3)
        mgr.notify(3)
        mgr.notify(3, "undo")
        first, second = await conn.queue.get(), await conn.queue.get()
        assert (first["seq"], second["seq"], second["kind"], mgr.seq(3)) == (1, 2, "undo", 2)
        assert mgr.seq(99) == 0
    asyncio.run(main())


def test_a_closed_event_loop_does_not_break_notify():
    loop = asyncio.new_event_loop()

    async def make():
        mgr = ConnectionManager()
        return mgr, mgr.connect(1)
    mgr, conn = loop.run_until_complete(make())
    loop.close()
    assert mgr.notify(1) == 0                          # the spectator's loop is gone: skipped, no crash


def test_rate_limiter_window():
    rl = RateLimiter()
    assert [rl.allow("ip", 3, 60, now=t)[0] for t in (0, 1, 2)] == [True, True, True]
    ok, retry = rl.allow("ip", 3, 60, now=3)
    assert ok is False and retry == 58
    assert rl.allow("other", 3, 60, now=3)[0] is True          # another visitor is unaffected
    assert rl.allow("ip", 3, 60, now=61)[0] is True            # the first hit left the window
    assert rl.allow("ip", 3, 60, now=61.5)[0] is True
    assert rl.allow("ip", 3, 60, now=61.6)[0] is False
    rl.reset()
    assert rl.allow("ip", 3, 60, now=62)[0] is True


def test_rate_limiter_forgets_idle_visitors():
    rl = RateLimiter()
    for i in range(499):
        rl.allow(f"ip{i}", 5, 60, now=0)
    rl.allow("late", 5, 60, now=1000)                            # the 500th call triggers the clean-up
    assert set(rl._hits) == {"late"}


def test_connection_cap():
    cap = ConnectionCap()
    assert cap.acquire("ip", 2) and cap.acquire("ip", 2) and not cap.acquire("ip", 2)
    assert cap.acquire("other", 2)
    cap.release("ip")
    assert cap.acquire("ip", 2)
    cap.release("ip")
    cap.release("ip")
    cap.release("ip")                                            # releasing too often is harmless
    assert cap.acquire("ip", 1)