import { classifySectionLayout } from "../utils/resumeLayout";

export default function ResumePreview({ resume, setResume, highlightedItemIds }) {
    const isHighlighted = (id) => highlightedItemIds?.includes(id);

    const handleEditItem = (sectionId, itemId, newText) => {
        setResume((prev) => {
            if (!prev) return prev;
            const updatedSections = prev.sections.map((section) => {
                if (section.id !== sectionId) return section;
                const newItems = section.items.map((it) =>
                    it.id === itemId ? { ...it, text: newText } : it
                );
                return { ...section, items: newItems };
            });
            return { ...prev, sections: updatedSections };
        });
    };

    return (
        <div>
            {resume.sections.map((section) => {
                const layout = classifySectionLayout(section);
                return (
                    <div key={section.id} style={{ marginBottom: "1rem" }}>
                        <h3 style={{ textTransform: "uppercase", marginBottom: "0.3rem" }}>
                            {section.title}
                        </h3>

                        {layout === "bullets" && (
                            <div>
                                {section.items.map((item) =>
                                    item.type === "header" ? (
                                        // Job title / company / date range line: no bullet, bold
                                        <div
                                            key={item.id}
                                            data-item-id={item.id}
                                            style={{ marginTop: "0.4rem", marginBottom: "0.1rem" }}
                                        >
                                            <EditableLine
                                                bold
                                                value={item.text}
                                                onChange={(value) => handleEditItem(section.id, item.id, value)}
                                                highlighted={isHighlighted(item.id)}
                                            />
                                        </div>
                                    ) : (
                                        <div
                                            key={item.id}
                                            data-item-id={item.id}
                                            style={{ display: "flex", marginLeft: "1.2rem", marginBottom: "0.2rem" }}
                                        >
                                            <span style={{ marginRight: "0.4rem" }}>•</span>
                                            <div style={{ flex: 1 }}>
                                                <EditableLine
                                                    value={item.text}
                                                    onChange={(value) => handleEditItem(section.id, item.id, value)}
                                                    highlighted={isHighlighted(item.id)}
                                                />
                                            </div>
                                        </div>
                                    )
                                )}
                            </div>
                        )}

                        {layout === "inline-list" && (
                            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center" }}>
                                {section.items.map((item, idx) => (
                                    <span
                                        key={item.id}
                                        data-item-id={item.id}
                                        style={{ display: "inline-flex", alignItems: "center" }}
                                    >
                                        <EditableLine
                                            variant="inline"
                                            value={item.text}
                                            onChange={(value) => handleEditItem(section.id, item.id, value)}
                                            highlighted={isHighlighted(item.id)}
                                        />
                                        {idx < section.items.length - 1 && (
                                            <span style={{ marginRight: "0.3rem" }}>,</span>
                                        )}
                                    </span>
                                ))}
                            </div>
                        )}

                        {(layout === "paragraph" || layout === "plain-lines") && (
                            <div>
                                {section.items.map((item) => (
                                    <div
                                        key={item.id}
                                        data-item-id={item.id}
                                        style={{ marginBottom: "0.2rem" }}
                                    >
                                        <EditableLine
                                            value={item.text}
                                            onChange={(value) => handleEditItem(section.id, item.id, value)}
                                            highlighted={isHighlighted(item.id)}
                                        />
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                );
            })}
        </div>
    );
}

function EditableLine({ value, onChange, highlighted, variant = "block", bold = false }) {
    const isInline = variant === "inline";
    return (
        <textarea
            value={value}
            onChange={(e) => onChange(e.target.value)}
            rows={1}
            style={{
                width: isInline ? `${Math.max(value.length, 2) + 1}ch` : "100%",
                minWidth: isInline ? "3ch" : undefined,
                display: isInline ? "inline-block" : "block",
                border: "none",
                resize: "none",
                overflow: "hidden",
                background: highlighted ? "#fef08a" : "transparent",
                borderLeft: highlighted ? "3px solid #eab308" : "none",
                paddingLeft: highlighted ? "6px" : "0",
                borderRadius: highlighted ? "4px" : "0",
                fontSize: "0.95rem",
                fontWeight: bold ? 700 : 400,
                lineHeight: "1.3rem",
                transition: "background 0.3s ease",
            }}
            onInput={(e) => {
                e.target.style.height = "auto";
                e.target.style.height = e.target.scrollHeight + "px";
            }}
        />
    );
}
