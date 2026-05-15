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
  return extractField(content, "Attachment");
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
