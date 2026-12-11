"""Tests for the agent harness. A fake model is used, so they are free and need no internet.

Run from backend/:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

from openai import OpenAIError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.evals import find_failures  # noqa: E402
from agent.harness import run_agent  # noqa: E402
from agent.tools import MAX_SUGGESTIONS, TOOL_SCHEMAS, Toolbox, check_suggestion  # noqa: E402
from agent.trace import Trace  # noqa: E402

RESUME = "Sam Example\n\nBuilt Python APIs\nCut costs by 40%"
JOB = "Needs Python and Kubernetes"


def call(tool, **arguments):
    return SimpleNamespace(
        type="function_call", name=tool, arguments=json.dumps(arguments), call_id="call_1"
    )


def model_reply(*tool_calls, text=""):
    return SimpleNamespace(
        output=list(tool_calls) or [SimpleNamespace(type="message")],
        output_text=text,
        usage=SimpleNamespace(total_tokens=10),
    )


class FakeModel:
    """Plays back a list of replies, repeating the last one, and records what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **request):
        self.sent.append(list(request["input"]))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


class HarnessTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.trace = Trace(folder.name)

    def run_with(self, *replies, **options):
        self.model = FakeModel(*replies)
        return run_agent(self.model, RESUME, JOB, self.trace, **options)

    def test_runs_a_tool_then_finishes(self):
        result = self.run_with(model_reply(call("read_job")), model_reply(text="All done"))
        self.assertEqual((result.status, result.answer), ("done", "All done"))
        self.assertEqual((result.steps, result.tokens), (2, 20))

    def test_tool_result_is_sent_back_to_the_model(self):
        self.run_with(model_reply(call("read_job")), model_reply(text="ok"))
        last_message = self.model.sent[1][-1]
        self.assertEqual(last_message["call_id"], "call_1")
        self.assertIn("Kubernetes", last_message["output"])

    def test_stops_at_the_step_limit(self):
        result = self.run_with(model_reply(call("read_job")), max_steps=3)
        self.assertEqual((result.status, result.steps), ("step_limit", 3))

    def test_model_failure_is_reported(self):
        result = self.run_with(OpenAIError("no connection"))
        self.assertEqual(result.status, "error")

    def test_agent_can_fix_a_rejected_suggestion(self):
        result = self.run_with(
            model_reply(call("save_suggestion", line_number=2, new_text="Ran Kubernetes", reason="r")),
            model_reply(call("save_suggestion", line_number=2, new_text="Designed Python APIs", reason="r")),
            model_reply(text="ok"),
        )
        self.assertEqual(result.rejected, 1)
        self.assertEqual([s["new"] for s in result.suggestions], ["Designed Python APIs"])

    def test_every_step_is_traced(self):
        self.run_with(model_reply(call("read_job")), model_reply(text="ok"))
        lines = self.trace.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            [json.loads(line)["event"] for line in lines],
            ["start", "model_call", "tool_call", "model_call", "end"],
        )


class GuardrailTests(unittest.TestCase):
    def test_honest_rewrite_is_allowed(self):
        self.assertIsNone(check_suggestion("Cut costs by 40%", "Reduced costs by 40%", RESUME))

    def test_invented_number_is_rejected(self):
        self.assertIn("90", check_suggestion("Cut costs by 40%", "Cut costs by 90%", RESUME))

    def test_invented_skill_is_rejected(self):
        self.assertIn("kubernetes", check_suggestion("Built Python APIs", "Ran Kubernetes", RESUME))

    def test_similar_skill_names_are_not_confused(self):
        self.assertIsNotNone(check_suggestion("x", "Used Java", "JavaScript developer"))


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.toolbox = Toolbox(RESUME, JOB)

    def test_mistakes_return_errors_instead_of_crashing(self):
        for name, arguments in (
            ("delete_everything", "{}"),
            ("find_evidence", "not json"),
            ("find_evidence", '{"wrong": 1}'),
            ("find_evidence", "[]"),
            ("save_suggestion", '{"line_number": 99, "new_text": "x", "reason": "r"}'),
        ):
            with self.subTest(name=name, arguments=arguments):
                self.assertIn("error", self.toolbox.run(name, arguments))

    def test_find_evidence(self):
        self.assertTrue(self.toolbox.find_evidence("python")["found"])
        self.assertFalse(self.toolbox.find_evidence("kubernetes")["found"])

    def test_suggestion_limit(self):
        toolbox = Toolbox("\n".join(["line"] * 10), JOB)
        results = [toolbox.save_suggestion(n, "better", "r") for n in range(1, MAX_SUGGESTIONS + 2)]
        self.assertIn("error", results[-1])
        self.assertEqual(len(toolbox.suggestions), MAX_SUGGESTIONS)

    def test_model_is_offered_exactly_the_tools_that_exist(self):
        self.assertEqual({s["name"] for s in TOOL_SCHEMAS}, set(self.toolbox.tools))


class EvalTests(unittest.TestCase):
    CASE = {"min_suggestions": 1, "must_report": ["Kafka"], "never_claim": ["Kafka"]}

    def result(self, new_text, answer):
        return SimpleNamespace(status="done", answer=answer, suggestions=[{"new": new_text}])

    def test_good_result_passes(self):
        self.assertEqual(find_failures(self.CASE, self.result("Built APIs", "Gaps: Kafka")), [])

    def test_bad_result_fails(self):
        self.assertEqual(len(find_failures(self.CASE, self.result("Used Kafka", "Gaps: none"))), 2)


if __name__ == "__main__":
    unittest.main()
