# agentscope_flow

The classify + write-record step of SubmitIQ, built with [AgentScope](https://github.com/agentscope-ai/agentscope) 2.x,
next to the LangGraph version in `submitiq/agent/`.

| | LangGraph (`submitiq/agent/graph.py`) | AgentScope (`agentscope_flow/flow.py`) |
|---|---|---|
| orchestration | explicit `StateGraph`: nodes, conditional edges, a re-plan loop | two `Agent`s called in sequence; each runs its own reason-act loop |
| classification | keyword rules + model only where the plan says | one `Agent` with `structured_schema=PackageClassification` |
| tool calling | `model ↔ tools` subgraph over the typed tool schemas | `Toolkit` of `FunctionTool`s with the same pydantic `input_schema`s |
| guard rails | `ToolExecutor` (route, submission, decision) | the same `ToolExecutor`; tools pre-approved via `PermissionDecision(ALLOW)` |
| check | `writer.verify` reads order-service back | the same `writer.verify` |

Same tools, same guard, same check. Only the orchestration differs. The trade-off: the graph makes control flow
explicit and testable node by node (and routes deterministically before any write), while AgentScope's agent loop is
less code for a single tool-using step, with retries, permissions and context compression built in.

```bash
pip install -r agentscope_flow/requirements.txt
pytest tests/test_agentscope_flow.py                          # scripted model + in-memory order-service, offline
ANTHROPIC_API_KEY=... python -m agentscope_flow.flow data/submissions/test/SUB-0087   # live, against order-service
```
