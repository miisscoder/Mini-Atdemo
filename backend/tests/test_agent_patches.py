import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.agent import AgentError, Completion, apply_patch_operations, modify, parse_patch_operations, safe_response_preview


BASE_HTML = """<!DOCTYPE html>
<html><head><style>body{color:#111}</style></head><body>
<h1>Welcome</h1><footer>Footer</footer>
</body></html>"""


class ApplyPatchOperationsTests(unittest.TestCase):
    def test_unique_match_replacement(self):
        updated = apply_patch_operations(BASE_HTML, [
            {"op": "replace", "target": "color:#111", "replacement": "color:#064e3b"}
        ])
        self.assertIn("color:#064e3b", updated)
        self.assertNotIn("color:#111", updated)

    def test_target_missing_is_rejected(self):
        with self.assertRaises(AgentError):
            apply_patch_operations(BASE_HTML, [
                {"op": "replace", "target": "missing", "replacement": "new"}
            ])

    def test_non_unique_target_is_rejected(self):
        duplicated = BASE_HTML.replace("<footer>", "<footer><p>Footer</p>")
        with self.assertRaises(AgentError):
            apply_patch_operations(duplicated, [
                {"op": "replace", "target": "Footer", "replacement": "End"}
            ])

    def test_multiple_patches_apply_in_order(self):
        updated = apply_patch_operations(BASE_HTML, [
            {"op": "replace", "target": "<h1>Welcome</h1>", "replacement": "<h1>Hello</h1>"},
            {"op": "insert_after", "target": "<h1>Hello</h1>", "content": "<p>Customer note</p>"},
        ])
        self.assertIn("<h1>Hello</h1><p>Customer note</p>", updated)

    def test_incomplete_final_html_is_rejected(self):
        with self.assertRaises(AgentError):
            apply_patch_operations(BASE_HTML, [
                {"op": "replace", "target": "</html>", "replacement": ""}
            ])

    def test_failed_patch_does_not_mutate_original_html(self):
        original = BASE_HTML
        with self.assertRaises(AgentError):
            apply_patch_operations(original, [
                {"op": "replace", "target": "color:#111", "replacement": "color:#064e3b"},
                {"op": "insert_before", "target": "not present", "content": "<aside/>"},
            ])
        self.assertEqual(original, BASE_HTML)



class PatchResponseParsingTests(unittest.TestCase):
    def test_parses_markdown_json_fence(self):
        content = '```json\n{"operations":[{"op":"replace","target":"old","replacement":"new"}]}\n```'
        operations = parse_patch_operations(Completion(content, "stop"))
        self.assertEqual(operations, [{"op": "replace", "target": "old", "replacement": "new"}])

    def test_extracts_one_patch_object_from_explanatory_wrapper(self):
        content = 'Patch result:\\n{"operations":[{"op":"insert_after","target":"<h1>A</h1>","content":"<p>B</p>"}]}\\nDone.'
        operations = parse_patch_operations(Completion(content, "stop"))
        self.assertEqual(operations[0]["op"], "insert_after")

    def test_rejects_alternate_json_root_structure(self):
        with self.assertRaises(AgentError):
            parse_patch_operations(Completion('{"patches":[]}', "stop"))

    def test_rejects_patch_json_with_an_additional_json_object(self):
        content = '{"operations":[{"op":"replace","target":"a","replacement":"b"}]} {"note":"extra output"}'
        with self.assertRaises(AgentError):
            parse_patch_operations(Completion(content, "stop"))

    def test_malformed_json_logs_position_and_redacted_bounded_preview(self):
        content = '{"operations": [ sk-abcdefghijklmnopqrstuvwxyz' + ('x' * 400)
        with self.assertLogs("app.agent", level="WARNING") as captured:
            with self.assertRaises(AgentError):
                parse_patch_operations(Completion(content, "stop"))
        log_text = "\\n".join(captured.output)
        self.assertIn("JSONDecodeError", log_text)
        self.assertIn("position=", log_text)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", log_text)
        preview = safe_response_preview(content)
        self.assertLessEqual(len(preview), 300)
        self.assertNotIn('sk-abcdefghijklmnopqrstuvwxyz', preview)

    def test_preview_is_limited_to_300_characters(self):
        self.assertEqual(len(safe_response_preview("x" * 500)), 300)

    def test_preview_redacts_json_credential_fields(self):
        preview = safe_response_preview('{"api_key":"sk-secret-value","password":"hidden"}')
        self.assertNotIn("sk-secret-value", preview)
        self.assertNotIn("hidden", preview)

    def test_parse_failure_never_calls_patch_application(self):
        async def run():
            with patch("app.agent.call", new=AsyncMock(return_value=Completion("not JSON", "stop"))), \
                 patch("app.agent.apply_patch_operations") as apply:
                with self.assertRaises(AgentError):
                    await modify("change the color", BASE_HTML)
                apply.assert_not_called()
        asyncio.run(run())

    def test_truncated_json_finish_reason_is_diagnosed(self):
        with self.assertRaises(AgentError):
            parse_patch_operations(Completion('{"operations":', "length"))
if __name__ == "__main__":
    unittest.main()
