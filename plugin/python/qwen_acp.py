"""Compatibility entrypoint forwarding local Ollama backend to Agent Runtime v3."""

from __future__ import annotations

import sys

from agent_core.acp_server import AcpAgentServer


def main() -> None:
    AcpAgentServer(provider_kind="ollama").serve_forever()


if __name__ == "__main__":
    if "--ollama" not in sys.argv:
        sys.argv.append("--ollama")
    main()
