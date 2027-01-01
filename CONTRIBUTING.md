# Contributing

Small, repeatable agent failures are welcome. A useful reproducer includes a synthetic request, the business outcome that should be allowed, the shortest known replay and a compatible revision if one is available. Please omit customer data, raw sessions, checkpoint files, credentials and private source code.

## Development

```sh
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy
uv run --locked pytest -q
uv build --no-sources
```

The core has no runtime dependencies. Development includes the optional LangGraph stack. Tests start disposable interpreters and some terminate them deliberately. The [historical experiment](docs/rollback.md) fetches two specific sets of packages. The [MCP example](examples/mcp/README.md) has a separate worker environment.

## A new fault

1. Define its allowed operation types and parameters in [spec.py](src/agent_chaos_matrix/spec.py).
2. Implement its effect and observations in [service.py](src/agent_chaos_matrix/service.py). Keep simulated service state in the supervisor. Avoid exposing the selected fault to the agent.
3. Include a positive case, an unexercised or incompatible case and a combination with another fault. Test the evidence as well as the verdict.
4. Update the public contract and usage examples. Explain any assumptions that could change the result.

## Recorded workbench

The report is assembled from the checked-in HTML, CSS and JavaScript. To regenerate the public demo after a change, create the worker environment described in the MCP example and run the following.

```sh
uv run --locked python scripts/build_demo.py --mcp-python .venv-mcp/bin/python
```

Use Python 3.11 or 3.12 for this command. The recorder installs the two historical LangGraph versions in temporary environments and checks the expected failures and fixes before replacing the page. Run IDs, timestamps and checkpoint fingerprints change. Only record synthetic examples for the public page. Keep local reports in an ignored output directory.
