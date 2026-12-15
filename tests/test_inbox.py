import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import webui  # noqa: E402


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_newest_first_then_the_rest_in_order():
    async def go():
        q = webui.PriorityInbox()
        for m in ("B", "C", "D"):
            q.put_nowait(m)
        return _drain(q)
    assert asyncio.run(go()) == ["D", "B", "C"]


def test_get_waits_for_a_message_and_empty_raises():
    async def go():
        q = webui.PriorityInbox()
        t = asyncio.create_task(q.get())
        await asyncio.sleep(0.01)
        assert not t.done()
        q.put_nowait("A")
        assert await asyncio.wait_for(t, 1) == "A"
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            return True
    assert asyncio.run(go())


def test_new_message_while_others_wait_jumps_the_line_once():
    async def go():
        q = webui.PriorityInbox()
        q.put_nowait("B")
        first = await q.get()          # worker takes B and is busy with it
        q.put_nowait("C")
        q.put_nowait("D")
        q.put_nowait("E")
        return [first] + _drain(q)
    assert asyncio.run(go()) == ["B", "E", "C", "D"]
