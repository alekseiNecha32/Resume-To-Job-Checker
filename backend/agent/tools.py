"""The tools the agent can use, and the guardrail that checks its suggestions.

The tools only read two pieces of text and keep suggestions in memory. They cannot
touch files, the database, payments, or the internet. The optional score tool runs the
app's own ML match score on the text, which is also read-only.
"""
import json
import re

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

MAX_SUGGESTIONS = 5
MAX_SCORE_CHECKS = 3  # the ML score takes a few seconds of CPU, so it is rationed

# Skills the guardrail looks for. Skills missing from this list are not checked.
SKILLS = [
    "python", "java", "javascript", "typescript", "c#", "c++", "sql",
    "react", "angular", "vue", "node.js", "flask", "django", "spring",
    "aws", "azure", "gcp", "docker", "kubernetes", "terraform", "ci/cd",
    "postgresql", "mysql", "mongodb", "redis", "graphql", "rest api",
    "pytorch", "tensorflow", "scikit-learn", "pandas", "machine learning",
]


def mentions(text, term):
    """True if text contains term as a whole word ("java" does not match "javascript")."""
    pattern = rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])"
    return re.search(pattern, text.lower()) is not None


def find_numbers(text):
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def split_words(text):
    """Lowercase words, keeping names like node.js, c# and c++ in one piece."""
    return re.findall(r"[a-z0-9+#]+(?:\.[a-z0-9]+)*", text.lower())


def find_words(text):
    """The words of text, leaving out short ones and everyday words like "and" or "with"
    (scikit-learn's standard English stop words)."""
    return {w for w in split_words(text) if len(w) >= 3 and w not in ENGLISH_STOP_WORDS}


def check_suggestion(original, new_text, resume, job=""):
    """The guardrail. Returns why a suggestion is not allowed, or None if it is fine."""
    new_numbers = find_numbers(new_text) - find_numbers(original)
    if new_numbers:
        return f"These numbers are not in the original line: {sorted(new_numbers)}"

    new_skills = [s for s in SKILLS if mentions(new_text, s) and not mentions(resume, s)]
    if new_skills:
        return f"The resume does not mention these skills: {new_skills}"

    # Catches claims copied from the job, like "automated" or "Snowflake", that the
    # skills list above does not know about.
    borrowed = (find_words(new_text) & find_words(job)) - find_words(resume)
    if borrowed:
        return (f"These words come from the job, not the resume: {sorted(borrowed)}. "
                "Try again using only what the original line says, and list these as gaps.")

    return None


class Toolbox:
    """Holds the data for one run and executes the tools the model asks for."""

    def __init__(self, resume, job, score_fn=None):
        self.resume = resume
        self.job = job
        self.lines = [line.strip() for line in resume.splitlines() if line.strip()]
        self.suggestions = {}  # line number -> suggestion
        self.rejected = 0
        self.tools = {
            "read_resume": self.read_resume,
            "read_job": self.read_job,
            "find_evidence": self.find_evidence,
            "save_suggestion": self.save_suggestion,
        }
        self.schemas = list(TOOL_SCHEMAS)

        # score_fn(resume, job) -> {"score": ..., "top_gaps": [...]}. Given only when the
        # app's ML model is available, so the agent still works without it.
        self.score_fn = score_fn
        self.score_checks = 0
        if score_fn:
            self.tools["check_match_score"] = self.check_match_score
            self.schemas.append(SCORE_SCHEMA)

    def new_resume(self):
        """The resume with every saved suggestion applied."""
        lines = list(self.lines)
        for number, suggestion in self.suggestions.items():
            lines[number - 1] = suggestion["new"]
        return "\n".join(lines)

    def run(self, name, arguments):
        """Run one tool. Mistakes go back to the model as errors instead of crashing."""
        tool = self.tools.get(name)
        if tool is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            return tool(**json.loads(arguments))
        except (TypeError, ValueError) as error:
            return {"error": f"Bad arguments: {error}"}

    def read_resume(self):
        return {"lines": [f"{n}: {line}" for n, line in enumerate(self.lines, start=1)]}

    def read_job(self):
        return {"job": self.job}

    def find_evidence(self, skill):
        found = [line for line in self.lines if mentions(line, skill)]
        return {"skill": skill, "found": bool(found), "lines": found}

    def save_suggestion(self, line_number, new_text, reason):
        if not 1 <= line_number <= len(self.lines):
            return {"error": f"line_number must be between 1 and {len(self.lines)}"}
        if line_number not in self.suggestions and len(self.suggestions) >= MAX_SUGGESTIONS:
            return {"error": f"You already saved {MAX_SUGGESTIONS} suggestions. Finish now."}

        original = self.lines[line_number - 1]
        if original.isupper():
            return {"error": f"Line {line_number} is a section heading. Check the line number."}
        if new_text.strip() in self.lines:
            return {"error": "That text is already a line in the resume. Check the line number."}

        problem = check_suggestion(original, new_text, self.resume, self.job)
        if problem:
            self.rejected += 1
            return {"error": problem}

        self.suggestions[line_number] = {"original": original, "new": new_text, "reason": reason}
        return {"saved": True}

    def check_match_score(self):
        if self.score_checks >= MAX_SCORE_CHECKS:
            return {"error": f"You already checked the score {MAX_SCORE_CHECKS} times."}
        self.score_checks += 1
        try:
            result = self.score_fn(self.new_resume(), self.job)
        except Exception as error:  # a broken score should not end the run
            return {"error": f"Score check failed: {error}"}
        return {**result, "suggestions_applied": len(self.suggestions)}


def _schema(name, description, **properties):
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


# What the model sees: each tool's name, what it does, and its arguments.
TOOL_SCHEMAS = [
    _schema("read_resume", "Read the resume as numbered lines."),
    _schema("read_job", "Read the job description."),
    _schema(
        "find_evidence",
        "Find resume lines that mention a skill. Use it before claiming the skill.",
        skill={"type": "string"},
    ),
    _schema(
        "save_suggestion",
        "Save a better version of one resume line. Rejected if it invents numbers or skills.",
        line_number={"type": "integer"},
        new_text={"type": "string"},
        reason={"type": "string"},
    ),
]

# Offered only when a score function is given.
SCORE_SCHEMA = _schema(
    "check_match_score",
    "Score how well the resume, with your saved suggestions applied, matches the job "
    "(0-100), and list the biggest skill gaps.",
)
