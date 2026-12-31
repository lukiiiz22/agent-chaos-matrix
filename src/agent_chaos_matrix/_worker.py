"""Private worker. Executed in a new interpreter for every branch."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

# Bootstrap only this pure Python package in the target interpreter. Adding the
# parent of an installed wheel would shadow the target's entire site-packages,
# potentially mixing native extensions from different Python ABIs.
if __name__ == "__main__":
    package = Path(__file__).resolve().parent
    bootstrap = importlib.util.spec_from_file_location(
        "agent_chaos_matrix", package / "__init__.py", submodule_search_locations=[str(package)]
    )
    if bootstrap is None or bootstrap.loader is None:
        raise ImportError("Cannot locate the Agent Chaos Matrix worker package")
    harness = importlib.util.module_from_spec(bootstrap)
    sys.modules["agent_chaos_matrix"] = harness
    bootstrap.loader.exec_module(harness)

    if sys.argv[2] == "recovery":
        from agent_chaos_matrix.recovery._worker import main
    else:
        from agent_chaos_matrix._trial import main
    main()
