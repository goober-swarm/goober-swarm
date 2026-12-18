"""Static contract tests for the separate Cloudflare credential inputs."""
import unittest
from pathlib import Path


INDEX = Path(__file__).resolve().parents[1] / "static" / "index.html"


class CloudflareAuthUiTests(unittest.TestCase):
    def test_account_id_and_token_are_distinct_inputs_and_joined_for_saving(self):
        html = INDEX.read_text()
        self.assertIn('a.account_env ? `<div class="row"><input type="text" id="accountin"', html)
        self.assertIn('aria-label="Cloudflare account ID"', html)
        self.assertIn("'Cloudflare API token' : 'API key'", html)
        self.assertIn("`${account.value.trim()}:${key}`", html)


if __name__ == "__main__":
    unittest.main()
