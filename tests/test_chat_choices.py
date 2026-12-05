"""Native multiple choices on explicitly configured chat backends."""

import json

from conftest import build_gateway, chat

from modelsaar.config import BackendConfig, DeclaredModel
from modelsaar.protocol.sse import SSEEvent, StreamObserver
from modelsaar.server import _envelope_problem


def test_multiple_choices_need_an_enabled_path_and_the_requested_number_of_replies(fake):
    url = f"http://127.0.0.1:{fake.port}"
    backend = BackendConfig(id="oai", type="openai_compatible", base_url=url + "/v1", resource_pool="pool",
                            models=(DeclaredModel(name="plain:3b", context_length=4096),))
    for limit in (1, 2):
        gw = build_gateway(url, backends=(backend.model_copy(update={"max_chat_choices": limit}),), deployments=())
        try:
            before = len(fake.requests)
            r = chat(gw, "oai/plain:3b", n=2)
            if limit == 1:
                assert r.status_code == 422 and "max_chat_choices=1" in r.text
                assert len(fake.requests) == before
            else:
                # This fixture returns only one choice even when its operator advertised a limit of two.
                assert r.status_code == 502 and "expected 2 choices" in r.text
                assert len(fake.requests) == before + 1
        finally:
            gw.gw.stop()


def test_batch_envelope_checks_each_choice_and_accepts_out_of_order_indices():
    first = {"index": 0, "message": {"role": "assistant", "content": "red"}, "finish_reason": "stop"}
    other = {**first, "index": 1}
    assert _envelope_problem({"choices": [other, first]}, 2) is None
    for invalid in (first, {**other, "index": False}, {**other, "message": None}, {**other, "finish_reason": None}):
        assert _envelope_problem({"choices": [first, invalid]}, 2)


def test_interleaved_choices_need_every_finish_and_keep_parallel_tool_ids_together():
    def frame(index, ids, finish=None):
        delta = {"tool_calls": [{"index": i, "id": cid} for i, cid in enumerate(ids)]}
        return SSEEvent(b"", json.dumps({"choices": [{"index": index, "delta": delta, "finish_reason": finish}]}))

    obs = StreamObserver(expected_choices=2)
    obs.observe(frame(1, ["right-a", "right-b"]))
    obs.observe(frame(0, ["left"], "tool_calls"))
    obs.observe(SSEEvent(b"", "[DONE]"))
    assert "1 of 2" in obs.completion_problem()
    complete = StreamObserver(expected_choices=2)
    for event in (frame(1, ["right-a", "right-b"]), frame(0, ["left"], "tool_calls"), frame(1, [], "tool_calls")):
        complete.observe(event)
    assert complete.completion_problem() is None
    assert complete.tool_ids_by_choice == {0: ["left"], 1: ["right-a", "right-b"]}
    complete.observe(frame(2, [], "stop"))
    assert "index" in complete.completion_problem()
