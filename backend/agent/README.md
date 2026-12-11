# Resume Agent

A small AI agent that tailors a resume to a job without making things up. It is built directly
on the OpenAI API, with no agent framework. It runs from the terminal and is not used by the
live app.

## Run it

You need `OPENAI_API_KEY` in `backend/.env`. From `backend/`:

```bash
python -m agent                                        # made-up sample resume and job
python -m agent --resume my_resume.txt --job my_job.txt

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
| Tools | `tools.py` | `read_resume`, `read_job`, `find_evidence`, `save_suggestion` |
| Guardrail | `tools.py` | Rejects suggestions with new numbers or skills, and tells the model why so it can fix them |
| Trace | `trace.py` | Logs every model and tool call to `agent_runs/` |
| Evals | `evals.py` | Scores the agent on fixed cases, including a prompt injection |

The tools only read text and keep suggestions in memory. They cannot change files, the
database, or payments. You decide which suggestions to use.

## What the evals showed

An early run invented a teamwork claim, which the guardrail does not check for. I added that
case to the evals, ran all three cases three times, changed one prompt rule, and ran them again:

| | Passed |
|---|---|
| Before | 6 of 9 |
| After | 9 of 9 |

This is a small test set, so it shows the change helped but not that the agent is always right.

## Known limits

- The guardrail only knows the skills listed in `tools.py`, and cannot tell when wording is exaggerated.
- It reads plain text files only.
