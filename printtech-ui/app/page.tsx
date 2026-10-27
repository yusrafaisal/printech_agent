"use client";
import { useState, useRef, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { composeEmailDraft, composeBulkEmailDraft, extractEmails, isEmailDraft, isBulkEmailDraft, parseBulkEmailDraft, parseAttachmentLabel, parseEmailDraft } from "./draft-utils";

const DEFAULT_LOCAL_API = "http://localhost:8000";

function getApiBaseUrl() {
  const envApi = process.env.NEXT_PUBLIC_API_BASE;
  if (envApi) {
    return envApi;
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      return DEFAULT_LOCAL_API;
    }
    return `${window.location.protocol}//${window.location.host}`;
  }
  return DEFAULT_LOCAL_API;
}
const MAX_CONVERSATIONS = 50;
const MAX_MESSAGES = 50;

type Message = {
  role: "user" | "assistant";
  content: string;
  timestamp: Date;
};

type Conversation = {
  id: string;
  title: string;
  messages: Message[];
  user_message_count: number;
  createdAt: Date;
};

type User = {
  employee_id: string;
  first_name: string;
  last_name: string;
  agents: string[];
};

type DataStatus = {
  receivable: string | null;
  payable: string | null;
  stock_p1: string | null;
  stock_p3: string | null;
  sale_order_p1: string | null;
  sale_order_p3: string | null;
  material_availability: string | null;
  material_availability_pt3: string | null;
};


const normalizePdfLinks = (text: string, apiBase: string): string => {
  if (!text || !apiBase) return text;
  const base = apiBase.replace(/\/$/, "");
  return text
    .replace(
      /\]\(sandbox:\/documents\/((?:inv_|receivables_|payables_|generic_|stock_p1_|stock_p3_|sale_order_p1_|sale_order_p3_|material_availability_|material_availability_pt3_)[A-Za-z0-9_-]+\.pdf)\)/g,
      `](${base}/documents/$1)`
    )
    .replace(
      /\]\(\/documents\/((?:inv_|receivables_|payables_|generic_|stock_p1_|stock_p3_|sale_order_p1_|sale_order_p3_|material_availability_|material_availability_pt3_)[A-Za-z0-9_-]+\.pdf)\)/g,
      `](${base}/documents/$1)`
    );
};

const EmailDraftCard: React.FC<{ content: string; apiBase: string }> = ({ content, apiBase }) => {
  const parsed = parseEmailDraft(content);
  const attachment = parseAttachmentLabel(content);
  const normalizedApiBase = apiBase.replace(/\/$/, "");

  return (
    <div>
      <div className="flex items-center gap-2 pb-2 mb-3 border-b border-white/10">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-white/50 shrink-0">
          <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
          <polyline points="22,6 12,13 2,6" />
        </svg>
        <span className="text-[10px] font-semibold uppercase tracking-widest text-white/50">Email Draft</span>
      </div>

      <div className="space-y-1.5 mb-3 text-xs">
        <div className="flex gap-3">
          <span className="text-white/35 w-14 shrink-0 font-medium">To</span>
          <span className="text-white/90 break-all">{parsed.to || <span className="text-white/30 italic">none</span>}</span>
        </div>
        {parsed.cc && (
          <div className="flex gap-3">
            <span className="text-white/35 w-14 shrink-0 font-medium">CC</span>
            <span className="text-white/80 break-all">{parsed.cc}</span>
          </div>
        )}
        <div className="flex gap-3">
          <span className="text-white/35 w-14 shrink-0 font-medium">Subject</span>
          <span className="text-white/90 font-medium">{parsed.subject || <span className="text-white/30 italic">none</span>}</span>
        </div>
      </div>

      <div className="bg-white/3 rounded-lg p-3 mb-3 overflow-x-auto">
        <pre className="text-[11px] text-white/75 font-mono leading-relaxed whitespace-pre">{parsed.body}</pre>
      </div>

      <div className="flex items-center gap-1.5 text-[10px] text-white/35 pt-2 border-t border-white/8">
        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="shrink-0">
          <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
        </svg>
        {attachment && attachment.toLowerCase() !== "none" ? (
          <a
            href={`${normalizedApiBase}/documents/${attachment}`}
            target="_blank"
            rel="noopener noreferrer"
            className="text-blue-400 underline hover:text-blue-300 transition-colors"
          >
            {attachment}
          </a>
        ) : (
          <span>No attachment</span>
        )}
      </div>
    </div>
  );
};

const BulkEmailDraftCard: React.FC<{ content: string; apiBase: string }> = ({ content, apiBase }) => {
  const parsed = parseBulkEmailDraft(content);
  const normalizedApiBase = apiBase.replace(/\/$/, "");
  return (
    <div>
      <div className="flex items-center gap-2 pb-2 mb-3 border-b border-white/10">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-white/50 shrink-0">
          <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
          <polyline points="22,6 12,13 2,6" />
        </svg>
        <span className="text-[10px] font-semibold uppercase tracking-widest text-white/50">
          Bulk Email Draft — {parsed.total} recipient{parsed.total !== 1 ? "s" : ""}
        </span>
      </div>

      <div className="mb-3 space-y-1">
        {parsed.recipients.map((r, idx) => (
          <div key={idx} className="flex items-center gap-2 text-xs">
            <span className="text-white/35 shrink-0">•</span>
            <span className="text-white/90 font-medium truncate">{r.name}</span>
            <span className="text-white/40">→</span>
            <span className="text-white/70 truncate">{r.email}</span>
            {r.cc && (
              <span className="text-white/45 truncate">
                CC: {r.cc}
              </span>
            )}
            <a
              href={`${normalizedApiBase}/documents/${r.filename}`}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-400 text-[10px] ml-auto shrink-0 truncate underline hover:text-blue-300 transition-colors"
            >
              {r.filename}
            </a>
          </div>
        ))}
      </div>

      <div className="flex gap-3 text-xs mb-2">
        <span className="text-white/35 w-14 shrink-0 font-medium">Subject</span>
        <span className="text-white/90 font-medium">{parsed.subject || <span className="text-white/30 italic">none</span>}</span>
      </div>

      <div className="bg-white/3 rounded-lg p-3 overflow-x-auto">
        <pre className="text-[11px] text-white/75 font-mono leading-relaxed whitespace-pre">{parsed.body}</pre>
      </div>
    </div>
  );
};

