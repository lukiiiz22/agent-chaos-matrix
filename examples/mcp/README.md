# Pydantic AI and an in-memory MCP server

This adapter runs a real Pydantic AI tool dispatch and an MCP client and server connected in memory. Pydantic AI's `TestModel` chooses the tool without a hosted model. An async wrapper at the client boundary substitutes a stale revision, an empty result or a timeout. A normal call goes through the SDK to the server.

The original agent publishes whatever came back. The candidate checks the revision requested by the caller and hands uncertain cases to review. Publication is simulated by the supervisor. This is an application-level fault experiment. It does not test the networking stack or model quality.

From the project root, use an isolated worker environment.

```sh
uv venv --python 3.12 .venv-mcp
uv pip install --python .venv-mcp/bin/python -r examples/mcp/requirements.txt
uv run --locked agent-chaos-matrix run examples/mcp/suite.json examples/mcp/candidate.py \
  --baseline examples/mcp/baseline.py \
  --baseline-python .venv-mcp/bin/python --candidate-python .venv-mcp/bin/python \
  --timeout 60 --html mcp-review.html
```

On Windows use `.venv-mcp\Scripts\python.exe`. Expect a clean control, two confirmed fixes and one shared fallback. [Open the recorded trace](https://lukiiiz22.github.io/agent-chaos-matrix/#mcp).

[Adapter code](review.py) · [Official MCP in-memory tests](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/get-started/testing.md) · [Pydantic AI TestModel](https://ai.pydantic.dev/api/models/test/)
