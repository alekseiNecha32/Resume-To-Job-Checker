# Resume Agent

A small AI agent that tailors a resume to a job without making things up. It is built directly
on the OpenAI API, with no agent framework. It runs from the terminal, and in the app behind
`POST /api/agent/tailor`, which is off unless `AGENT_ENABLED` is `true`, and only for paying users.

## Run it

You need `OPENAI_API_KEY` in `backend/.env`. From `backend/`:

```bash
python -m agent                                        # made-up sample resume and job
python -m agent --resume my_resume.txt --job my_job.txt
python -m agent --with-score                           # also gives it the app's ML match score

python -m unittest discover -s tests -v                # free, uses a fake model
python -m agent.evals                                  # uses the real model
```

## How it works

```
            +--------------------------+
            |  Ask the model what next |<-------------+
            +------------+-------------+              |
                         |                            |
              Did it ask for a tool?                  |
                 |               |                    |
                 no             yes                   |
                 |               |                    |
               Done      Run the tool and             |
                         send back the result --------+
```

The model chooses each step. The harness is the code around it that keeps it under control:

| Part | File | What it does |
|---|---|---|
| Loop | `harness.py` | Runs the cycle above and stops after 12 steps |
| Tools | `tools.py` | `read_resume`, `read_job`, `find_evidence`, `save_suggestion`, and `check_match_score` when the ML model is available |
| Guardrail | `tools.py` | Rejects suggestions with new numbers, new skills, or words copied from the job that the resume never uses, and tells the model why so it can fix them |
| Trace | `trace.py` | Logs every model and tool call to `agent_runs/` |
| Evals | `evals.py` | Scores the agent on fixed cases, including a prompt injection |

The tools only read text and keep suggestions in memory. They cannot change files, the
database, or payments. You decide which suggestions to use.

## Inside the app

The agent wraps the app's existing Smart Analysis code instead of replacing it:

| Existing code | Role in the agent |
|---|---|
| `smart_predict_resume_improvements()` (MiniLM cosine similarity + skill gaps) | `check_match_score` tool, via `scoring.py` |
| `_resolve_uid()` login check from `smart.py` | Who may call the endpoint |
| `OPENAI_CLIENT` from `create_app()` | The model client, with a 30 second timeout per call |

The harness scores the resume before the run and gives the model the starting score. The model
saves suggestions and can call `check_match_score` to see if they helped, and the harness scores
again at the end. Scoring is done by code, not left to the model: in an early run the model
skipped the "before" check, so its score meant nothing.

The model gets only the starting score, not the ML gap list. When the gaps were in the first
message, the model copied them instead of reading the job, and stopped reporting Kubernetes,
which the ML phrase finder never extracts. The gaps come back from `check_match_score`, cleaned
automatically by `scoring.py`: words the resume has, words in the job title, and standard English
stop words are removed. Nothing is fitted to one job, and Smart Analysis results are unchanged.

Who can use the endpoint:

| Check | If it fails |
|---|---|
| `AGENT_ENABLED` is `true` (one switch for everyone) | 404 |
| Logged in (the same token check as Smart Analysis) | 401 |
| Paying user: `profiles.subscription_status` is `active` or `cancelling`, or a row in `purchases` with `amount_cents > 0` (promo codes are saved with 0) | 402 |
| The payment status could be read | 503, and the agent does not run |

The payment check only reads rows that the existing payment code in `stripe.py` writes. It
never changes credits, subscriptions or purchases, and no credit is used. The trace is kept in
memory (`MemoryTrace`) so resume text is not written to disk. Logs only hold numbers and tool names.

To turn it on in production: set `AGENT_ENABLED=true` in Cloud Run. Set it to anything else, or
remove it, to turn the agent off for everyone.

## What the evals showed

An early run invented a teamwork claim, which the guardrail does not check for. I added that
case to the evals, ran all three cases three times, changed one prompt rule, and ran them again:

| | Passed |
|---|---|
| Before | 6 of 9 |
| After | 9 of 9 |

Later a run turned "Helped write tests" into "Helped write automated tests" because the job
asked for automated testing. I added "automated" to the evals and tried two fixes, three runs each:

| | Passed | What happened |
|---|---|---|
| Before | 5 of 9 | "automated" added in every run |
| Prompt rule ("if unsure, leave the line alone") | 5 of 9 | Fewer stretches, but the model became too cautious and made no suggestions |
| Guardrail: reject words copied from the job | 6 of 9 | No false claims, but it also rejected "and" and "with" |
| Same, ignoring a hand-written list of common words | 9 of 9 | |

The hand-written word lists were fitted to these test cases, so I replaced them with automatic
rules (scikit-learn's stop words, the job title, the resume itself) and measured again:

| | Without score | With score (`--with-score`) |
|---|---|---|
| Hand-written lists | 9 of 9 | 8 of 9 |
| Automatic rules, gaps in the first message | 8 of 9 | 4 of 9 (copied the gaps, missed Kubernetes) |
| Score only in the first message | | 6 of 9 |
| Guardrail errors say how to fix the line | 7 of 9 | 8 of 9 |

The scores are a little lower than with the fitted lists, but they come from rules that work
for any job. Every remaining failure is the same: the model was rejected once and then made no
suggestions. None of the 18 final runs made a false claim.

This is a small test set, so it shows the changes helped but not that the agent is always right.

## Known limits

- The guardrail cannot tell when wording is exaggerated with words the job does not use.
- Showing the model a score tempts it to add skills to raise it. The guardrail blocks this.
- After a rejection the model sometimes gives up instead of rewording, so it can return no suggestions.
- The ML gap list is noisy ("framework", "django writing"). `clean_gaps` removes some of it, not all.
- The evals use three made-up cases. Real job descriptions would make them more trustworthy.
- It reads plain text files only.
