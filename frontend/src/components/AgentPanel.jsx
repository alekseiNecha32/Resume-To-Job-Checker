import { useEffect, useState } from "react";
import { getAgentStatus, runAgent } from "../services/apiClient";
import SuggestionsPanel from "./SuggestionsPanel";

/**
 * The "Improve with AI Agent" card, shown above AI Suggestions after Smart Analysis.
 *
 * Shows nothing unless the backend says the agent is switched on (AGENT_ENABLED), so
 * the page looks exactly as before while it is off. The agent only runs when the
 * button is clicked, and it uses no credits. Accepted suggestions go through the
 * page's normal onAccept, the same as other AI suggestions.
 */
export default function AgentPanel({ resumeText, jobText, jobTitle, onAccept }) {
  const [status, setStatus] = useState(null);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [suggestions, setSuggestions] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    getAgentStatus().then((s) => {
      if (active) setStatus(s);
    });
    return () => {
      active = false;
    };
  }, []);

  if (!status?.enabled) return null;

  const handleRun = async () => {
    if (running) return;
    setRunning(true);
    setError(null);
    setResult(null);
    setSuggestions([]);
    try {
      const data = await runAgent({ resumeText, jobText, jobTitle });
      setResult(data);
      // Same shape as the other AI suggestions, so the same cards and Accept logic work.
      setSuggestions(
        (data.suggestions || []).map((s, i) => ({
          id: `agent-${Date.now()}-${i}`,
          type: "rewrite_bullet",
          originalText: s.original,
          suggestedText: s.new,
          reason: s.reason,
        }))
      );
    } catch (err) {
      setError(err.message || "The AI agent could not finish. Please try again.");
    } finally {
      setRunning(false);
    }
  };

  const handleAccept = (suggestion) => {
    onAccept(suggestion);
    setSuggestions((prev) => prev.filter((s) => s.id !== suggestion.id));
  };

  const handleReject = (id) => {
    setSuggestions((prev) => prev.filter((s) => s.id !== id));
  };

  const canRun = Boolean(resumeText?.trim() && jobText?.trim());

  return (
    <div className="ats-suggestions-card">
      <div className="ats-sugg-header">
        <h2 className="ats-sugg-title">AI Agent</h2>
        <span className="ats-sugg-note">
          Checks your resume line by line, never adds skills you don't have, and measures if its edits raise your fit score.
        </span>
      </div>

      <div className="ats-sugg-body">
        {!status.allowed ? (
          <p>The AI agent is available with a subscription or purchased credits.</p>
        ) : (
          <>
            <button className="ats-btn-secondary" onClick={handleRun} disabled={running || !canRun}>
              {running ? "Agent is working… (up to a minute)" : result ? "Run AI Agent again" : "Improve with AI Agent"}
            </button>

            {error && (
              <p className="ats-error" style={{ marginTop: "0.75rem" }}>
                {error}
              </p>
            )}

            {result && (
              <div style={{ marginTop: "1rem", display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                {result.score_before != null && (
                  <div>
                    <strong>Fit score:</strong> {result.score_before}% → {result.score_after}%
                  </div>
                )}
                {result.summary && (
                  <p style={{ whiteSpace: "pre-wrap", fontSize: "0.9rem", margin: 0 }}>{result.summary}</p>
                )}
                {suggestions.length > 0 ? (
                  <SuggestionsPanel suggestions={suggestions} onAccept={handleAccept} onReject={handleReject} />
                ) : (
                  <p style={{ fontSize: "0.85rem", opacity: 0.8, margin: 0 }}>
                    {(result.suggestions || []).length > 0
                      ? "All agent suggestions handled."
                      : "No changes suggested: the agent only rewords what your resume already says."}
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