export default function Home() {
  const API = getApiBaseUrl();
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [isListening, setIsListening] = useState(false);
  const [dataStatus, setDataStatus] = useState<DataStatus>({
    receivable: null,
    payable: null,
    stock_p1: null,
    stock_p3: null,
    sale_order_p1: null,
    sale_order_p3: null,
    material_availability: null,
    material_availability_pt3: null,
  });
  const [showDataTooltip, setShowDataTooltip] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [selectedAgent, setSelectedAgent] = useState<string>(() => {
    if (typeof window === "undefined") return "receivable";
    return localStorage.getItem("selectedAgent") || "receivable";
  });
  const [selectedTool, setSelectedTool] = useState<"pdf" | "email" | "find" | null>(null);

  // ── NEW: editing state ──
  const [editingMsgIdx, setEditingMsgIdx] = useState<number | null>(null);
  const [editingContent, setEditingContent] = useState("");

  // ── NEW: draft action state ──
  const [draftSendingId, setDraftSendingId] = useState<string | null>(null);
  const [finalizedDraftSessions, setFinalizedDraftSessions] = useState<string[]>([]);
  const draftSendLockRef = useRef<string | null>(null);

  const [draftEditor, setDraftEditor] = useState<{
    sessionId: string;
    messageIndex: number;
    to: string;
    cc: string;
    subject: string;
    body: string;
    attachment: string;
  } | null>(null);

  const [bulkDraftEditor, setBulkDraftEditor] = useState<{
    sessionId: string;
    customers: { name: string; email: string; cc: string; filepath: string; filename: string }[];
    subject: string;
    body: string;
    originalContent: string;
  } | null>(null);

  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const editInputRef = useRef<HTMLTextAreaElement>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const activeIdRef = useRef<string | null>(null);
  const tokenRef = useRef<string | null>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);

  // ── NEW: abort controller for stopping streaming ──
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const mq = window.matchMedia("(min-width: 768px)");
    setSidebarOpen(mq.matches);
    const handler = (e: MediaQueryListEvent) => setSidebarOpen(e.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  useEffect(() => {
    const savedToken = localStorage.getItem("token");
    const savedUser = localStorage.getItem("user");
    if (!savedToken || !savedUser) {
      router.push("/login");
      return;
    }
    tokenRef.current = savedToken;
    setUser(JSON.parse(savedUser));
    loadConversations(savedToken);
  }, []);

  useEffect(() => {
    if (user?.agents?.length) {
      const saved = localStorage.getItem("selectedAgent");
      const valid = saved && user.agents.includes(saved);
      setSelectedAgent(valid ? saved : user.agents[0]);
    }
  }, [user]);

  useEffect(() => {
    async function fetchDataStatus() {
      try {
        const res = await fetch(`${API}/last-updated`);
        const data = await res.json();
        setDataStatus({
          receivable: data.receivable || null,
          payable: data.payable || null,
          stock_p1: data.stock_p1 || null,
          stock_p3: data.stock_p3 || null,
          sale_order_p1: data.sale_order_p1 || null,
          sale_order_p3: data.sale_order_p3 || null,
          material_availability: data.material_availability || null,
          material_availability_pt3: data.material_availability_pt3 || null,
        });
      } catch { }
    }
    fetchDataStatus();
    const interval = setInterval(fetchDataStatus, 60000);
    return () => clearInterval(interval);
  }, []);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (tooltipRef.current && !tooltipRef.current.contains(e.target as Node)) {
        setShowDataTooltip(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [conversations, activeId]);

  // ── Focus edit textarea when editing starts ──
  useEffect(() => {
    if (editingMsgIdx !== null) {
      setTimeout(() => editInputRef.current?.focus(), 50);
    }
  }, [editingMsgIdx]);

  // -- Draft action handlers --
  async function sendDraft(sessionId: string, content: string) {
    if (draftSendLockRef.current === sessionId || finalizedDraftSessions.includes(sessionId)) return;
    draftSendLockRef.current = sessionId;
    setDraftSendingId(sessionId);
    const parsed = parseEmailDraft(content);
    const attachmentLabel = parseAttachmentLabel(content);
    try {
      const res = await fetch(`${API}/chat/${sessionId}/draft/send`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          to_emails: extractEmails(parsed.to),
          cc_emails: extractEmails(parsed.cc),
          subject: parsed.subject,
          body: parsed.body,
          attachment_filename: attachmentLabel && attachmentLabel.toLowerCase() !== "none" ? attachmentLabel : "",
          attachment_filepath: "",
        }),
      });
      const data = await res.json();
      if (data.success) {
        setFinalizedDraftSessions((prev) => (prev.includes(sessionId) ? prev : [...prev, sessionId]));
        alert("Email sent successfully!");
        await new Promise((r) => setTimeout(r, 500));
        window.location.reload();
      } else {
        alert(`Failed to send: ${data.message}`);
      }
    } catch (err) {
      alert(`Error sending: ${err}`);
    } finally {
      draftSendLockRef.current = null;
      setDraftSendingId(null);
    }
  }

  async function cancelDraft(sessionId: string) {
    if (finalizedDraftSessions.includes(sessionId)) return;
    setDraftSendingId(sessionId);
    try {
      const res = await fetch(`${API}/chat/${sessionId}/draft/cancel`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (data.success) {
        setFinalizedDraftSessions((prev) => (prev.includes(sessionId) ? prev : [...prev, sessionId]));
        alert("Draft discarded.");
        window.location.reload();
      }
    } catch (err) {
      alert(`Error: ${err}`);
    } finally {
      setDraftSendingId(null);
    }
  }

  async function sendBulkDraft(sessionId: string) {
    if (draftSendLockRef.current === sessionId || finalizedDraftSessions.includes(sessionId)) return;
    draftSendLockRef.current = sessionId;
    setDraftSendingId(sessionId);
    try {
      const res = await fetch(`${API}/chat/${sessionId}/bulk-draft/send`, {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await res.json();
      if (data.status === "sent") {
        setFinalizedDraftSessions((prev) => (prev.includes(sessionId) ? prev : [...prev, sessionId]));
        alert(data.message);
        await new Promise((r) => setTimeout(r, 500));
        window.location.reload();
      } else {
        alert(`Failed: ${data.message}`);
      }
    } catch (err) {
      alert(`Error: ${err}`);
    } finally {
      draftSendLockRef.current = null;
      setDraftSendingId(null);
    }
  }

  async function cancelBulkDraft(sessionId: string) {
    if (finalizedDraftSessions.includes(sessionId)) return;
    setDraftSendingId(sessionId);
    try {
      const res = await fetch(`${API}/chat/${sessionId}/bulk-draft/cancel`, {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await res.json();
      if (data.success) {
        setFinalizedDraftSessions((prev) => (prev.includes(sessionId) ? prev : [...prev, sessionId]));
        alert("Bulk draft cancelled.");
        window.location.reload();
      }
    } catch (err) {
      alert(`Error: ${err}`);
    } finally {
      setDraftSendingId(null);
    }
  }

  function editBulkDraft(sessionId: string, content: string) {
    const parsed = parseBulkEmailDraft(content);
    setBulkDraftEditor({
      sessionId,
      originalContent: content,
      customers: parsed.recipients.map((recipient) => ({
        name: recipient.name,
        email: recipient.email,
        cc: recipient.cc || "",
        filepath: "",
        filename: recipient.filename,
      })),
      subject: parsed.subject,
      body: parsed.body,
    });
  }

  async function saveBulkDraftEditor() {
    if (!bulkDraftEditor) return;

    const response = await fetch(`${API}/chat/${bulkDraftEditor.sessionId}/bulk-draft/update`, {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({
        customers: bulkDraftEditor.customers.map((customer) => ({
          name: customer.name,
          email: customer.email,
          cc: customer.cc,
          filepath: customer.filepath,
          filename: customer.filename,
        })),
        subject: bulkDraftEditor.subject,
        body_template: bulkDraftEditor.body,
      }),
    });

    if (!response.ok) {
      alert("Failed to update bulk draft.");
      return;
    }

    const updatedBulkDraft = composeBulkEmailDraft({
      recipients: bulkDraftEditor.customers.map((customer) => ({
        name: customer.name,
        email: customer.email,
        cc: customer.cc,
        filename: customer.filename,
      })),
      subject: bulkDraftEditor.subject,
      body: bulkDraftEditor.body,
    });

    setConversations((prev) =>
      prev.map((conv) =>
        conv.id === bulkDraftEditor.sessionId
          ? {
            ...conv,
            messages: conv.messages.map((message) =>
              message.content === bulkDraftEditor.originalContent ? { ...message, content: updatedBulkDraft } : message
            ),
          }
          : conv
      )
    );

    setBulkDraftEditor(null);
    alert("Bulk draft updated. You can now send.");
  }

  function editDraft(sessionId: string, messageIndex: number, content: string) {
    const parsed = parseEmailDraft(content);
    setDraftEditor({
      sessionId,
      messageIndex,
      to: parsed.to,
      cc: parsed.cc,
      subject: parsed.subject,
      body: parsed.body,
      attachment: parseAttachmentLabel(content),
    });
  }

  async function saveDraftEditor() {
    if (!draftEditor) return;

    await fetch(`${API}/chat/${draftEditor.sessionId}/draft/update`, {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({
        to_emails: extractEmails(draftEditor.to),
        cc_emails: extractEmails(draftEditor.cc),
        subject: draftEditor.subject,
        body: draftEditor.body,
        filename: draftEditor.attachment,
      }),
    });

    const updatedDraft = composeEmailDraft({
      to: draftEditor.to,
      cc: draftEditor.cc,
      subject: draftEditor.subject,
      body: draftEditor.body,
      attachment: draftEditor.attachment,
    });

    setConversations((prev) =>
      prev.map((conv) =>
        conv.id === draftEditor.sessionId
          ? {
            ...conv,
            messages: conv.messages.map((message, idx) =>
              idx === draftEditor.messageIndex ? { ...message, content: updatedDraft } : message
            ),
          }
          : conv
      )
    );

    setDraftEditor(null);
  }


  async function loadConversations(token?: string) {
    const t = token || tokenRef.current;
    if (!t) return;
    try {
      const res = await fetch(`${API}/conversations`, {
        headers: { Authorization: `Bearer ${t}` },
      });
      const data = await res.json();
      if (data.conversations) {
        setConversations(
          data.conversations.map((c: any) => ({
            id: c.id,
            title: c.title,
            messages: [],
            user_message_count: c.user_message_count || 0,
            createdAt: new Date(c.created_at),
          }))
        );
      }
    } catch { }
  }

  async function loadMessages(convId: string) {
    setLoadingHistory(true);
    try {
      const res = await fetch(`${API}/conversations/${convId}/messages`, {
        headers: { Authorization: `Bearer ${tokenRef.current}` },
      });
      const data = await res.json();
      if (data.messages) {
        setConversations((prev) =>
          prev.map((c) =>
            c.id === convId
              ? {
                ...c,
                messages: data.messages.map((m: any) => ({
                  role: m.role,
                  content: m.content,
                  timestamp: new Date(m.created_at),
                })),
              }
              : c
          )
        );
      }
    } catch { }
    setLoadingHistory(false);
  }

  const activeConv = conversations.find((c) => c.id === activeId);

  function setActive(id: string | null) {
    setActiveId(id);
    activeIdRef.current = id;
    if (window.innerWidth < 768) setSidebarOpen(false);
    if (id) {
      const conv = conversations.find((c) => c.id === id);
      if (conv && conv.messages.length === 0) {
        loadMessages(id);
      }
    }
  }

  function getScopeText() {
    const placeholders: Record<string, string> = {
      receivable: "Ask about customers, invoices, aging, salesmen...",
      payable: "Ask about suppliers, bills, payment vouchers...",
      sales_tax: "Ask about sales tax invoices, find by customer or date...",
      stock_p1: "Ask about stock items, areas, movement, closing balances...",
      stock_p3: "Ask about stock items, item groups, movement, closing balances...",
      sale_order_p1: "Ask about sale orders, customers, items, and status...",
      sale_order_p3: "Ask about PT-3 sale orders, customers, items, and status...",
      material_availability: "Ask about PT-1 material availability e.g. 'Can we make 500kg of CAPPY PULPY ORANGE?'....",
      material_availability_pt3: "Ask about PT-3 material availability and raw material stock...",
    };
    return {
      title: "Printech Assistant",
      subtitle: "How can I help you today?",
      placeholder: placeholders[selectedAgent] || "Ask a question...",
    };
  }

  function getInitials() {
    if (!user) return "?";
    return `${user.first_name[0]}${user.last_name[0]}`.toUpperCase();
  }

  function handleLogout() {
    localStorage.removeItem("token");
    localStorage.removeItem("user");
    router.push("/login");
  }

  function authHeaders() {
    return {
      "Content-Type": "application/json",
      Authorization: `Bearer ${tokenRef.current}`,
    };
  }

  function formatTimestamp(ts: string | null): string {
    if (!ts) return "Not available";
    try {
      const d = new Date(ts);
      return d.toLocaleString("en-PK", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      });
    } catch {
      return ts;
    }
  }

  async function newConversation() {
    if (conversations.length >= MAX_CONVERSATIONS) {
      alert(`You can only have ${MAX_CONVERSATIONS} conversations. Please delete one first.`);
      return;
    }
    try {
      const res = await fetch(`${API}/conversations`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ title: "New Conversation" }),
      });
      const data = await res.json();
      if (data.error) { alert(data.error); return; }
      const newConv: Conversation = {
        id: data.id,
        title: data.title,
        messages: [],
        user_message_count: 0,
        createdAt: new Date(),
      };
      setConversations((prev) => [newConv, ...prev]);
      setActive(data.id);
      setInput("");
    } catch { }
  }

  // ── NEW: Stop streaming ──
  function stopStreaming() {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setLoading(false);
  }

  // ── Core streaming function — now with abort support + faster speed ──
  async function streamMessage(cleanInput: string, convIdOverride?: string) {
    let convId = convIdOverride || activeIdRef.current;

    if (!convId) {
      if (conversations.length >= MAX_CONVERSATIONS) {
        alert(`You can only have ${MAX_CONVERSATIONS} conversations. Please delete one first.`);
        return;
      }
      try {
        const res = await fetch(`${API}/conversations`, {
          method: "POST",
          headers: authHeaders(),
          body: JSON.stringify({ title: cleanInput.slice(0, 50) }),
        });
        const data = await res.json();
        if (data.error) { alert(data.error); return; }
        const newConv: Conversation = {
          id: data.id,
          title: data.title,
          messages: [],
          user_message_count: 0,
          createdAt: new Date(),
        };
        setConversations((prev) => [newConv, ...prev]);
        setActive(data.id);
        convId = data.id;
      } catch { return; }
    }

    const conv = conversations.find((c) => c.id === convId);
    if (conv && conv.user_message_count >= MAX_MESSAGES) {
      alert(`This conversation has reached the ${MAX_MESSAGES} message limit. Please start a new conversation.`);
      return;
    }

    const userMsg: Message = { role: "user", content: cleanInput, timestamp: new Date() };

    setConversations((prev) =>
      prev.map((c) =>
        c.id === convId
          ? {
            ...c,
            title: c.title === "New Conversation" ? cleanInput.slice(0, 50) : c.title,
            messages: [...c.messages, userMsg],
            user_message_count: c.user_message_count + 1,
          }
          : c
      )
    );
    setInput("");
    setLoading(true);
    setSelectedTool(null);

    setConversations((prev) =>
      prev.map((c) =>
        c.id === convId
          ? { ...c, messages: [...c.messages, { role: "assistant" as const, content: "", timestamp: new Date() }] }
          : c
      )
    );

    // ── NEW: Create abort controller for this request ──
    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      const res = await fetch(`${API}/chat/stream`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          session_id: convId,
          message: cleanInput,
          agent_type: selectedAgent,
          selected_tool: selectedTool,
        }),
        signal: controller.signal,
      });

      if (res.status === 401) { handleLogout(); return; }

      const reader = res.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
          if (line.startsWith("data: ")) {
            try {
              const data = JSON.parse(line.slice(6));
              if (data.chunk) {
                setConversations((prev) =>
                  prev.map((c) =>
                    c.id === convId
                      ? {
                        ...c,
                        messages: c.messages.map((m, idx) =>
                          idx === c.messages.length - 1
                            ? { ...m, content: m.content + data.chunk }
                            : m
                        ),
                      }
                      : c
                  )
                );
              }
              if (data.replace) {
                setConversations((prev) =>
                  prev.map((c) =>
                    c.id === convId
                      ? {
                        ...c,
                        messages: c.messages.map((m, idx) =>
                          idx === c.messages.length - 1
                            ? { ...m, content: data.replace }
                            : m
                        ),
                      }
                      : c
                  )
                );
              }
            } catch { }
          }
        }
      }
    } catch (err: any) {
      // Abort = user stopped — don't show error
      if (err?.name === "AbortError") {
        // Response was stopped by user — content already partially shown, that's fine
      } else {
        setConversations((prev) =>
          prev.map((c) =>
            c.id === convId
              ? {
                ...c,
                messages: c.messages.map((m, idx) =>
                  idx === c.messages.length - 1
                    ? { ...m, content: "⚠️ Could not connect to the agent. Make sure the server is running." }
                    : m
                ),
              }
              : c
          )
        );
      }
    } finally {
      abortControllerRef.current = null;
      setLoading(false);
      inputRef.current?.focus();
    }
  }

  async function sendMessage() {
    if (isListening) {
      setIsListening(false);
      mediaRecorderRef.current?.stop();
    }
    if (!input.trim() || loading) return;
    const cleanInput = input.replace(/\[.*?\]/g, "").trim();
    if (!cleanInput) return;
    await streamMessage(cleanInput);
  }

  // ── NEW: Retry last assistant response ──
  async function retryLastResponse() {
    if (!activeConv || loading) return;
    const msgs = activeConv.messages;
    // Find last user message
    let lastUserIdx = -1;
    for (let i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i].role === "user") { lastUserIdx = i; break; }
    }
    if (lastUserIdx === -1) return;

    const lastUserMsg = msgs[lastUserIdx].content;

    // Remove everything from lastUserIdx onwards from UI
    setConversations((prev) =>
      prev.map((c) =>
        c.id === activeId
          ? {
            ...c,
            messages: c.messages.slice(0, lastUserIdx),
            user_message_count: Math.max(0, c.user_message_count - 1),
          }
          : c
      )
    );

    // Small delay to let state settle
    await new Promise((r) => setTimeout(r, 50));
    await streamMessage(lastUserMsg, activeId!);
  }

  // ── NEW: Start editing a user message ──
  function startEdit(idx: number, content: string) {
    setEditingMsgIdx(idx);
    setEditingContent(content);
  }

  // ── NEW: Save edited message and re-run from that point ──
  async function saveEdit(idx: number) {
    if (!activeConv || !editingContent.trim()) return;
    const newContent = editingContent.trim();
    setEditingMsgIdx(null);

    // Truncate messages up to (not including) this user message, then re-run
    setConversations((prev) =>
      prev.map((c) =>
        c.id === activeId
          ? {
            ...c,
            messages: c.messages.slice(0, idx),
            user_message_count: Math.max(0, idx / 2), // approximate
          }
          : c
      )
    );

    await new Promise((r) => setTimeout(r, 50));
    await streamMessage(newContent, activeId!);
  }

  function cancelEdit() {
    setEditingMsgIdx(null);
    setEditingContent("");
  }

  async function clearConversation(id: string) {
    await fetch(`${API}/chat/${id}`, { method: "DELETE", headers: authHeaders() });
    setConversations((prev) =>
      prev.map((c) =>
        c.id === id ? { ...c, messages: [], user_message_count: 0, title: "New Conversation" } : c
      )
    );
  }

  async function deleteConversation(id: string, e: React.MouseEvent) {
    e.stopPropagation();
    await fetch(`${API}/conversations/${id}`, { method: "DELETE", headers: authHeaders() });
    setConversations((prev) => prev.filter((c) => c.id !== id));
    if (activeIdRef.current === id) setActive(null);
  }

  async function toggleVoice() {
    if (isListening) {
      setIsListening(false);
      mediaRecorderRef.current?.stop();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported("audio/mp4")
        ? "audio/mp4"
        : MediaRecorder.isTypeSupported("audio/ogg;codecs=opus")
          ? "audio/ogg;codecs=opus"
          : "audio/webm";
      const mediaRecorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = mediaRecorder;
      audioChunksRef.current = [];
      mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };
      mediaRecorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const extension = mimeType.includes("mp4") ? "mp4" : mimeType.includes("ogg") ? "ogg" : "webm";
        const audioBlob = new Blob(audioChunksRef.current, { type: mimeType });
        const formData = new FormData();
        formData.append("audio", audioBlob, `recording.${extension}`);
        try {
          setInput("[Transcribing...]");
          const res = await fetch(`${API}/transcribe`, {
            method: "POST",
            headers: { Authorization: `Bearer ${tokenRef.current}` },
            body: formData,
          });
          const data = await res.json();
          if (data.transcript?.trim()) {
            setInput(data.transcript);
          } else {
            setInput("");
          }
        } catch { setInput(""); }
        inputRef.current?.focus();
      };
      mediaRecorder.start();
      setIsListening(true);
    } catch {
      alert("Microphone access was denied.");
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  }

  function handleEditKeyDown(e: React.KeyboardEvent, idx: number) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      saveEdit(idx);
    }
    if (e.key === "Escape") {
      cancelEdit();
    }
  }

  if (!user) return null;

  const atConvLimit = conversations.length >= MAX_CONVERSATIONS;
  const hasAnyData = dataStatus.receivable || dataStatus.payable || dataStatus.stock_p1 || dataStatus.stock_p3 || dataStatus.sale_order_p1 || dataStatus.sale_order_p3 || dataStatus.material_availability || dataStatus.material_availability_pt3;
  const hasReceivableAgent = user?.agents?.includes("receivable");
  const hasPayableAgent = user?.agents?.includes("payable");
  const isLastAssistant = (msgs: Message[]) => msgs.length > 0 && msgs[msgs.length - 1].role === "assistant";
  const isDraftFinalized = (sessionId: string) => finalizedDraftSessions.includes(sessionId);

  return (
    <div className="flex h-screen bg-black text-white font-sans overflow-hidden">

      {sidebarOpen && (
        <div className="fixed inset-0 bg-black/60 z-20 md:hidden" onClick={() => setSidebarOpen(false)} />
      )}

      {/* ── Sidebar ── */}
      <div
        className={`
          fixed md:relative inset-y-0 left-0 z-30
          transition-transform duration-300 ease-in-out
          ${sidebarOpen ? "translate-x-0" : "-translate-x-full md:translate-x-0"}
          ${sidebarOpen ? "md:w-64" : "md:w-0"}
          w-72 md:overflow-hidden shrink-0 bg-[#0a0a0a] border-r border-white/10 flex flex-col
        `}
      >
        <div className="w-72 md:w-64 flex flex-col h-full">
          <div className="p-5 border-b border-white/10 flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-8 h-8 rounded-lg bg-white flex items-center justify-center shrink-0">
                <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
                  <rect x="2" y="2" width="6" height="6" fill="black" />
                  <rect x="10" y="2" width="6" height="6" fill="black" />
                  <rect x="2" y="10" width="6" height="6" fill="black" />
                  <rect x="10" y="10" width="3" height="3" fill="black" />
                  <rect x="13" y="13" width="3" height="3" fill="black" />
                </svg>
              </div>
              <div>
                <div className="font-semibold text-sm tracking-wide">Printech</div>
                <div className="text-xs text-white/50 tracking-widest uppercase">Assistant</div>
              </div>
            </div>
            <button
              onClick={() => setSidebarOpen(false)}
              className="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-white/8 transition-colors shrink-0"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M18 6L6 18M6 6l12 12" />
              </svg>
            </button>
          </div>

          <div className="p-3">
            <button
              onClick={newConversation}
              disabled={atConvLimit}
              title={atConvLimit ? `Maximum ${MAX_CONVERSATIONS} conversations reached. Delete one first.` : "New conversation"}
              className={`w-full flex items-center gap-2 px-3 py-2 rounded-lg text-sm border transition-all ${atConvLimit
                ? "text-white/20 border-white/5 cursor-not-allowed"
                : "text-white/60 hover:bg-white/8 hover:text-white border-white/10 hover:border-white/25"
                }`}
            >
              <span className="text-base leading-none font-light">+</span>
              <span>New Conversation</span>
              <span className="ml-auto text-xs text-white/25">{conversations.length}/{MAX_CONVERSATIONS}</span>
            </button>
            {atConvLimit && (
              <p className="text-xs text-amber-400/70 mt-1.5 px-1">Limit reached — delete a conversation first</p>
            )}
          </div>

          <div className="flex-1 overflow-y-auto px-3 pb-3 space-y-1">
            {conversations.length === 0 && (
              <p className="text-xs text-white/35 text-center mt-8 px-4">Your conversations will appear here</p>
            )}
            {conversations.map((conv, index) => {
              const atMsgLimit = conv.user_message_count >= MAX_MESSAGES;
              const conversationKey = conv.id != null ? `${conv.id}-${index}` : `conversation-${index}`;
              return (
                <div key={conversationKey} className="relative group">
                  <button
                    onClick={() => setActive(conv.id)}
                    className={`w-full text-left px-3 py-2 pr-8 rounded-lg text-sm transition-all ${activeId === conv.id ? "bg-white/10 text-white" : "text-white/40 hover:bg-white/5 hover:text-white/70"}`}
                  >
                    <div className="truncate">{conv.title || "New Conversation"}</div>
                    <div className="flex items-center gap-2 mt-0.5">
                      <span className="text-xs text-white/20">{conv.user_message_count}/{MAX_MESSAGES} messages</span>
                      {atMsgLimit && <span className="text-xs text-amber-400/60">Full</span>}
                    </div>
                  </button>
                  <button
                    onClick={(e) => deleteConversation(conv.id, e)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 opacity-80 group-hover:opacity-100 transition-opacity text-white/30 hover:text-white/80 p-1 rounded"
                    title="Delete conversation"
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M18 6L6 18M6 6l12 12" />
                    </svg>
                  </button>
                </div>
              );
            })}
          </div>

          <div className="p-4 border-t border-white/10">
            <div className="flex items-center gap-3">
              <div className="w-8 h-8 rounded-lg bg-white/10 border border-white/15 flex items-center justify-center text-xs font-semibold shrink-0">
                {getInitials()}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium truncate">{user.first_name} {user.last_name}</div>
                <div className="text-xs text-white/40 truncate">{user.employee_id}</div>
              </div>
              <button onClick={handleLogout} title="Sign out" className="text-white hover:text-white/60 transition-colors shrink-0">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                  <polyline points="16 17 21 12 16 7" />
                  <line x1="21" y1="12" x2="9" y2="12" />
                </svg>
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* ── Main Chat Area ── */}
      <div className="flex-1 flex flex-col min-w-0">

        {/* Top bar */}
        <div className="h-14 border-b border-white/10 relative flex items-center px-3 sm:px-4 gap-2">
          <div className="flex items-center gap-2 sm:gap-3 min-w-0 flex-1">
            <button
              onClick={() => setSidebarOpen((v) => !v)}
              className="w-8 h-8 flex flex-col justify-center items-center gap-1.5 rounded-lg hover:bg-white/8 transition-colors shrink-0"
            >
              <span className="block h-px bg-white/60 w-5" />
              <span className="block w-5 h-px bg-white/60" />
              <span className="block h-px bg-white/60 w-5" />
            </button>

            {/* Agent selector dropdown */}
            <div className="relative">
              <select
                value={selectedAgent}
                onChange={(e) => {
                  const newAgent = e.target.value;
                  if (newAgent !== selectedAgent) {
                    setSelectedAgent(newAgent);
                    localStorage.setItem("selectedAgent", newAgent);
                    const currentConv = conversations.find((c) => c.id === activeId);
                    const hasMessages = !!currentConv && currentConv.messages.length > 0;
                    if (hasMessages) {
                      newConversation();
                    }
                  }
                }}
                className="appearance-none bg-white/8 border border-white/15 rounded-lg px-3 py-1.5 text-xs text-white/80 outline-none cursor-pointer hover:bg-white/12 transition-colors pr-7"
              >
                {(user?.agents || []).map((agent) => (
                  <option key={agent} value={agent} className="bg-[#1a1a1a] text-white">
                    {agent === "receivable"
                      ? "Receivables"
                      : agent === "payable"
                        ? "Payables"
                        : agent === "sales_tax"
                          ? "Sales Tax"
                          : agent === "stock_p1"
                            ? "Stock Report - P1"
                            : agent === "stock_p3"
                              ? "Stock Report - P3"
                              : agent === "sale_order_p1"
                                ? "Sale Orders - P1"
                                : agent === "sale_order_p3"
                                  ? "Sale Orders - P3"
                                  : agent === "material_availability"
                                    ? "Material Availability P1"
                                    : agent === "material_availability_pt3"
                                      ? "Material Availability - P3"
                                    : agent

                    }
                  </option>
                ))}
              </select>
              <svg
                className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-white/40"
                width="10"
                height="10"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
              >
                <path d="M6 9l6 6 6-6" />
              </svg>
            </div>

            {hasAnyData && (
              <div className="relative hidden lg:block" ref={tooltipRef}>
                <button
                  onClick={() => setShowDataTooltip((v) => !v)}
                  className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/5 border border-white/10 hover:border-white/25 transition-colors"
                >
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" />
                  <span className="text-xs text-white/60 font-medium">Data status</span>
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
                    className={`text-white/40 transition-transform ${showDataTooltip ? "rotate-180" : ""}`}>
                    <polyline points="6 9 12 15 18 9" />
                  </svg>
                </button>
                {showDataTooltip && (
                  <div className="absolute top-full left-0 mt-2 z-50 bg-[#111] border border-white/15 rounded-xl p-3 shadow-xl min-w-[220px]">
                    <p className="text-xs text-white/40 font-medium uppercase tracking-wider mb-2">Last updated</p>
                    <div className="space-y-2 max-h-48 overflow-y-auto">
                      {hasReceivableAgent && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-blue-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Receivables</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.receivable)}</p>
                          </div>
                        </div>
                      )}
                      {hasPayableAgent && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-purple-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Payables</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.payable)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("stock_p1") && dataStatus.stock_p1 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Stock P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.stock_p1)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("stock_p3") && dataStatus.stock_p3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-green-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Stock P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.stock_p3)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("sale_order_p1") && dataStatus.sale_order_p1 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-cyan-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Sale Orders P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.sale_order_p1)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("sale_order_p3") && dataStatus.sale_order_p3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-orange-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Sale Orders P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.sale_order_p3)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("material_availability") && dataStatus.material_availability && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-teal-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Material Availability P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.material_availability)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("material_availability_pt3") && dataStatus.material_availability_pt3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-lime-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Material Availability P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.material_availability_pt3)}</p>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="absolute inset-0 flex items-center justify-center pointer-events-none px-28 sm:px-36">
            <h1 className="font-semibold text-sm sm:text-base tracking-wide truncate text-center hidden sm:block">
              {getScopeText().title}
            </h1>
          </div>

          <div className="flex items-center justify-end gap-2 flex-1">
            {hasAnyData && (
              <div className="relative lg:hidden" ref={tooltipRef}>
                <button
                  onClick={() => setShowDataTooltip((v) => !v)}
                  className="flex items-center gap-1 px-2 py-1 rounded-full bg-white/5 border border-white/10 hover:border-white/25 transition-colors"
                >
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" />
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
                    className={`text-white/40 transition-transform ${showDataTooltip ? "rotate-180" : ""}`}>
                    <polyline points="6 9 12 15 18 9" />
                  </svg>
                </button>
                {showDataTooltip && (
                  <div className="absolute top-full right-0 mt-2 z-50 bg-[#111] border border-white/15 rounded-xl p-3 shadow-xl min-w-[200px]">
                    <p className="text-xs text-white/40 font-medium uppercase tracking-wider mb-2">Last updated</p>
                    <div className="space-y-2 max-h-48 overflow-y-auto">
                      {hasReceivableAgent && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-blue-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Receivables</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.receivable)}</p>
                          </div>
                        </div>
                      )}
                      {hasPayableAgent && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-purple-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Payables</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.payable)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("stock_p1") && dataStatus.stock_p1 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Stock P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.stock_p1)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("stock_p3") && dataStatus.stock_p3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-green-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Stock P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.stock_p3)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("sale_order_p1") && dataStatus.sale_order_p1 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-cyan-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Sale Orders P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.sale_order_p1)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("sale_order_p3") && dataStatus.sale_order_p3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-orange-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Sale Orders P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.sale_order_p3)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("material_availability") && dataStatus.material_availability && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-teal-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Material Availability P1</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.material_availability)}</p>
                          </div>
                        </div>
                      )}
                      {user?.agents?.includes("material_availability_pt3") && dataStatus.material_availability_pt3 && (
                        <div className="flex items-start gap-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-lime-400 shrink-0 mt-1" />
                          <div>
                            <p className="text-xs text-white/50 leading-none mb-0.5">Material Availability P3</p>
                            <p className="text-xs text-white font-medium">{formatTimestamp(dataStatus.material_availability_pt3)}</p>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
            {activeConv && activeConv.messages.length > 0 && (
              <button
                onClick={() => clearConversation(activeConv.id)}
                className="text-xs text-white font-bold hover:text-white/60 transition-colors shrink-0"
              >
                <span className="hidden sm:inline">Clear chat</span>
                <span className="sm:hidden">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <polyline points="3 6 5 6 21 6" />
                    <path d="M19 6l-1 14H6L5 6" />
                    <path d="M10 11v6M14 11v6" />
                    <path d="M9 6V4h6v2" />
                  </svg>
                </span>
              </button>
            )}
          </div>
        </div>

        {/* Messages area */}
        <div className="flex-1 overflow-y-auto px-3 sm:px-6 py-4 sm:py-6 space-y-4 sm:space-y-6">
          {!activeConv || activeConv.messages.length === 0 ? (
            <div className="flex flex-col items-center justify-center h-full text-center">
              {loadingHistory ? (
                <div className="flex gap-1 items-center">
                  <div className="w-1.5 h-1.5 bg-white/40 rounded-full animate-bounce" style={{ animationDelay: "0ms" }} />
                  <div className="w-1.5 h-1.5 bg-white/40 rounded-full animate-bounce" style={{ animationDelay: "150ms" }} />
                  <div className="w-1.5 h-1.5 bg-white/40 rounded-full animate-bounce" style={{ animationDelay: "300ms" }} />
                </div>
              ) : (
                <>
                  <div className="w-14 h-14 sm:w-16 sm:h-16 rounded-2xl bg-white flex items-center justify-center mb-4 sm:mb-5">
                    <svg width="32" height="32" viewBox="0 0 18 18" fill="none">
                      <rect x="2" y="2" width="6" height="6" fill="black" />
                      <rect x="10" y="2" width="6" height="6" fill="black" />
                      <rect x="2" y="10" width="6" height="6" fill="black" />
                      <rect x="10" y="10" width="3" height="3" fill="black" />
                      <rect x="13" y="13" width="3" height="3" fill="black" />
                    </svg>
                  </div>
                  <h2 className="text-base sm:text-lg font-semibold mb-2 tracking-wide">Welcome, {user.first_name}</h2>
                  <p className="text-white/45 text-xs sm:text-sm max-w-xs sm:max-w-md px-4">{getScopeText().subtitle}</p>
                </>
              )}
            </div>
          ) : (
            activeConv.messages.map((msg, i) => (
              <div key={i} className={`flex gap-2 sm:gap-3 ${msg.role === "user" ? "justify-end" : "justify-start"}`}>

                {msg.role === "assistant" && msg.content && (
                  <div className="w-6 h-6 sm:w-7 sm:h-7 rounded-lg bg-white flex items-center justify-center shrink-0 mt-1">
                    <svg width="12" height="12" viewBox="0 0 18 18" fill="none">
                      <rect x="2" y="2" width="6" height="6" fill="black" />
                      <rect x="10" y="2" width="6" height="6" fill="black" />
                      <rect x="2" y="10" width="6" height="6" fill="black" />
                      <rect x="10" y="10" width="3" height="3" fill="black" />
                      <rect x="13" y="13" width="3" height="3" fill="black" />
                    </svg>
                  </div>
                )}

                {msg.role === "user" ? (
                  <div className="flex flex-col items-end gap-1 max-w-[85%] sm:max-w-2xl group/usermsg">
                    {/* ── EDIT MODE ── */}
                    {editingMsgIdx === i ? (
                      <div className="w-full">
                        <textarea
                          ref={editInputRef}
                          value={editingContent}
                          onChange={(e) => setEditingContent(e.target.value)}
                          onKeyDown={(e) => handleEditKeyDown(e, i)}
                          className="w-full rounded-2xl rounded-tr-sm px-3 sm:px-4 py-2 sm:py-3 text-xs sm:text-sm leading-relaxed bg-white text-black resize-none outline-none min-h-[60px]"
                          rows={3}
                        />
                        <div className="flex gap-2 mt-1.5 justify-end">
                          <button
                            onClick={cancelEdit}
                            className="text-xs text-white/40 hover:text-white/70 px-3 py-1 rounded-lg border border-white/10 hover:border-white/25 transition-colors"
                          >
                            Cancel
                          </button>
                          <button
                            onClick={() => saveEdit(i)}
                            disabled={!editingContent.trim()}
                            className="text-xs bg-white text-black px-3 py-1 rounded-lg hover:bg-white/85 disabled:opacity-40 transition-colors font-medium"
                          >
                            Send
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <div className="rounded-2xl rounded-tr-sm px-3 sm:px-4 py-2 sm:py-3 text-xs sm:text-sm leading-relaxed bg-white text-black">
                          {msg.content}
                        </div>
                        {/* ── Edit pencil button — always visible ── */}
                        {!loading && (
                          <button
                            onClick={() => startEdit(i, msg.content)}
                            className="flex items-center gap-1 text-xs text-white/70 hover:text-white px-1 transition-colors"
                            title="Edit message"
                          >
                            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
                              <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
                            </svg>
                            Edit
                          </button>
                        )}
                      </>
                    )}
                  </div>
                ) : msg.content && isBulkEmailDraft(msg.content) ? (
                  <div className="max-w-[92%] sm:max-w-3xl">
                    <div className="rounded-2xl rounded-tl-sm px-3 sm:px-4 py-3 bg-white/5 border border-white/10 text-white/85">
                      <BulkEmailDraftCard content={msg.content} apiBase={API} />
                    </div>
                    <div className="flex gap-2 mt-3 flex-wrap">
                      <button
                        onClick={() => sendBulkDraft(activeId!)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-green-500/70 bg-black/40 text-white hover:bg-green-500/10 hover:border-green-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
                          <path d="M16.6915026,12.4744748 L3.50612381,13.2599618 C3.19218622,13.2599618 3.03521743,13.4170592 3.03521743,13.5741566 L1.15159189,20.0151496 C0.8376543,20.8006365 0.99,21.89 1.77946707,22.52 C2.41,22.99 3.50612381,23.1 4.13399899,22.9429026 L21.714504,14.0454487 C22.6563168,13.5741566 23.1272231,12.6315722 22.9702544,11.6889879 L4.13399899,1.05753491 C3.34915502,0.9004375 2.40734225,1.00636533 1.77946707,1.4776575 C0.994623095,2.10604706 0.837654326,3.0486314 1.15159189,3.99701575 L3.03521743,10.4380088 C3.03521743,10.5951061 3.19218622,10.7522035 3.50612381,10.7522035 L16.6915026,11.5376904 C16.6915026,11.5376904 17.1624089,11.5376904 17.1624089,12.0089825 C17.1624089,12.4744748 16.6915026,12.4744748 16.6915026,12.4744748 Z" />
                        </svg>
                        Send All
                      </button>
                      <button
                        onClick={() => editBulkDraft(activeId!, msg.content)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-blue-500/70 bg-black/40 text-white hover:bg-blue-500/10 hover:border-blue-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
                          <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
                        </svg>
                        Edit
                      </button>
                      <button
                        onClick={() => cancelBulkDraft(activeId!)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-red-500/70 bg-black/40 text-white hover:bg-red-500/10 hover:border-red-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <line x1="18" y1="6" x2="6" y2="18" />
                          <line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : msg.content && isEmailDraft(msg.content) ? (
                  <div className="max-w-[92%] sm:max-w-3xl">
                    <div className="rounded-2xl rounded-tl-sm px-3 sm:px-4 py-3 bg-white/5 border border-white/10 text-white/85">
                      <EmailDraftCard content={msg.content} apiBase={API} />
                    </div>
                    <div className="flex gap-2 mt-3 flex-wrap">
                      <button
                        onClick={() => sendDraft(activeId!, msg.content)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-green-500/70 bg-black/40 text-white hover:bg-green-500/10 hover:border-green-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
                          <path d="M16.6915026,12.4744748 L3.50612381,13.2599618 C3.19218622,13.2599618 3.03521743,13.4170592 3.03521743,13.5741566 L1.15159189,20.0151496 C0.8376543,20.8006365 0.99,21.89 1.77946707,22.52 C2.41,22.99 3.50612381,23.1 4.13399899,22.9429026 L21.714504,14.0454487 C22.6563168,13.5741566 23.1272231,12.6315722 22.9702544,11.6889879 L4.13399899,1.05753491 C3.34915502,0.9004375 2.40734225,1.00636533 1.77946707,1.4776575 C0.994623095,2.10604706 0.837654326,3.0486314 1.15159189,3.99701575 L3.03521743,10.4380088 C3.03521743,10.5951061 3.19218622,10.7522035 3.50612381,10.7522035 L16.6915026,11.5376904 C16.6915026,11.5376904 17.1624089,11.5376904 17.1624089,12.0089825 C17.1624089,12.4744748 16.6915026,12.4744748 16.6915026,12.4744748 Z" />
                        </svg>
                        Send
                      </button>
                      <button
                        onClick={() => editDraft(activeId!, i, msg.content)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-blue-500/70 bg-black/40 text-white hover:bg-blue-500/10 hover:border-blue-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
                          <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
                        </svg>
                        Edit
                      </button>
                      <button
                        onClick={() => cancelDraft(activeId!)}
                        disabled={draftSendingId === activeId || isDraftFinalized(activeId!)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition-all border border-red-500/70 bg-black/40 text-white hover:bg-red-500/10 hover:border-red-400 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-black/40"
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <line x1="18" y1="6" x2="6" y2="18" />
                          <line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : msg.content ? (
                  <div className="max-w-[92%] sm:max-w-3xl">
                    <div className="rounded-2xl rounded-tl-sm px-3 sm:px-4 py-2 sm:py-3 text-xs sm:text-sm bg-white/5 border border-white/10 text-white/85">
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm]}
                        components={{
                          table: ({ children }) => (
                            <div className="overflow-x-auto my-2 sm:my-3 rounded-lg border border-white/10 -mx-1">
                              <table className="w-full border-collapse" style={{ fontSize: "inherit" }}>{children}</table>
                            </div>
                          ),
                          thead: ({ children }) => <thead className="bg-white/5 border-b border-white/15">{children}</thead>,
                          tbody: ({ children }) => <tbody className="divide-y divide-white/8">{children}</tbody>,
                          tr: ({ children }) => <tr className="hover:bg-white/5 transition-colors">{children}</tr>,
                          th: ({ children }) => (
                            <th className="text-left px-2 sm:px-4 py-1.5 sm:py-2.5 font-semibold text-white uppercase tracking-wide whitespace-nowrap" style={{ fontSize: "0.65rem" }}>
                              {children}
                            </th>
                          ),
                          td: ({ children }) => (
                            <td className="px-2 sm:px-4 py-1.5 sm:py-2.5 text-white/70 whitespace-nowrap" style={{ fontSize: "0.7rem" }}>
                              {children}
                            </td>
                          ),
                          strong: ({ children }) => <strong className="font-semibold text-white">{children}</strong>,
                          h1: ({ children }) => <h1 className="text-sm sm:text-base font-bold text-white mt-3 sm:mt-4 mb-1.5 sm:mb-2">{children}</h1>,
                          h2: ({ children }) => <h2 className="text-xs sm:text-sm font-bold text-white mt-2 sm:mt-3 mb-1 sm:mb-1.5">{children}</h2>,
                          h3: ({ children }) => <h3 className="text-xs sm:text-sm font-semibold text-white/90 mt-2 mb-1">{children}</h3>,
                          ul: ({ children }) => <ul className="list-disc list-inside space-y-1 my-1.5 sm:my-2 text-white/75">{children}</ul>,
                          ol: ({ children }) => <ol className="list-decimal list-inside space-y-1 my-1.5 sm:my-2 text-white/75">{children}</ol>,
                          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
                          code: ({ inline, children }: { inline?: boolean; children?: React.ReactNode }) =>
                            inline ? (
                              <code className="bg-white/10 rounded px-1 py-0.5 font-mono text-white/90" style={{ fontSize: "0.7rem" }}>{children}</code>
                            ) : (
                              <pre className="bg-white/5 border border-white/10 rounded-lg p-2 sm:p-3 my-2 overflow-x-auto">
                                <code className="font-mono text-white/80" style={{ fontSize: "0.65rem" }}>{children}</code>
                              </pre>
                            ),
                          a: ({ href, children }) => (
                            <a
                              href={href}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-semibold underline underline-offset-2 text-blue-400 hover:text-blue-300 transition-colors"
                              onClick={(e) => {
                                e.stopPropagation();
                                if (href) {
                                  e.preventDefault();
                                  window.open(href, '_blank', 'noopener,noreferrer');
                                }
                              }}
                            >
                              {children}
                            </a>
                          ),
                          p: ({ children }) => <div className="leading-relaxed mb-1.5 sm:mb-2 last:mb-0">{children}</div>,
                          hr: () => <hr className="border-white/10 my-2 sm:my-3" />,
                          blockquote: ({ children }) => (
                            <blockquote className="border-l-2 border-white/30 pl-3 my-2 text-white/50 italic">{children}</blockquote>
                          ),
                        }}
                      >
                        {normalizePdfLinks(msg.content, API)}
                      </ReactMarkdown>
                    </div>

                    {/* ── NEW: Retry button — only on last assistant message when not loading ── */}
                    {!loading && i === activeConv.messages.length - 1 && msg.role === "assistant" && (
                      <button
                        onClick={retryLastResponse}
                        className="mt-1.5 flex items-center gap-1 text-xs text-white/70 hover:text-white transition-colors px-1"
                        title="Retry response"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <polyline points="1 4 1 10 7 10" />
                          <path d="M3.51 15a9 9 0 1 0 .49-4" />
                        </svg>
                        Retry
                      </button>
                    )}
                  </div>
                ) : null}

                {msg.role === "user" && editingMsgIdx !== i && (
                  <div className="w-6 h-6 sm:w-7 sm:h-7 rounded-lg bg-white/10 border border-white/15 flex items-center justify-center text-xs shrink-0 mt-1 font-medium">
                    {getInitials()}
                  </div>
                )}
              </div>
            ))
          )}

          {loading && (
            <div className="flex gap-2 sm:gap-3 justify-start">
              <div className="w-6 h-6 sm:w-7 sm:h-7 rounded-lg bg-white flex items-center justify-center shrink-0 mt-1">
                <svg width="12" height="12" viewBox="0 0 18 18" fill="none">
                  <rect x="2" y="2" width="6" height="6" fill="black" />
                  <rect x="10" y="2" width="6" height="6" fill="black" />
                  <rect x="2" y="10" width="6" height="6" fill="black" />
                  <rect x="10" y="10" width="3" height="3" fill="black" />
                  <rect x="13" y="13" width="3" height="3" fill="black" />
                </svg>
              </div>
              <div className="bg-white/5 border border-white/10 rounded-2xl rounded-tl-sm px-3 sm:px-4 py-2 sm:py-3">
                <div className="flex gap-1 items-center h-4">
                  <div className="w-1.5 h-1.5 bg-white/60 rounded-full animate-bounce" style={{ animationDelay: "0ms" }} />
                  <div className="w-1.5 h-1.5 bg-white/60 rounded-full animate-bounce" style={{ animationDelay: "150ms" }} />
                  <div className="w-1.5 h-1.5 bg-white/60 rounded-full animate-bounce" style={{ animationDelay: "300ms" }} />
                </div>
              </div>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        {draftEditor && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-4">
            <div className="w-full max-w-3xl rounded-2xl border border-white/10 bg-[#0d0d0d] p-4 sm:p-5 shadow-2xl">
              <div className="flex items-center justify-between gap-3 mb-4">
                <div>
                  <h3 className="text-base font-semibold">Edit Email Draft</h3>
                  <p className="text-xs text-white/45 mt-1">Change the message fields here. The attachment is preserved.</p>
                </div>
                <button onClick={() => setDraftEditor(null)} className="text-white/45 hover:text-white transition-colors">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M18 6L6 18M6 6l12 12" />
                  </svg>
                </button>
              </div>

              <div className="space-y-3 max-h-[70vh] overflow-y-auto pr-1">
                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">To</span>
                  <input
                    value={draftEditor.to}
                    onChange={(e) => setDraftEditor({ ...draftEditor, to: e.target.value })}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30"
                  />
                </label>
                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">CC</span>
                  <input
                    value={draftEditor.cc}
                    onChange={(e) => setDraftEditor({ ...draftEditor, cc: e.target.value })}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30"
                  />
                </label>
                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">Subject</span>
                  <input
                    value={draftEditor.subject}
                    onChange={(e) => setDraftEditor({ ...draftEditor, subject: e.target.value })}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30"
                  />
                </label>
                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">Body</span>
                  <textarea
                    value={draftEditor.body}
                    onChange={(e) => setDraftEditor({ ...draftEditor, body: e.target.value })}
                    rows={10}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30 resize-y"
                  />
                </label>
                <div className="text-xs text-white/45">
                  Attachment: {draftEditor.attachment || "None"}
                </div>
              </div>

              <div className="mt-4 flex justify-end gap-2">
                <button
                  onClick={() => setDraftEditor(null)}
                  className="rounded-lg border border-white/10 px-3 py-2 text-sm text-white/70 hover:text-white hover:border-white/25"
                >
                  Cancel
                </button>
                <button
                  onClick={saveDraftEditor}
                  className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm font-medium text-white hover:bg-white/10"
                >
                  Save Draft
                </button>
              </div>
            </div>
          </div>
        )}

        {bulkDraftEditor && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-4">
            <div className="w-full max-w-4xl rounded-2xl border border-white/10 bg-[#0d0d0d] p-4 sm:p-5 shadow-2xl">
              <div className="flex items-center justify-between gap-3 mb-4">
                <div>
                  <h3 className="text-base font-semibold">Edit Bulk Email Draft</h3>
                  <p className="text-xs text-white/45 mt-1">Edit email and CC per recipient. Subject and body apply to all.</p>
                </div>
                <button onClick={() => setBulkDraftEditor(null)} className="text-white/45 hover:text-white transition-colors">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M18 6L6 18M6 6l12 12" />
                  </svg>
                </button>
              </div>

              <div className="space-y-4 max-h-[70vh] overflow-y-auto pr-1">
                <div>
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-2">Recipients</span>
                  <div className="space-y-2">
                    {bulkDraftEditor.customers.map((customer, idx) => (
                      <div key={idx} className="grid grid-cols-[1fr_1fr_1fr] gap-2 items-center">
                        <span className="text-xs text-white/70 truncate">{customer.name}</span>
                        <input
                          value={customer.email}
                          onChange={(e) => {
                            const updated = [...bulkDraftEditor.customers];
                            updated[idx] = { ...updated[idx], email: e.target.value };
                            setBulkDraftEditor({ ...bulkDraftEditor, customers: updated });
                          }}
                          placeholder="Email"
                          className="rounded-lg border border-white/10 bg-black/40 px-2 py-1.5 text-xs outline-none focus:border-white/30"
                        />
                        <input
                          value={customer.cc}
                          onChange={(e) => {
                            const updated = [...bulkDraftEditor.customers];
                            updated[idx] = { ...updated[idx], cc: e.target.value };
                            setBulkDraftEditor({ ...bulkDraftEditor, customers: updated });
                          }}
                          placeholder="CC (optional)"
                          className="rounded-lg border border-white/10 bg-black/40 px-2 py-1.5 text-xs outline-none focus:border-white/30"
                        />
                      </div>
                    ))}
                  </div>
                </div>

                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">Subject</span>
                  <input
                    value={bulkDraftEditor.subject}
                    onChange={(e) => setBulkDraftEditor({ ...bulkDraftEditor, subject: e.target.value })}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30"
                  />
                </label>

                <label className="block">
                  <span className="block text-xs uppercase tracking-wide text-white/45 mb-1">
                    Body <span className="text-white/25 normal-case">(use {"{customer_name}"} for personalisation)</span>
                  </span>
                  <textarea
                    value={bulkDraftEditor.body}
                    onChange={(e) => setBulkDraftEditor({ ...bulkDraftEditor, body: e.target.value })}
                    rows={8}
                    className="w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-sm outline-none focus:border-white/30 resize-y font-mono"
                  />
                </label>
              </div>

              <div className="mt-4 flex justify-end gap-2">
                <button
                  onClick={() => setBulkDraftEditor(null)}
                  className="rounded-lg border border-white/10 px-3 py-2 text-sm text-white/70 hover:text-white hover:border-white/25"
                >
                  Cancel
                </button>
                <button
                  onClick={saveBulkDraftEditor}
                  className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm font-medium text-white hover:bg-white/10"
                >
                  Save Draft
                </button>
              </div>
            </div>
          </div>
        )}

        {activeConv && activeConv.user_message_count >= MAX_MESSAGES - 5 && activeConv.user_message_count < MAX_MESSAGES && (
          <div className="px-4 py-2 bg-amber-500/10 border-t border-amber-500/20">
            <p className="text-xs text-amber-400 text-center">
              {MAX_MESSAGES - activeConv.user_message_count} messages remaining in this conversation
            </p>
          </div>
        )}
        {activeConv && activeConv.user_message_count >= MAX_MESSAGES && (
          <div className="px-4 py-2 bg-red-500/10 border-t border-red-500/20">
            <p className="text-xs text-red-400 text-center">This conversation is full. Please start a new one.</p>
          </div>
        )}

        {/* Input bar */}
        <div className="p-3 sm:p-4 border-t border-white/10">
          <div className="flex flex-col gap-2 bg-white/5 border border-white/10 rounded-2xl px-3 sm:px-4 py-2.5 sm:py-3 focus-within:border-white/30 transition-colors">
            {selectedAgent === "sales_tax" ? (
              <div className="flex gap-1.5 flex-wrap">
                <button
                  onClick={() => setSelectedTool((prev) => (prev === "find" ? null : "find"))}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs border transition-all ${selectedTool === "find"
                    ? "bg-white text-black border-white font-medium"
                    : "bg-white/5 text-white/50 border-white/10 hover:border-white/25"
                    }`}
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <circle cx="11" cy="11" r="8" />
                    <line x1="21" y1="21" x2="16.65" y2="16.65" />
                  </svg>
                  Find Invoices
                </button>
                <button
                  onClick={() => setSelectedTool((prev) => (prev === "email" ? null : "email"))}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs border transition-all ${selectedTool === "email"
                    ? "bg-white text-black border-white font-medium"
                    : "bg-white/5 text-white/50 border-white/10 hover:border-white/25"
                    }`}
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
                    <polyline points="22,6 12,13 2,6" />
                  </svg>
                  Email Invoices
                </button>
              </div>
            ) : selectedAgent === "material_availability" || selectedAgent === "material_availability_pt3" ? (
              <div className="flex gap-1.5 flex-wrap">
                <button
                  onClick={() => setSelectedTool((prev) => (prev === "email" ? null : "email"))}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs border transition-all ${selectedTool === "email"
                    ? "bg-white text-black border-white font-medium"
                    : "bg-white/5 text-white/50 border-white/10 hover:border-white/25"
                    }`}
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
                    <polyline points="22,6 12,13 2,6" />
                  </svg>
                  Email
                </button>
              </div>
            ) : (
              <div className="flex gap-1.5 flex-wrap">
                <button
                  onClick={() => setSelectedTool((prev) => (prev === "pdf" ? null : "pdf"))}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs border transition-all ${selectedTool === "pdf"
                    ? "bg-white text-black border-white font-medium"
                    : "bg-white/5 text-white/50 border-white/10 hover:border-white/25"
                    }`}
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                    <polyline points="14 2 14 8 20 8" />
                  </svg>
                  Generate PDF
                </button>
                <button
                  onClick={() => setSelectedTool((prev) => (prev === "email" ? null : "email"))}
                  className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs border transition-all ${selectedTool === "email"
                    ? "bg-white text-black border-white font-medium"
                    : "bg-white/5 text-white/50 border-white/10 hover:border-white/25"
                    }`}
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
                    <polyline points="22,6 12,13 2,6" />
                  </svg>
                  Email
                </button>
              </div>
            )}
            <div className="flex gap-2 items-center">
              <textarea
                ref={inputRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={getScopeText().placeholder}
                rows={1}
                disabled={(activeConv?.user_message_count ?? 0) >= MAX_MESSAGES}
                className="flex-1 bg-transparent text-xs sm:text-sm text-white placeholder-white/40 resize-none outline-none max-h-32 leading-6 self-center disabled:opacity-30"
                style={({ fieldSizing: "content" } as React.CSSProperties)}
              />
              <button
                onClick={toggleVoice}
                className={`w-8 h-8 rounded-xl flex items-center justify-center transition-all shrink-0 ${isListening ? "bg-red-500 hover:bg-red-400 animate-pulse" : "bg-white/10 hover:bg-white/20"}`}
                title={isListening ? "Click to stop & transcribe" : "Click to speak"}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2">
                  <rect x="9" y="2" width="6" height="11" rx="3" />
                  <path d="M5 10a7 7 0 0 0 14 0" />
                  <line x1="12" y1="19" x2="12" y2="23" />
                  <line x1="8" y1="23" x2="16" y2="23" />
                </svg>
              </button>
              {loading ? (
                <button
                  onClick={stopStreaming}
                  className="w-8 h-8 rounded-xl bg-white/10 hover:bg-white/20 border border-white/20 flex items-center justify-center transition-all shrink-0"
                  title="Stop response"
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="white">
                    <rect x="4" y="4" width="16" height="16" rx="2" />
                  </svg>
                </button>
              ) : (
                <button
                  onClick={sendMessage}
                  disabled={!input.trim() || (activeConv?.user_message_count ?? 0) >= MAX_MESSAGES}
                  className="w-8 h-8 rounded-xl bg-white hover:bg-white/85 disabled:opacity-20 disabled:cursor-not-allowed flex items-center justify-center transition-all shrink-0"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="black" strokeWidth="2.5">
                    <path d="M22 2L11 13M22 2L15 22L11 13M11 13L2 9L22 2" />
                  </svg>
                </button>
              )}
            </div>
          </div>
          <p className="text-center text-xs text-white/75 font-medium mt-2 hidden sm:block">
            Press Enter to send · Shift+Enter for new line · Click mic to record
          </p>
        </div>
      </div>
    </div>
  );
}


