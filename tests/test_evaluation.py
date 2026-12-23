import asyncio
from types import SimpleNamespace

from evaluation.cases import suite
from evaluation.catalogues import for_size
from evaluation.run import preflight


def test_case_groups_and_nested_catalogue():
    cases = suite()
    assert sum(case.split=="dev" for case in cases)==25
    assert sum(case.split=="heldout" for case in cases)==75
    assert len({case.id for case in cases})==100
    small=for_size(10)
    larger=for_size(50)
    assert [tool.id for tool in small]==[tool.id for tool in larger[:10]]
    assert sum(tool.synthetic for tool in larger)==32
    assert all(set(case.actions)<={tool.id for tool in small} for case in cases)


def test_preflight_uses_complete_native_definition_arrays():
    class Client:
        def __init__(self):
            self.models=SimpleNamespace(retrieve=self.retrieve)
            self.responses=SimpleNamespace(create=self.create)
            self.calls=[]
        async def retrieve(self,model):
            assert model=="test-snapshot"
        async def create(self,**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(status="completed",usage=SimpleNamespace(input_tokens=100))
    client=Client()
    probes=asyncio.run(preflight(client,"test-snapshot",{10:for_size(10),50:for_size(50)}))
    assert [len(call["tools"]) for call in client.calls]==[12,52]
    assert all(row["status"]=="supported" for row in probes.values())
    blocked=asyncio.run(preflight(None,"test-snapshot",{10:for_size(10)}))
    assert blocked[10]["submitted_definitions"]==0
