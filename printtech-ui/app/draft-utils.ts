// Email draft detection and parsing utilities

const EMAIL_RE = /[\w.+-]+@[\w.-]+\.\w+/g;

export const extractEmails = (text: string): string[] => {
  if (!text) return [];
  const matches = text.match(EMAIL_RE);
  return matches ? Array.from(new Set(matches.map((item) => item.trim()))) : [];
};

function extractField(content: string, field: string): string {
  const lower = content.toLowerCase();
  const marker = `${field.toLowerCase()}:`;
  const start = lower.indexOf(marker);
  if (start === -1) return "";

  const after = content.slice(start + marker.length);
  const nextLabels = ["CC:", "Subject:", "Body:", "Attachment:"];
  let end = after.length;
  for (const label of nextLabels) {
    const idx = after.toLowerCase().indexOf(label.toLowerCase());
    if (idx !== -1 && idx < end) {
      end = idx;
    }
  }

  return after.slice(0, end).trim();
}

export const isEmailDraft = (content: string): boolean => {
  return (
    (content.includes("To:") || content.includes("to_emails")) &&
    (content.includes("Subject:") || content.toLowerCase().includes("subject")) &&
    (content.includes("Attachment:") || content.toLowerCase().includes("attachment"))
  );
};

export const parseEmailDraft = (content: string) => {
  const to = extractField(content, "To");
  const cc = extractField(content, "CC");
  const subject = extractField(content, "Subject");
  const body = extractField(content, "Body");

  return {
    to,
    cc,
    subject,
    body,
  };
};

export const parseAttachmentLabel = (content: string): string => {
  return extractField(content, "Attachment").replace(/\s*---\s*$/, "").trim();
};

export const composeEmailDraft = (draft: {
  to: string;
  cc: string;
  subject: string;
  body: string;
  attachment: string;
}) => {
  return `---
📧 Email Draft
To: ${draft.to}
CC: ${draft.cc}
Subject: ${draft.subject}
Body:
${draft.body}
Attachment: ${draft.attachment || "None"}
---`;
};

export const isBulkEmailDraft = (content: string): boolean => {
  return content.includes("[Bulk Email Draft]");
};

export const parseBulkEmailDraft = (content: string): {
  recipients: { name: string; email: string; cc: string; filename: string }[];
  subject: string;
  body: string;
  total: number;
} => {
  const lines = content.split("\n");
  const recipients: { name: string; email: string; cc: string; filename: string }[] = [];
  let subject = "";
  let body = "";

  for (const line of lines) {
    // • CustomerName → email@x.com | CC: cc@x.com | PDF: filename.pdf
    if (line.startsWith("•")) {
      const match = line.match(/•\s*(.+?)\s*→\s*([\w.+-]+@[\w.-]+\.\w+)(?:\s*\|\s*CC:\s*(.+?))?(?:\s*\|\s*PDF:\s*(.+))?$/);
      if (match) {
        recipients.push({
          name: match[1].trim(),
          email: match[2].trim(),
          cc: (match[3] || "").trim(),
          filename: (match[4] || "").trim(),
        });
      }
    } else if (line.toLowerCase().startsWith("subject:")) {
      subject = line.slice("subject:".length).trim();
    }
  }

  // Extract body (everything after "Body (same for all):\n" until "---")
  const bodyMatch = content.match(/Body \(same for all\):\n([\s\S]*?)(?:\n---|\nTotal recipients)/);
  if (bodyMatch) body = bodyMatch[1].trim();

  return { recipients, subject, body, total: recipients.length };
};

export const composeBulkEmailDraft = (draft: {
  recipients: { name: string; email: string; cc: string; filename: string }[];
  subject: string;
  body: string;
}) => {
  const lines = ["---", "[Bulk Email Draft]"];
  for (const recipient of draft.recipients) {
    let line = `• ${recipient.name} → ${recipient.email}`;
    if (recipient.cc) {
      line += ` | CC: ${recipient.cc}`;
    }
    line += ` | PDF: ${recipient.filename || "None"}`;
    lines.push(line);
  }
  lines.push(``, `Subject: ${draft.subject}`, `Body (same for all):`, draft.body, `Total recipients: ${draft.recipients.length}`, "---");
  return lines.join("\n");
};