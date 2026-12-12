
import { supabase } from "../lib/supabaseClient";

const DEV = import.meta.env.VITE_API_URL_Dev;
const PROD = import.meta.env.VITE_API_URL_Prod;
export const API_BASE =
  import.meta.env.MODE === "development"
    ? (DEV || "http://127.0.0.1:5000/api")
    : (PROD || "https://api.resume-constructor.com/api");

if (typeof window !== "undefined") window.API_BASE = API_BASE;


export async function authHeaders() {
  const { data: { session } } = await supabase.auth.getSession();
  const headers = {};
  if (session?.access_token) {
    headers["Authorization"] = `Bearer ${session.access_token}`;
  }
  return headers;
}

export async function scoreResume(resumeText, jobText, jobTitle = "") {
  const res = await fetch(`${API_BASE}/score`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resumeText, jobText, jobTitle })
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = typeof data === "object" ? JSON.stringify(data) : String(data);
    throw new Error(msg || "Score request failed");
  }


  if (typeof data.score === "number") {
    return data;
  }

  const similarity = typeof data.similarity === "number" ? data.similarity : 0;
  return {
    score: Math.round(similarity * 100),
    matches: data.matches ?? [],
    missing_keywords: data.missing_keywords ?? [],
    denominator: data.denominator ?? undefined,
  };
}

export async function suggestResume({ resume, jobText }) {
  const res = await fetch(`${API_BASE}/smart/suggest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resume, jobText }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.message || "Failed to get suggestions");
  return data.suggestions || [];
}

export async function smartAnalyze({ resumeText, jobText, jobTitle }) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/smart/analyze`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify({ resume_text: resumeText, job_text: jobText, job_title: jobTitle })
  });

  let analysis;
  try { analysis = await res.json(); } catch { analysis = null; }
  if (!res.ok) throw new Error((analysis && (analysis.error || analysis.message)) || `Smart analysis failed (${res.status})`);

  return analysis || null;
}

export async function smartEnrich({ resumeText, jobText, jobTitle, presentSkills, missingSkills, criticalGaps }) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/smart/enrich`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify({
      resume_text: resumeText,
      job_text: jobText,
      job_title: jobTitle,
      present_skills: presentSkills,
      missing_skills: missingSkills,
      critical_gaps: criticalGaps,
    })
  });

  let data;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) throw new Error((data && (data.error || data.message)) || `Enrich failed (${res.status})`);
  return data || null;
}


export async function getMe() {
  const headers = await authHeaders();
  const r = await fetch(`${API_BASE}/me`, { headers });
  if (r.status === 404) return null;
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("application/json") ? await r.json() : {};
  if (!r.ok) throw new Error(data?.error || `me failed (${r.status})`);
  return data;
}


export async function updateProfile({ avatarFile } = {}) {
  const headers = await authHeaders();
  const fd = new FormData();
  if (avatarFile) fd.append("avatar", avatarFile);

  const res = await fetch(`${API_BASE}/profile`, {
    method: "POST",
    headers,
    body: fd
  });

  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
  if (!res.ok) throw new Error(data?.error || `Update failed (${res.status})`);
  return data;
}

export async function createCheckoutSession({ packId, credits } = {}) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/checkout`, {
    method: "POST",
    headers: {
      ...headers,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ packId, credits }),
  });
  const text = await res.text();
  let json = {};
  try { json = text ? JSON.parse(text) : {}; } catch { throw new Error("Invalid JSON from checkout"); }
  if (!res.ok) throw new Error(json?.message || json?.error || `Checkout failed (${res.status})`);
  return json;
}
export async function getProfile() {
  return getMe();
}
export async function scoreResumeFile({ file, job_text, job_title = null, isPro = false }) {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("job_text", job_text);
  if (job_title) fd.append("job_title", job_title);
  fd.append("isPro", String(isPro));
  const res = await fetch(`${API_BASE}/extract`, { method: "POST", body: fd });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function extractTextFromFileAPI(file) {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`${API_BASE}/extract`, { method: "POST", body: fd });
  if (!res.ok) throw new Error(await res.text());
  const data = await res.json();
  return data.text ?? "";
}
export async function downloadOptimizedResumeDocx(resume) {
  const res = await fetch(`${API_BASE}/export/resume-docx`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ resume }),
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Failed to export DOCX: ${res.status} ${text}`);
  }

  return await res.blob();
}

export async function getResumeTemplates() {
  const res = await fetch(`${API_BASE}/export/templates`, {
    method: "GET",
    headers: {
      "Content-Type": "application/json",
    },
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Failed to get templates: ${res.status} ${text}`);
  }

  const data = await res.json();
  return data.templates || [];
}

export async function downloadStyledResume(resume, templateId) {
  const res = await fetch(`${API_BASE}/export/resume-styled`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ resume, template_id: templateId }),
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Failed to export styled resume: ${res.status} ${text}`);
  }

  return await res.blob();
}

export async function apiCall(endpoint, options = {}) {
  const url = `${API_BASE}${endpoint}`;
  console.log(`📡 Calling: ${url}`);
  return fetch(url, options);
}

export async function apiCallWithAuth(endpoint, token, options = {}) {
  return apiCall(endpoint, {
    ...options,
    headers: {
      ...options.headers,
      "Authorization": `Bearer ${token}`
    }
  });
}

export async function getSubscription() {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/subscription`, { headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.error || `Failed to get subscription (${res.status})`);
  return data;
}

export async function cancelSubscription() {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/subscription/cancel`, {
    method: "POST",
    headers,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.message || data?.error || `Failed to cancel subscription (${res.status})`);
  return data;
}

export async function reactivateSubscription() {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/subscription/reactivate`, {
    method: "POST",
    headers,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.message || data?.error || `Failed to reactivate subscription (${res.status})`);
  return data;
}

export async function redeemPromoCode(code) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/redeem-promo`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.message || data?.error || `Failed to redeem code (${res.status})`);
  return data;
}

export async function syncSubscription(sessionId) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/payments/subscription/sync`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.message || data?.error || `Failed to sync subscription (${res.status})`);
  return data;
}

// AI agent. getAgentStatus never throws: on any problem the agent button stays hidden.
export async function getAgentStatus() {
  try {
    const headers = await authHeaders();
    const res = await fetch(`${API_BASE}/agent/status`, { headers });
    if (!res.ok) return { enabled: false, allowed: false };
    const data = await res.json();
    return { enabled: data?.enabled === true, allowed: data?.allowed === true };
  } catch {
    return { enabled: false, allowed: false };
  }
}

export async function runAgent({ resumeText, jobText, jobTitle }) {
  const headers = await authHeaders();
  const res = await fetch(`${API_BASE}/agent/tailor`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ resume_text: resumeText, job_text: jobText, job_title: jobTitle }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (data?.message) throw new Error(data.message);
    if (res.status === 401) throw new Error("Please log in again to use the AI agent.");
    throw new Error("The AI agent is not available right now. Please try again later.");
  }
  return data;
}