from __future__ import annotations

import asyncio
import time
import unittest

from backend.tools.tool_manager import ToolManager


class ToolManagerAsyncExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_tool_runs_off_event_loop(self):
        manager = ToolManager()
        manager.register("slow_sync", "slow sync test", {"type": "object"},
                         lambda _args: (time.sleep(0.15) or {"success": True}))
        heartbeat = asyncio.create_task(asyncio.sleep(0.02))
        result = await manager.execute_async_result("slow_sync", {})
        await heartbeat
        self.assertTrue(result["success"])

    async def test_async_tool_is_awaited_normally(self):
        manager = ToolManager()
        async def handler(_args):
            await asyncio.sleep(0.01)
            return {"success": True}
        manager.register("async_tool", "async test", {"type": "object"}, handler)
        result = await manager.execute_async_result("async_tool", {})
        self.assertTrue(result["success"])


if __name__ == "__main__":
    unittest.main()
