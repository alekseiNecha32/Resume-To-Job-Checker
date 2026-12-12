"""The four tools the agent can use, and the guardrail that checks its suggestions.

The tools only read two pieces of text and keep suggestions in memory. They cannot
touch files, the database, payments, or the internet.
"""
import json
import re

MAX_SUGGESTIONS = 5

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


def check_suggestion(original, new_text, resume):
    """The guardrail. Returns why a suggestion is not allowed, or None if it is fine."""
    new_numbers = find_numbers(new_text) - find_numbers(original)
    if new_numbers:
        return f"These numbers are not in the original line: {sorted(new_numbers)}"

    new_skills = [s for s in SKILLS if mentions(new_text, s) and not mentions(resume, s)]
    if new_skills:
        return f"The resume does not mention these skills: {new_skills}"

    return None


class Toolbox:
    """Holds the data for one run and executes the tools the model asks for."""

    def __init__(self, resume, job):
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
        problem = check_suggestion(original, new_text, self.resume)
        if problem:
            self.rejected += 1
            return {"error": problem}

        self.suggestions[line_number] = {"original": original, "new": new_text, "reason": reason}
        return {"saved": True}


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
