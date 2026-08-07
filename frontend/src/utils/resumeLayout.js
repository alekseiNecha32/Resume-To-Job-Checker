// How each resume section should be laid out to look like a traditional
// resume instead of bulleting every data point on the page.
//
// Keep this in sync with `classify_section_layout` in
// backend/app/services/resume_converter.py — this mirrors that logic so the
// live in-app preview matches what gets exported.
const SECTION_LAYOUT_KEYWORDS = [
    ["paragraph", ["summary", "objective", "profile"]],
    ["inline-list", ["skill", "technical", "technolog", "competenc", "language", "tool"]],
    ["plain-lines", ["education", "certificat", "degree", "license", "award", "honor", "training"]],
];

export function classifySectionLayout(section) {
    const key = `${section?.id || ""} ${section?.title || ""}`.toLowerCase();
    for (const [layout, keywords] of SECTION_LAYOUT_KEYWORDS) {
        if (keywords.some((kw) => key.includes(kw))) {
            return layout;
        }
    }
    return "bullets";
}
