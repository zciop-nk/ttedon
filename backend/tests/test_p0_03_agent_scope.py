import json
from types import SimpleNamespace

import pytest

from app.agents.tools import build_tools
from app.api.personal import money_graph
from app.approval.store import InMemoryStore
from app.personal import service
from app.v15 import evidence_links
from tests.test_flow import user


@pytest.fixture
def store():
    data = InMemoryStore()
    for pid in ("pass-a", "pass-b"):
        data.save_pass(user(pid))
    data.cases["case-a"] = SimpleNamespace(
        pass_id="pass-a",
        draft_ids=[],
        supersedes_case_id=None,
    )
    return data


def read(store, name, pid="pass-a"):
    tools = build_tools(store, pid, case_id="case-a")
    return next(tool for tool in tools if tool.name == name).invoke({})


def attach(store, eid="evd-1", **changes):
    row = dict(evidence_id=eid, pass_id="pass-a", status="linked", case_id="case-a")
    row.update(changes)
    store.put_doc(evidence_links.EVIDENCE, eid, {**row, "text": "PRIVATE"})
    store.put_doc(evidence_links.LINK, eid, row)


def test_wrong_case_rejected_before_relink(store):
    attach(store)
    before = store.get_doc(evidence_links.LINK, "evd-1")
    with pytest.raises(evidence_links.EvidenceError) as exc:
        evidence_links.relink_evidence(store, "evd-1", pass_id="pass-b", case_id="case-a")
    assert exc.value.code == "case_pass_mismatch"
    assert store.get_doc(evidence_links.LINK, "evd-1") == before


def test_only_matching_current_case_metadata_reaches_agent(store):
    attach(store)
    attach(store, "evd-2", conflicts=["price"])
    attach(store, "evd-3", status="needs_confirmation")
    attach(store, "evd-4", case_id="case-b")
    attach(store, "evd-5", case_id=None)
    expected = {"label": "사건 연결 증빙", "source_ref": "evd-1"}
    assert read(store, "build_evidence_list") == [expected]
    assert read(store, "build_evidence_list", "pass-b") == []
    store.cases["new"] = SimpleNamespace(supersedes_case_id="case-a")
    assert read(store, "build_evidence_list") == []


def test_draft_cannot_restore_unlinked_or_moved_evidence(store):
    attach(store)
    ref = SimpleNamespace(label="receipt", source_ref="evd-1")
    store.cases["case-a"].draft_ids = ["draft"]
    store.drafts["draft"] = SimpleNamespace(case_id="case-a", evidence=[ref, ref])
    assert read(store, "build_evidence_list") == [{"label": "receipt", "source_ref": "evd-1"}]
    store.put_doc(evidence_links.LINK, "evd-1", {"status": "unlinked"})
    assert read(store, "build_evidence_list") == []
    attach(store, pass_id="pass-b")
    assert read(store, "build_evidence_list") == []


def test_agent_requires_confirmation_after_scope_change(store):
    mem = service.create_memory(store, {"content": "old", "confirmed": True})
    assert read(store, "get_memories")[0]["content"] == "old"
    service.update_memory(store, mem.memory_id, {"content": "new"})
    assert read(store, "get_memories")[0]["content"] == "new"
    service.update_memory(store, mem.memory_id, {"scope": "pass", "pass_id": "pass-a"})
    assert read(store, "get_memories") == []
    service.update_memory(store, mem.memory_id, {"confirmed": True})
    assert read(store, "get_memories", "pass-b") == []
    service.delete_memory(store, mem.memory_id)
    assert read(store, "get_memories") == []


def test_money_graph_and_agent_exclude_the_same_invalid_case_links(store):
    attach(store)
    attach(store, "evd-conflict", conflicts=["amount"])
    attach(store, "evd-missing", case_id="gone")
    attach(store, "evd-other", pass_id="pass-b")

    def graph_ids():
        rows = json.loads(money_graph(store).body)["passes"]
        return [eid for row in rows for eid in row["evidence_ids"]]

    assert graph_ids() == ["evd-1"]
    assert [item["source_ref"] for item in read(store, "build_evidence_list")] == graph_ids()
    store.cases["new"] = SimpleNamespace(supersedes_case_id="case-a")
    assert graph_ids() == []
    assert read(store, "build_evidence_list") == []
