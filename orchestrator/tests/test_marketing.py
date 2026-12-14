"""Draft-only marketing skills checks: marketing templates, social-draft limits, uncited-claim
flagging, template matching and the marketing/ file helpers (index + draft writing).
Standard library only, temp dirs, no network:  python3 -m unittest discover -s orchestrator/tests -v"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "orchestrator"))
import marketing                       # noqa: E402
import protocol                        # noqa: E402

MARKETING_KEYS = ("marketing-copy", "marketing-seo", "marketing-competitors",
                  "marketing-social", "marketing-newsletter")


class MarketingTemplates(unittest.TestCase):
    def test_all_marketing_templates_present(self):
        for key in MARKETING_KEYS:
            self.assertIn(key, protocol.TEMPLATES)

    def test_existing_templates_still_present(self):
        for key in ("fix-tests", "docs", "review", "feature", "design"):
            self.assertIn(key, protocol.TEMPLATES)

    def test_every_marketing_template_is_draft_only(self):
        for key in MARKETING_KEYS:
            text = protocol.TEMPLATES[key]
            low = text.lower()
            with self.subTest(template=key):
                self.assertTrue("never post" in low or "draft" in low, text)
                self.assertIn("marketing/", text)
                self.assertIn("README.md", text)

    def test_seo_template_covers_fetch_shot_and_page_elements(self):
        text = protocol.TEMPLATES["marketing-seo"]
        low = text.lower()
        self.assertIn("@FETCH", text)
        self.assertIn("@SHOT", text)
        for word in ("meta", "heading", "link"):
            self.assertIn(word, low)

    def test_competitors_template_requires_urls(self):
        self.assertIn("URL", protocol.TEMPLATES["marketing-competitors"])

    def test_social_template_lists_every_platform_and_limit(self):
        text = protocol.TEMPLATES["marketing-social"]
        low = text.lower()
        for platform, limit in marketing.PLATFORM_LIMITS.items():
            with self.subTest(platform=platform):
                self.assertIn(platform.lower(), low)
                self.assertIn(str(limit), text)

    def test_newsletter_template_covers_markdown_and_html(self):
        text = protocol.TEMPLATES["marketing-newsletter"]
        self.assertIn("Markdown", text)
        self.assertIn("HTML", text)

    def test_copy_template_mentions_headline(self):
        self.assertIn("headline", protocol.TEMPLATES["marketing-copy"].lower())


class SocialDraftValidation(unittest.TestCase):
    def test_platform_limits_match_the_frozen_interface(self):
        self.assertEqual(marketing.PLATFORM_LIMITS,
                         {"x": 280, "threads": 500, "bluesky": 300, "mastodon": 500,
                          "linkedin": 3000, "instagram": 2200})

    def test_within_limit_is_ok(self):
        self.assertEqual(marketing.validate_social_draft("x", "a" * 280), [])

    def test_over_limit_is_flagged_with_the_limit(self):
        errors = marketing.validate_social_draft("x", "a" * 281)
        self.assertTrue(errors)
        self.assertTrue(any("280" in e for e in errors), errors)

    def test_empty_or_whitespace_is_flagged(self):
        self.assertTrue(marketing.validate_social_draft("x", ""))
        self.assertTrue(marketing.validate_social_draft("x", "   \n\t  "))

    def test_unknown_platform_raises(self):
        with self.assertRaises(ValueError):
            marketing.validate_social_draft("myspace", "hello")

    def test_twitter_alias_works(self):
        self.assertEqual(marketing.validate_social_draft("Twitter", "a" * 280), [])

    def test_platform_limit(self):
        self.assertEqual(marketing.platform_limit("linkedin"), 3000)


class UncitedClaims(unittest.TestCase):
    def test_percentage_claim_without_a_source_is_flagged(self):
        self.assertEqual(len(marketing.uncited_claims("Competitor X is 40% cheaper")), 1)

    def test_claim_with_an_https_url_is_not_flagged(self):
        text = "Competitor X is 40% cheaper https://example.com/pricing"
        self.assertEqual(marketing.uncited_claims(text), [])

    def test_money_claim_without_a_source_is_flagged(self):
        self.assertEqual(len(marketing.uncited_claims("Our $5 million market share lead")), 1)

    def test_claim_with_a_markdown_link_is_not_flagged(self):
        text = "Our $5 million market share lead [see the report](https://example.com/report)"
        self.assertEqual(marketing.uncited_claims(text), [])

    def test_heading_blank_and_table_separator_lines_are_skipped(self):
        text = "# Competitor X is 40% cheaper\n\n| --- | --- |\n"
        self.assertEqual(marketing.uncited_claims(text), [])

    def test_plain_non_claim_sentence_is_not_flagged(self):
        text = "We built a friendly onboarding page for new users."
        self.assertEqual(marketing.uncited_claims(text), [])


class TemplateMatching(unittest.TestCase):
    def test_seo_phrase(self):
        text = "audit my website SEO, check the meta description and headings"
        self.assertEqual(marketing.match_marketing_template(text), "marketing-seo")

    def test_competitor_phrase(self):
        self.assertEqual(marketing.match_marketing_template("competitor research with sources"),
                         "marketing-competitors")

    def test_newsletter_phrase(self):
        self.assertEqual(marketing.match_marketing_template("write a newsletter draft"),
                         "marketing-newsletter")

    def test_copy_phrase(self):
        text = "landing page copy with a strong headline"
        self.assertEqual(marketing.match_marketing_template(text), "marketing-copy")

    def test_social_phrase(self):
        text = "draft a social post for LinkedIn"
        self.assertEqual(marketing.match_marketing_template(text), "marketing-social")

    def test_empty_is_none(self):
        self.assertIsNone(marketing.match_marketing_template(""))

    def test_unrelated_text_is_none(self):
        self.assertIsNone(marketing.match_marketing_template("refactor the database migration"))

    def test_copyright_does_not_match_copy(self):
        # Word-boundary matching: "copyright" must not match the copy template.
        self.assertNotEqual(marketing.match_marketing_template("copyright policy page"),
                            "marketing-copy")


class MarketingFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_marketing_draft_creates_the_file(self):
        path = marketing.write_marketing_draft(self.root, "seo/audit.md", "# Audit\n\nFindings.\n")
        self.assertEqual(path, self.root / "marketing" / "seo" / "audit.md")
        self.assertEqual(path.read_text(), "# Audit\n\nFindings.\n")

    def test_update_marketing_index_creates_readme_with_header_and_link(self):
        marketing.write_marketing_draft(self.root, "seo/audit.md", "# Audit\n")
        path = marketing.update_marketing_index(self.root, title="SEO Audit Draft",
                                                 relpath="seo/audit.md")
        self.assertEqual(path, self.root / "marketing" / "README.md")
        text = path.read_text()
        self.assertTrue(text.startswith("#"), text)
        self.assertIn("SEO Audit Draft", text)
        self.assertIn("](seo/audit.md)", text)

    def test_update_marketing_index_is_idempotent(self):
        marketing.update_marketing_index(self.root, title="SEO Audit Draft", relpath="seo/audit.md")
        path = marketing.update_marketing_index(self.root, title="Updated SEO Audit",
                                                 relpath="seo/audit.md")
        text = path.read_text()
        self.assertEqual(text.count("](seo/audit.md)"), 1)
        self.assertIn("Updated SEO Audit", text)

    def test_write_rejects_parent_escape(self):
        with self.assertRaises(ValueError):
            marketing.write_marketing_draft(self.root, "../evil.md", "x")

    def test_write_rejects_absolute_path(self):
        with self.assertRaises(ValueError):
            marketing.write_marketing_draft(self.root, "/tmp/evil.md", "x")

    def test_write_rejects_the_index_itself(self):
        with self.assertRaises(ValueError):
            marketing.write_marketing_draft(self.root, "README.md", "x")

    def test_update_rejects_the_index_itself(self):
        with self.assertRaises(ValueError):
            marketing.update_marketing_index(self.root, title="Index", relpath="README.md")

    def test_update_rejects_an_empty_title(self):
        with self.assertRaises(ValueError):
            marketing.update_marketing_index(self.root, title="", relpath="seo/audit.md")

    def test_slugify(self):
        self.assertEqual(marketing.slugify("Hello, World! 2026"), "hello-world-2026")
        self.assertEqual(marketing.slugify(""), "draft")


if __name__ == "__main__":
    unittest.main()
