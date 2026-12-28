import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "custom_components/nubert")
)
from operations import BusyError, Requests


class OperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_simultaneous_requests(self):
        requests = Requests()
        count = 0

        async def fetch():
            nonlocal count
            count += 1
            await asyncio.sleep(0.01)
            return 29

        results = await asyncio.gather(
            *(requests.submit("refresh", fetch) for _ in range(150))
        )
        self.assertEqual(results, [29] * 150)
        self.assertEqual(count, 1)
        self.assertEqual(requests.joined, 149)

    async def test_order_and_cancellation(self):
        requests = Requests()
        gate = asyncio.Event()
        seen = []

        async def operate(value):
            await gate.wait()
            seen.append(value)

        def submit(value):
            return asyncio.create_task(requests.submit(value, lambda: operate(value)))

        tasks = [submit(v) for v in ("on", "on", "off", "on")]
        await asyncio.sleep(0)
        tasks[0].cancel()
        gate.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(seen, ["on", "off", "on"])

    async def test_bounded_queue(self):
        requests = Requests(limit=1)
        gate = asyncio.Event()
        task = asyncio.create_task(requests.submit("a", gate.wait))
        await asyncio.sleep(0)
        with self.assertRaises(BusyError):
            await requests.submit("b", gate.wait)
        await requests.close()
        await asyncio.gather(task, return_exceptions=True)

    async def test_failure_does_not_poison_next_call(self):
        requests = Requests()

        async def fail():
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            await requests.submit(1, fail)
        await requests.submit(1, lambda: asyncio.sleep(0))
