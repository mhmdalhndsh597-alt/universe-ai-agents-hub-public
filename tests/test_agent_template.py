import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from templates.agent_template import AgentTemplate


class AgentTemplateTests(unittest.TestCase):
    def setUp(self):
        self.agent = AgentTemplate(
            "test-agent",
            "Test Agent",
            "A test agent",
            ["search_web", "execute_python", "analyze_file", "analyze_bytes"],
        )

    def test_tools_are_off_by_default_and_llm_result_is_structured(self):
        with patch(
            "templates.agent_template.generate_text",
            return_value={"provider": "demo", "text": "ready", "demo": True},
        ) as generate:
            result = self.agent.run("hello")

        generate.assert_called_once_with("hello", provider="auto")
        self.assertTrue(result["success"])
        self.assertEqual(result["generation"]["text"], "ready")
        self.assertEqual(result["tool_results"], {})
        self.assertEqual(result["errors"], [])

    def test_unknown_and_not_allowed_selections_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown selected tool"):
            self.agent.run("hello", selected_tools=["arbitrary.module.function"])
        restricted = AgentTemplate("id", "name", "description", ["search_web"])
        with self.assertRaisesRegex(ValueError, "not allowed"):
            restricted.run("hello", selected_tools=["execute_python"])

    def test_selected_tool_runs_once_using_only_explicit_arguments(self):
        with patch(
            "templates.agent_template.generate_text",
            return_value={"provider": "demo", "text": "ready", "demo": True},
        ), patch(
            "templates.agent_template.TOOL_DISPATCH",
            {"search_web": lambda args: [{"query": args["query"]}]},
        ):
            result = self.agent.run(
                "hello",
                selected_tools=["search_web"],
                tool_inputs={"search_web": {"query": "explicit query"}},
            )

        self.assertTrue(result["success"])
        self.assertEqual(
            result["tool_results"]["search_web"],
            {"ok": True, "result": [{"query": "explicit query"}]},
        )

    def test_generated_code_is_never_executed_and_unselected_inputs_fail(self):
        with patch(
            "templates.agent_template.generate_text",
            return_value={"provider": "demo", "text": "print('not executed')", "demo": True},
        ), patch("templates.agent_template.TOOL_DISPATCH") as dispatch:
            result = self.agent.run("generate code")
            dispatch.assert_not_called()
            self.assertEqual(result["tool_results"], {})
            with self.assertRaisesRegex(ValueError, "unselected tool"):
                self.agent.run("generate code", tool_inputs={"execute_python": {"code": "x"}})
            dispatch.assert_not_called()

    def test_analyze_file_requires_and_uses_constructor_configured_root(self):
        with patch(
            "templates.agent_template.generate_text",
            return_value={"provider": "demo", "text": "ready", "demo": True},
        ), patch("templates.agent_template.TOOL_DISPATCH") as dispatch:
            no_root = self.agent.run("inspect", selected_tools=["analyze_file"], tool_inputs={"analyze_file": {"path": "x.txt"}})
            self.assertFalse(no_root["tool_results"]["analyze_file"]["ok"])
            self.assertIn("requires allowed_root", no_root["tool_results"]["analyze_file"]["error"])
            dispatch.assert_not_called()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            agent = AgentTemplate(
                "id", "name", "description", ["analyze_file"], allowed_root=root
            )
            with patch(
                "templates.agent_template.generate_text",
                return_value={"provider": "demo", "text": "ready", "demo": True},
            ), patch(
                "templates.agent_template.TOOL_DISPATCH",
                {"analyze_file": lambda args, allowed_root: {"path": args["path"], "root": allowed_root}},
            ):
                result = agent.run(
                    "inspect",
                    selected_tools=["analyze_file"],
                    tool_inputs={"analyze_file": {"path": "notes.txt"}},
                )
            self.assertEqual(
                result["tool_results"]["analyze_file"]["result"],
                {"path": "notes.txt", "root": str(root.resolve())},
            )
            rejected = agent.run(
                "inspect",
                selected_tools=["analyze_file"],
                tool_inputs={"analyze_file": {"path": "notes.txt", "allowed_root": "/"}},
            )
            self.assertFalse(rejected["tool_results"]["analyze_file"]["ok"])
            self.assertIn("unsupported input field", rejected["tool_results"]["analyze_file"]["error"])

    def test_invalid_or_missing_per_tool_arguments_are_reported(self):
        with patch(
            "templates.agent_template.generate_text",
            return_value={"provider": "demo", "text": "ready", "demo": True},
        ):
            result = self.agent.run("search", selected_tools=["search_web"])
        self.assertFalse(result["success"])
        self.assertIn("missing required input field", result["tool_results"]["search_web"]["error"])
        self.assertEqual(len(result["errors"]), 1)


if __name__ == "__main__":
    unittest.main()
