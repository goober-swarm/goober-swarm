"""Contract test for the VM startup banner (issue #225)."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VM_SH = ROOT / "vm.sh"


class VmBannerContract(unittest.TestCase):
    def test_mcp_banner_has_streamable_http_url_without_legacy_sse_note(self):
        text = VM_SH.read_text()
        self.assertIn(
            '    MCP Server        : http://127.0.0.1:5762/mcp"',
            text,
            "VM startup banner must print the MCP Streamable HTTP URL",
        )
        self.assertNotIn(
            "(legacy SSE: /sse)",
            text,
            "Legacy SSE parenthetical must be removed from vm.sh banner",
        )


if __name__ == "__main__":
    unittest.main()
