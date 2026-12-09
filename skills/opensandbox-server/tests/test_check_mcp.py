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


class TestSetupInstructions:
    def test_default_domain_needs_only_the_timeout(self):
        text = check_mcp.setup_instructions("localhost:8080")
        assert "claude mcp add opensandbox -- uvx opensandbox-mcp --request-timeout-seconds 120\n" in text
        snippet = json.loads(text[text.index("{"):])
        assert snippet == {"mcpServers": {"opensandbox": {
            "command": "uvx", "args": ["opensandbox-mcp", "--request-timeout-seconds", "120"]}}}

    def test_custom_domain_is_passed_through(self):
        text = check_mcp.setup_instructions("127.0.0.1:9000")
        assert "uvx opensandbox-mcp --request-timeout-seconds 120 --domain 127.0.0.1:9000" in text
        snippet = json.loads(text[text.index("{"):])
        assert snippet["mcpServers"]["opensandbox"]["args"][-2:] == ["--domain", "127.0.0.1:9000"]


    def test_installed_binary_is_registered_without_uvx(self):
        text = check_mcp.setup_instructions("localhost:8080", via_uvx=False)
        assert "claude mcp add opensandbox -- opensandbox-mcp --request-timeout-seconds 120\n" in text
        snippet = json.loads(text[text.index("{"):])
        assert snippet["mcpServers"]["opensandbox"]["command"] == "opensandbox-mcp"

    def test_mentions_the_api_key_variable(self):
        assert "OPEN_SANDBOX_API_KEY" in check_mcp.setup_instructions("localhost:8080")


class TestMain:
    def test_runnable(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: [sys.executable, "-c", "pass"])
        assert check_mcp.main([]) == check_mcp.EXIT_OK
        assert "claude mcp add" in capsys.readouterr().out

    def test_not_runnable(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: [sys.executable, "-c", "import sys; sys.exit(3)"])
        assert check_mcp.main([]) == check_mcp.EXIT_NOT_AVAILABLE

    def test_no_uv(self, monkeypatch, capsys):
        monkeypatch.setattr(check_mcp, "mcp_command", lambda which=None: None)
        assert check_mcp.main([]) == check_mcp.EXIT_NOT_AVAILABLE
        assert "uv" in capsys.readouterr().out
