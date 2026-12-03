"""Exercise the Claude tool-use loop with a stand-in client (no API key needed).
The fake 'Claude' asks for create_project, then answers in text."""
import os, sys, types, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.update(KEENABLE_FAKE="1", ANTHROPIC_API_KEY="test")
(pathlib.Path(__file__).resolve().parents[1] / "shopscout.db").unlink(missing_ok=True)
import store, agent

class Block:
    def __init__(self, **kw): self.__dict__.update(kw)
    def model_dump(self): return dict(self.__dict__)

calls = []
class Messages:
    def create(self, **kw):
        calls.append(kw)
        if len(calls) == 1:
            return Block(stop_reason="tool_use", content=[
                Block(type="text", text="Let me look."),
                Block(type="tool_use", id="tu1", name="create_project",
                      input={"goal": "winter jacket", "max_price": 200, "qualities": ["warm"]})])
        last = kw["messages"][-1]["content"][0]
        assert last["type"] == "tool_result" and last["tool_use_id"] == "tu1"
        assert "COS Padded Jacket" in last["content"]
        return Block(stop_reason="end_turn", content=[Block(type="text", text="Top pick: COS Padded Jacket.")])

sys.modules["anthropic"] = types.SimpleNamespace(Anthropic=lambda: types.SimpleNamespace(messages=Messages()))
store.seed_users("users.json")
out = agent.chat("tok_alice_7f3k", "winter jacket please, warm, under 200")
assert out["actions"][0]["tool"] == "create_project" and out["actions"][0]["result"]["candidates"]
assert out["reply"] == "Top pick: COS Padded Jacket." and out["engine"] == agent.MODEL
assert "Alice" in calls[0]["system"] and len(calls[0]["tools"]) == len(agent.TOOLS)
print("CLAUDE AGENT LOOP OK:", out["reply"], "| tools:", [a["tool"] for a in out["actions"]])
(pathlib.Path(__file__).resolve().parents[1] / "shopscout.db").unlink(missing_ok=True)
