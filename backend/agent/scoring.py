"""Connects the agent to the app's existing ML match score.

smart_predict_resume_improvements() compares the resume and the job with MiniLM
embeddings (cosine similarity) and finds missing skills. The agent uses it as a tool
to check whether its suggestions improve the match.
"""
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from agent.tools import split_words

MAX_GAPS = 6


def clean_gaps(phrases, resume, job_title=""):
    """Cleans the ML gap list automatically, using only the resume and the job title.

    From each phrase it removes words the resume already has, words from the job title
    ("junior backend engineer" are not skills), and everyday words. So "docker kubernetes"
    becomes "kubernetes", and "backend engineer" disappears. A gap that is part of a longer
    one ("automated" next to "automated testing") is dropped too.
    The app's own Smart Analysis results are not changed.
    """
    known = set(split_words(resume)) | set(split_words(job_title)) | ENGLISH_STOP_WORDS
    gaps = []
    for phrase in phrases:
        words = [w for w in split_words(phrase) if w not in known]
        gap = " ".join(words)
        if gap and gap not in gaps:
            gaps.append(gap)
    longer = [g for g in gaps if not any(g != other and set(g.split()) <= set(other.split()) for other in gaps)]
    return longer[:MAX_GAPS]


def ml_score(resume, job, job_title=""):
    # Imported here because it loads the ML model, which takes a few seconds.
    from app.services.smart_resume_advisor import smart_predict_resume_improvements

    advice = smart_predict_resume_improvements(resume_text=resume, job_text=job, job_title=job_title)
    candidates = list(advice.critical_gaps) + list(advice.missing_skills)
    return {"score": advice.fit_estimate, "top_gaps": clean_gaps(candidates, resume, job_title)}
