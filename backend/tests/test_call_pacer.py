import asyncio
import unittest

from app.utils.call_pacer import CallPacer


class CallPacerTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_turn_starts_only_a_full_window_after_an_answer(self):
        pacer = CallPacer(3, 0.05)
        now = asyncio.get_running_loop().time
        calls = []

        async def call(index):
            async with pacer.turn():
                started = now()
                await asyncio.sleep(0.01)
                calls.append((started, now(), index))

        begin = now()
        await asyncio.gather(*(call(index) for index in range(8)))

        self.assertEqual([index for *_, index in calls], list(range(8)))
        self.assertLess(calls[2][0] - begin, 0.04)  # The first three do not wait.
        for earlier, later in zip(calls, calls[3:]):
            self.assertGreaterEqual(later[0] - earlier[1], 0.049)

    async def test_failed_and_abandoned_calls_give_their_turn_back(self):
        pacer = CallPacer(1, 0.01)
        with self.assertRaises(ValueError):
            async with pacer.turn():
                raise ValueError

        async def take():
            async with pacer.turn():
                pass

        waiting = asyncio.create_task(take())
        await asyncio.sleep(0)
        waiting.cancel()
        await asyncio.wait_for(take(), 1)


if __name__ == "__main__":
    unittest.main()
