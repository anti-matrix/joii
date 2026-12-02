import asyncio

from joii.bus import Bus, BusEvent


def ev(name, kind="stream", ts=1, data=None):
    return BusEvent(kind, name, data or {}, ts, "test")


def test_filters_by_name_and_kind():
    bus = Bus()
    motion = bus.subscribe(names={"motion"})
    derived = bus.subscribe(kinds={"derived"})
    everything = bus.subscribe()
    bus.publish(ev("motion"))
    bus.publish(ev("light"))
    bus.publish(ev("picked_up", kind="derived"))
    assert [motion.get_nowait().name for _ in range(motion.pending())] == ["motion"]
    assert [derived.get_nowait().name for _ in range(derived.pending())] == ["picked_up"]
    assert everything.pending() == 3


def test_full_queue_drops_oldest():
    bus = Bus()
    sub = bus.subscribe(maxsize=3)
    for i in range(5):
        bus.publish(ev("motion", ts=i))
    assert sub.dropped == 2
    assert [sub.get_nowait().ts for _ in range(3)] == [2, 3, 4]


def test_unsubscribe_and_async_iteration():
    async def scenario():
        bus = Bus()
        sub = bus.subscribe(names={"touch"})
        bus.publish(ev("touch", kind="event", ts=7))
        got = await anext(aiter(sub))
        sub.close()
        bus.publish(ev("touch", kind="event"))
        return got, sub.pending()

    got, pending = asyncio.run(scenario())
    assert got.ts == 7 and pending == 0


def test_from_protocol_message():
    msg = {"v": 1, "kind": "event", "name": "touch", "ts": 5, "src": "phone-face",
           "data": {"gesture": "tap", "x": 0.5, "y": 0.5}}
    e = BusEvent.from_message(msg)
    assert (e.kind, e.name, e.ts, e.src, e.data["gesture"]) == ("event", "touch", 5, "phone-face", "tap")
    assert e.to_dict()["data"] == msg["data"]
