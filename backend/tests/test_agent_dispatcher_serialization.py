import asyncio
from types import SimpleNamespace

from backend.agents.agent_dispatcher import AgentDispatcher


class FakeRegistry:
    def get(self, agent_id):
        return SimpleNamespace(agent_id=agent_id, enabled=True, model="test-model")


class FakeResultManager:
    def record(self, result):
        return result


class FakeRuntime:
    def __init__(self):
        self.active = 0
        self.max_active = 0

    async def execute(self, agent, task, context, model, **kwargs):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.02)
        self.active -= 1
        return SimpleNamespace(as_dict=lambda: {"success": True, "agent_id": agent.agent_id, "content": task})


def test_dispatcher_serializes_specialists_globally():
    async def run():
        runtime = FakeRuntime()
        dispatcher_a = AgentDispatcher(FakeRegistry(), runtime, FakeResultManager())
        dispatcher_b = AgentDispatcher(FakeRegistry(), runtime, FakeResultManager())
        results = await asyncio.gather(
            dispatcher_a.dispatch(agent_id="data_analyst", task="one"),
            dispatcher_b.dispatch(agent_id="research_agent", task="two"),
        )
        assert runtime.max_active == 1
        assert all(item["success"] for item in results)
        assert all(item["execution_concurrency_limit"] == 1 for item in results)
    asyncio.run(run())
