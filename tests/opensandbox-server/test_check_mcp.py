from __future__ import annotations

import json
import sys

import check_mcp


class TestMcpCommand:
    def test_prefers_installed_binary(self):
        found = {"opensandbox-mcp": "/bin/opensandbox-mcp", "uvx": "/bin/uvx"}
        assert check_mcp.mcp_command(found.get) == ["/bin/opensandbox-mcp"]

    def test_falls_back_to_uvx(self):
        assert check_mcp.mcp_command({"uvx": "/bin/uvx"}.get) == ["/bin/uvx", "opensandbox-mcp"]

    def test_none_without_uv(self):
        assert check_mcp.mcp_command({}.get) is None


def json_snippet(text: str) -> dict:
    """The JSON block printed between the first `{` line and the matching `}` line."""
    lines = text.splitlines()
    start = lines.index("{")
    end = lines.index("}", start)
    return json.loads("\n".join(lines[start:end + 1]))


class TestServerLaunch:
    def test_default_domain_needs_only_the_timeout(self):
        assert check_mcp.server_launch("localhost:8080") == (
            "uvx", ["opensandbox-mcp", "--request-timeout-seconds", "120"])

    def test_custom_domain_is_passed_through(self):
        _, args = check_mcp.server_launch("127.0.0.1:9000")
        assert args[-2:] == ["--domain", "127.0.0.1:9000"]

    def test_installed_binary_runs_without_uvx(self):
        assert check_mcp.server_launch("localhost:8080", via_uvx=False) == (
            "opensandbox-mcp", ["--request-timeout-seconds", "120"])


class TestSetupInstructions:
    LINE = "uvx opensandbox-mcp --request-timeout-seconds 120"

    def test_plain_command_comes_first(self):
        lines = check_mcp.setup_instructions("localhost:8080").splitlines()
        assert lines[1] == f"  {self.LINE}"

    def test_cli_commands_for_claude_and_codex(self):
        text = check_mcp.setup_instructions("localhost:8080")
        assert f"claude mcp add opensandbox -- {self.LINE}\n" in text
        assert f"codex mcp add opensandbox -- {self.LINE}\n" in text

    def test_json_snippet(self):
        snippet = json_snippet(check_mcp.setup_instructions("localhost:8080"))
        assert snippet == {"mcpServers": {"opensandbox": {
            "command": "uvx", "args": ["opensandbox-mcp", "--request-timeout-seconds", "120"]}}}

    def test_custom_domain_reaches_every_form(self):
        text = check_mcp.setup_instructions("127.0.0.1:9000")
        assert f"codex mcp add opensandbox -- {self.LINE} --domain 127.0.0.1:9000\n" in text
        assert json_snippet(text)["mcpServers"]["opensandbox"]["args"][-2:] == ["--domain", "127.0.0.1:9000"]

    def test_installed_binary_is_registered_without_uvx(self):
        text = check_mcp.setup_instructions("localhost:8080", via_uvx=False)
        assert "claude mcp add opensandbox -- opensandbox-mcp --request-timeout-seconds 120\n" in text
        assert json_snippet(text)["mcpServers"]["opensandbox"]["command"] == "opensandbox-mcp"

    def test_points_to_the_reference_for_other_formats(self):
        assert "references/mcp-setup.md" in check_mcp.setup_instructions("localhost:8080")

    def test_mentions_the_api_key_variable(self):
        assert "OPEN_SANDBOX_API_KEY" in check_mcp.setup_instructions("localhost:8080")


class TestMain:
    def test_runnable(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: [sys.executable, "-c", "pass"])
        assert check_mcp.main([]) == check_mcp.EXIT_OK
        out = capsys.readouterr().out
        assert "stdio MCP server named `opensandbox`" in out
        assert "codex mcp add" in out

    def test_not_runnable(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: [sys.executable, "-c", "import sys; sys.exit(3)"])
        assert check_mcp.main([]) == check_mcp.EXIT_NOT_AVAILABLE

    def test_no_uv(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: None)
        assert check_mcp.main([]) == check_mcp.EXIT_NOT_AVAILABLE
        assert "uv" in capsys.readouterr().out
