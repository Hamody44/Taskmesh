import { useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/_core/hooks/useAuth";
import { startLogin } from "@/const";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Bot,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Code2,
  Cpu,
  Database,
  Github,
  KeyRound,
  Layers3,
  LayoutDashboard,
  LockKeyhole,
  LogOut,
  Menu,
  Pencil,
  Paperclip,
  Pin,
  Plus,
  Puzzle,
  Radio,
  RefreshCw,
  Route,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  X,
  Users,
  UserPlus,
} from "lucide-react";

type Provider = {
  id: string;
  name: string;
  mark: string;
  color: string;
  quota: "per-model" | "shared";
  quotaLabel: string;
  models: number;
  remaining: number | null;
  unit: string;
  used: number;
  status: "healthy" | "attention" | "retired";
  keyUrl: string;
  configured: boolean;
  retired?: boolean;
  modelAvailability?: "free-limited" | "unknown" | "paid-api" | "retired";
  classificationMode?: string;
  catalogSource?: string;
  pricingSource?: string;
  classificationCheckedAt?: string;
  classificationFreshUntil?: string | null;
  classificationFresh?: boolean;
  freePolicySummary?: string;
  liveModels?: Array<{ id: string; qualityRank?: number; speedRank?: number; profileBasis?: string }>;
  usage: { requests: number; tokens: number };
  error?: string;
};

type RoutingPriority = "balanced" | "quality" | "speed" | "quota";
type TaskType = "coding" | "research" | "writing" | "data-analysis" | "debugging" | "translation" | "general";
type TaskPrioritySelection = RoutingPriority | "auto";
type UsageSummary = { days: number; total: { requests: number; tokens: number }; byProvider: Array<{ providerId: string; requests: number; tokens: number }>; byModel: Array<{ providerId: string; model: string; requests: number; tokens: number }>; timeseries: Array<{ date: string; requests: number; tokens: number }>; pricing: { message: string } };

type ChatBranchVersion = { content: string; continuation: ChatMessage[] };
type ChatComparisonResult = { providerId: string; provider?: string; model: string; content: string; actualTokens?: number; status?: "loading" | "error"; error?: string };

const initialProviders: Provider[] = [
  { id: "gemini", name: "Google Gemini", mark: "G", color: "#84a8ff", quota: "per-model", quotaLabel: "Per-model quota", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://aistudio.google.com/app/apikey", configured: false, usage: { requests: 0, tokens: 0 } },
  { id: "openai", name: "OpenAI", mark: "O", color: "#83e6c0", quota: "shared", quotaLabel: "Shared credits", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://platform.openai.com/api-keys", configured: false, usage: { requests: 0, tokens: 0 } },
  { id: "groq", name: "Groq", mark: "✦", color: "#ffb87c", quota: "shared", quotaLabel: "Shared provider quota", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://console.groq.com/keys", configured: false, usage: { requests: 0, tokens: 0 } },
  { id: "mistral", name: "Mistral", mark: "M", color: "#b89cff", quota: "per-model", quotaLabel: "Per-model quota", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://console.mistral.ai/api-keys", configured: false, usage: { requests: 0, tokens: 0 } },
  { id: "github", name: "GitHub Models", mark: "◆", color: "#d1d9e0", quota: "per-model", quotaLabel: "Per-model quota", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://github.com/settings/tokens/new?scopes=read:user", configured: false, usage: { requests: 0, tokens: 0 } },
  { id: "openrouter", name: "OpenRouter", mark: "◈", color: "#e69bff", quota: "shared", quotaLabel: "Shared provider credits", models: 0, remaining: null, unit: "not exposed", used: 0, status: "healthy", keyUrl: "https://openrouter.ai/settings/keys", configured: false, usage: { requests: 0, tokens: 0 } },
];

const logSeed: Array<{ time: string; tone: string; label: string; detail: string }> = [];

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider?: string;
  model?: string;
  switched?: boolean;
  attempts?: Array<{ providerId: string; model: string; error: string }>;
  selectionReason?: string;
  taskType?: TaskType;
  taskConfidence?: number;
  taskClassificationReason?: string;
  taskTypeOverridden?: boolean;
  actualTokens?: number;
  status?: "loading" | "error";
  branches?: ChatBranchVersion[];
  activeBranch?: number;
  comparisonResults?: ChatComparisonResult[];
};

const promptTemplates = [
  { id: "review", label: "مراجعة كود", description: "راجع الجودة والأمان والمشكلات", content: "راجع الكود التالي، واشرح الأخطاء والمخاطر واقترح تحسينات عملية:\n\n[CONTEXT]" },
  { id: "summarize", label: "تلخيص نص", description: "استخرج الأفكار والقرارات الرئيسية", content: "لخّص النص التالي في نقاط واضحة، مع إبراز أهم الأفكار والقرارات:\n\n[CONTEXT]" },
  { id: "explain", label: "شرح تقني", description: "شرح مبسّط مع مثال", content: "اشرح الموضوع التقني التالي بلغة واضحة، ثم قدّم مثالًا عمليًا:\n\n[CONTEXT]" },
];

type GithubRepository = { id: number; fullName: string; name: string; owner: string; private: boolean; url: string; defaultBranch: string; description: string | null };
type GithubFile = { path: string; sha: string; size: number };
type GithubState = { connected: boolean; user: { login: string; name: string | null; avatarUrl: string; url: string } | null; repositories: GithubRepository[]; error?: string };
type ChatAttachment = { id: string; name: string; content: string; size: number };
const MAX_CHAT_ATTACHMENT_BYTES = 700_000;

type AssistantFile = { path: string; content: string };

function normaliseAssistantPath(value: string | undefined) {
  const path = value?.trim().replace(/^['"`]|['"`]$/g, "").replace(/^\.\//, "").replace(/^b\//, "");
  if (!path || path === "/dev/null" || path.includes("..") || path.startsWith("/") || /[\u0000-\u001f]/.test(path)) return "";
  return path;
}

function looksLikeFilePath(value: string) {
  const path = normaliseAssistantPath(value);
  return Boolean(path && (path.includes("/") || /\.[A-Za-z0-9_-]{1,12}$/.test(path)));
}

function extractAssistantFiles(content: string): AssistantFile[] {
  const files: AssistantFile[] = [];
  const addFile = (rawPath: string | undefined, rawContent: string) => {
    const path = normaliseAssistantPath(rawPath);
    if (path && rawContent.trim() && !files.some(file => file.path === path)) files.push({ path, content: rawContent.trim() });
  };

  // Preferred format: ```tsx path=src/App.tsx``` or ```file=src/App.tsx```.
  const fence = /```([^\n]*)\n([\s\S]*?)```/g;
  for (const match of content.matchAll(fence)) {
    const info = match[1].trim();
    const precedingLines = content.slice(0, match.index ?? 0).split("\n").slice(-6);
    const infoPath = info.match(/(?:path|file)\s*[:=]\s*[`'\"]?([^\s`'\"]+)[`'\"]?/i)?.[1];
    const labeledPath = precedingLines.join("\n").match(/(?:^|\n)\s*(?:#{1,6}\s*)?(?:[*_]{0,2})?(?:path|file)\s*(?:[*_]{0,2})\s*[:=]\s*[`'\"]?([^\s`'\"]+)[`'\"]?\s*(?:[*_]{0,2})\s*$/i)?.[1];
    const headingPath = precedingLines.join("\n").match(/(?:^|\n)\s*#{1,6}\s*[`'\"]?([^\s`'\"]+)[`'\"]?\s*$/)?.[1];
    const barePath = precedingLines.at(-1)?.trim().replace(/^[`'\"]|[`'\"]$/g, "");
    addFile(infoPath ?? labeledPath ?? (headingPath && looksLikeFilePath(headingPath) ? headingPath : undefined) ?? (barePath && looksLikeFilePath(barePath) ? barePath : undefined), match[2]);
  }

  // Also accept explicit XML-style responses: <file path="src/App.tsx">...</file>.
  for (const match of content.matchAll(/<file\s+(?:path|name)\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)<\/file>/gi)) addFile(match[1], match[2]);

  // Accept a JSON response containing { files: [{ path, content }] }, including a fenced JSON block.
  const jsonCandidates = [content, ...Array.from(content.matchAll(/```(?:json)?\s*\n([\s\S]*?)```/gi), match => match[1])];
  for (const candidate of jsonCandidates) {
    try {
      const parsed = JSON.parse(candidate.trim()) as { files?: Array<{ path?: string; content?: string }> };
      if (Array.isArray(parsed.files)) parsed.files.forEach(file => { if (typeof file.path === "string" && typeof file.content === "string") addFile(file.path, file.content); });
    } catch { /* Normal Markdown/text response; the fenced and labeled parsers handle it. */ }
  }

  return files;
}

function assistantHasUnifiedDiff(content: string) {
  return /(?:^|\n)diff --git\s+a\/[^\s]+\s+b\/[^\s]+|(?:^|\n)\+\+\+\s+b\/[^\s]+/m.test(content);
}

const initialChatMessages: ChatMessage[] = [{
  id: "welcome",
  role: "assistant",
  content: "مرحبًا. أنا Chat AI داخل TaskMesh. اكتب طلبك وسأختار نموذجًا مجانيًا متاحًا، ثم أتابع تلقائيًا عبر fallback إذا تعذر المسار الأساسي.",
}];

type ChatSession = { id: string; title: string; pinned: boolean; createdAt: string; updatedAt: string; messages: ChatMessage[] };
type WorkspaceRole = "owner" | "admin" | "member" | "viewer";
type Workspace = { id: string; name: string; role: WorkspaceRole; createdAt: string };
type WorkspaceMember = { openId: string; role: WorkspaceRole; name: string | null; email: string | null; joinedAt: string };
function routingPreferenceKey(ownerOpenId: string) { return `taskmesh-routing-priority-v1:${encodeURIComponent(ownerOpenId)}`; }
function workspaceSelectionKey(ownerOpenId: string) { return `taskmesh-active-workspace-v1:${encodeURIComponent(ownerOpenId)}`; }
function roleLabel(role: WorkspaceRole) { return ({ owner: "مالك", admin: "مسؤول", member: "عضو", viewer: "مشاهد" })[role]; }

function newChatSession(): ChatSession {
  const now = new Date().toISOString();
  return { id: `chat-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, title: "محادثة جديدة", pinned: false, createdAt: now, updatedAt: now, messages: initialChatMessages };
}

type HomeDashboardProps = { ownerOpenId: string; userName: string; userEmail: string; onLogout: () => void };

export default function Home() {
  const auth = useAuth();
  if (auth.loading) {
    return <main className="auth-loading" dir="rtl"><div className="auth-loading-card"><strong>Taskmesh</strong><p>جارٍ التحقق من جلسة الدخول…</p></div></main>;
  }
  if (!auth.user) {
    return <main className="auth-loading" dir="rtl"><div className="auth-loading-card"><strong>Taskmesh</strong><p>يلزم تسجيل الدخول للوصول إلى مساحة العمل الخاصة بك.</p><button className="auth-login-button" onClick={() => startLogin()}>تسجيل الدخول عبر Manus</button></div></main>;
  }
  return <HomeDashboard
    ownerOpenId={auth.user.openId}
    userName={auth.user.name?.trim() || auth.user.email || auth.user.openId}
    userEmail={auth.user.email || "حساب مسجل الدخول"}
    onLogout={() => { void auth.logout(); }}
  />;
}

function HomeDashboard({ ownerOpenId, userName, userEmail, onLogout }: HomeDashboardProps) {
  const [providers, setProviders] = useState(initialProviders);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState("");
  const [workspaceMembers, setWorkspaceMembers] = useState<WorkspaceMember[]>([]);
  const [workspaceError, setWorkspaceError] = useState("");
  const [workspaceBusy, setWorkspaceBusy] = useState(false);
  const [workspaceName, setWorkspaceName] = useState("");
  const [inviteOpenId, setInviteOpenId] = useState("");
  const [inviteRole, setInviteRole] = useState<Exclude<WorkspaceRole, "owner">>("member");
  const [usageSummary, setUsageSummary] = useState<UsageSummary | null>(null);
  const [logs, setLogs] = useState(logSeed);
  const [task, setTask] = useState("Design a resilient orchestration strategy for a multi-provider AI workspace that can route around free-tier limits.");
  const [activeNav, setActiveNav] = useState("Overview");
  const [showKeyForm, setShowKeyForm] = useState(false);
  const [selectedProviderId, setSelectedProviderId] = useState("gemini");
  const [isValidating, setIsValidating] = useState(false);
  const [isSavingKey, setIsSavingKey] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [toast, setToast] = useState("");
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>(initialChatMessages);
  const [chatSessions, setChatSessions] = useState<ChatSession[]>([]);
  const [activeChatId, setActiveChatId] = useState("");
  const [chatInput, setChatInput] = useState("");
  const [chatAttachments, setChatAttachments] = useState<ChatAttachment[]>([]);
  const [chatProviderId, setChatProviderId] = useState("auto");
  const [chatModel, setChatModel] = useState("auto");
  const [comparisonMode, setComparisonMode] = useState(false);
  const [comparisonModelA, setComparisonModelA] = useState("");
  const [comparisonModelB, setComparisonModelB] = useState("");
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [slashMenuOpen, setSlashMenuOpen] = useState(false);
  const [slashQuery, setSlashQuery] = useState("");
  const chatTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const chatThreadRef = useRef<HTMLDivElement | null>(null);
  const [chatPriority, setChatPriority] = useState<TaskPrioritySelection>(() => {
    if (typeof window === "undefined") return "balanced";
    const value = window.localStorage.getItem(routingPreferenceKey(ownerOpenId));
    return value === "quality" || value === "speed" || value === "quota" || value === "auto" ? value : "auto";
  });
  const [taskTypeOverride, setTaskTypeOverride] = useState<TaskType | "auto">("auto");
  const [isChatRunning, setIsChatRunning] = useState(false);
  const chatAbortRef = useRef<AbortController | null>(null);
  const [github, setGithub] = useState<GithubState>({ connected: false, user: null, repositories: [] });
  const [githubToken, setGithubToken] = useState("");
  const [githubBusy, setGithubBusy] = useState(false);
  const [githubRepo, setGithubRepo] = useState("");
  const [githubFiles, setGithubFiles] = useState<GithubFile[]>([]);
  const [githubPath, setGithubPath] = useState("README.md");
  const [githubFile, setGithubFile] = useState("");
  const [githubSha, setGithubSha] = useState("");
  const [githubCommitMessage, setGithubCommitMessage] = useState("Update from TaskMesh");
  const [githubPrTitle, setGithubPrTitle] = useState("");
  const [githubPrHead, setGithubPrHead] = useState("");
  const [githubPrBase, setGithubPrBase] = useState("");
  const chatFileInputRef = useRef<HTMLInputElement | null>(null);
  const membersRequestRef = useRef(0);
  const activeWorkspace = workspaces.find((workspace) => workspace.id === activeWorkspaceId) ?? null;
  const canManageWorkspace = activeWorkspace?.role === "owner" || activeWorkspace?.role === "admin";
  const canReadProviders = Boolean(activeWorkspace && activeWorkspace.role !== "viewer");
  const canAccessGithub = Boolean(activeWorkspace && activeWorkspace.role !== "viewer");
  const canWriteConversations = Boolean(activeWorkspace && activeWorkspace.role !== "viewer");
  const canRunExecution = Boolean(activeWorkspace && activeWorkspace.role !== "viewer");

  useEffect(() => {
    const thread = chatThreadRef.current;
    if (!thread) return;
    requestAnimationFrame(() => thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" }));
  }, [chatMessages, isChatRunning]);

  function apiFetch(input: RequestInfo | URL, init: RequestInit = {}) {
    const headers = new Headers(init.headers);
    if (activeWorkspaceId) headers.set("x-workspace-id", activeWorkspaceId);
    return window.fetch(input, { ...init, headers });
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await apiFetch("/api/workspaces");
        const payload = await response.json() as { workspaces?: Workspace[]; error?: string };
        if (!response.ok) throw new Error(payload.error ?? "تعذر تحميل مساحات العمل");
        const options = payload.workspaces ?? [];
        if (cancelled) return;
        setWorkspaces(options);
        const stored = window.localStorage.getItem(workspaceSelectionKey(ownerOpenId));
        setActiveWorkspaceId(options.some((workspace) => workspace.id === stored) ? stored! : options[0]?.id ?? "");
        if (!options.length) setWorkspaceError("لا توجد مساحة عمل متاحة لهذا الحساب.");
      } catch (error) { if (!cancelled) setWorkspaceError(error instanceof Error ? error.message : "تعذر تحميل مساحات العمل"); }
    })();
    return () => { cancelled = true; };
  }, [ownerOpenId]);

  useEffect(() => {
    if (!activeWorkspaceId) return;
    window.localStorage.setItem(workspaceSelectionKey(ownerOpenId), activeWorkspaceId);
    setProviders(initialProviders);
    setUsageSummary(null);
    setChatSessions([]); setActiveChatId(""); setChatMessages(initialChatMessages);
    membersRequestRef.current += 1;
    setWorkspaceMembers([]); setWorkspaceError("");
    setGithub({ connected: false, user: null, repositories: [] }); setGithubRepo(""); setGithubFiles([]); setGithubFile("");
  }, [ownerOpenId, activeWorkspaceId]);

  useEffect(() => {
    window.localStorage.setItem(routingPreferenceKey(ownerOpenId), chatPriority);
  }, [ownerOpenId, chatPriority]);

  useEffect(() => {
    if (!activeWorkspaceId) return;
    let cancelled = false;
    (async () => {
      try {
        const response = await apiFetch("/api/chat/sessions");
        const payload = await response.json() as { sessions?: ChatSession[]; error?: string };
        if (!response.ok) throw new Error(payload.error ?? "تعذر تحميل المحادثات");
        const sessions = payload.sessions?.length ? payload.sessions : [newChatSession()];
        if (cancelled) return;
        setChatSessions(sessions); setActiveChatId(sessions[0].id); setChatMessages(sessions[0].messages.length ? sessions[0].messages : initialChatMessages);
      } catch (error) { if (!cancelled) setToast(error instanceof Error ? error.message : "تعذر تحميل المحادثات"); }
    })();
    return () => { cancelled = true; };
  }, [activeWorkspaceId]);

  useEffect(() => {
    if (!activeChatId) return;
    let updated: ChatSession | undefined;
    setChatSessions((sessions) => sessions.map((session) => {
      if (session.id !== activeChatId) return session;
      const firstUserMessage = chatMessages.find((message) => message.role === "user")?.content.trim();
      updated = { ...session, title: session.title === "محادثة جديدة" && firstUserMessage ? firstUserMessage.slice(0, 46) : session.title, messages: chatMessages, updatedAt: new Date().toISOString() };
      return updated;
    }));
    if (updated) void saveChatSession(updated);
  }, [activeChatId, chatMessages]);

  async function saveChatSession(session: ChatSession) {
    if (!canWriteConversations || !activeWorkspaceId) return;
    try {
      const response = await apiFetch(`/api/chat/sessions/${encodeURIComponent(session.id)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(session) });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر حفظ المحادثة");
    } catch (error) {
      setToast(error instanceof Error ? error.message : "تعذر حفظ المحادثة في قاعدة البيانات.");
    }
  }

  async function refreshMembers() {
    const workspaceId = activeWorkspaceId;
    if (!workspaceId) { setWorkspaceMembers([]); return; }
    const requestId = ++membersRequestRef.current;
    try {
      const response = await apiFetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/members`);
      const payload = await response.json() as { members?: WorkspaceMember[]; error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر تحميل أعضاء مساحة العمل");
      if (requestId !== membersRequestRef.current) return;
      setWorkspaceMembers(payload.members ?? []); setWorkspaceError("");
    } catch (error) {
      if (requestId === membersRequestRef.current) setWorkspaceError(error instanceof Error ? error.message : "تعذر تحميل أعضاء مساحة العمل");
    }
  }

  useEffect(() => { void refreshMembers(); }, [activeWorkspaceId]);

  async function createWorkspaceFromForm() {
    if (!workspaceName.trim()) { setWorkspaceError("أدخل اسم مساحة العمل."); return; }
    setWorkspaceBusy(true);
    try {
      const response = await apiFetch("/api/workspaces", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: workspaceName }) });
      const payload = await response.json() as { workspace?: Workspace; error?: string };
      if (!response.ok || !payload.workspace) throw new Error(payload.error ?? "تعذر إنشاء مساحة العمل.");
      setWorkspaces((items) => [...items, payload.workspace!]); setWorkspaceName(""); setActiveWorkspaceId(payload.workspace.id); setWorkspaceError("");
    } catch (error) { setWorkspaceError(error instanceof Error ? error.message : "تعذر إنشاء مساحة العمل."); }
    finally { setWorkspaceBusy(false); }
  }

  async function inviteMember() {
    if (!activeWorkspaceId || !inviteOpenId.trim()) return;
    setWorkspaceBusy(true);
    try {
      const response = await apiFetch(`/api/workspaces/${encodeURIComponent(activeWorkspaceId)}/invitations`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ openId: inviteOpenId.trim(), role: inviteRole }) });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذرت دعوة العضو.");
      setInviteOpenId(""); setWorkspaceError(""); await refreshMembers();
    } catch (error) { setWorkspaceError(error instanceof Error ? error.message : "تعذرت دعوة العضو."); }
    finally { setWorkspaceBusy(false); }
  }

  async function changeMemberRole(member: WorkspaceMember, role: WorkspaceRole) {
    if (!activeWorkspaceId) return;
    try {
      const response = await apiFetch(`/api/workspaces/${encodeURIComponent(activeWorkspaceId)}/members/${encodeURIComponent(member.openId)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }) });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر تغيير الدور.");
      await refreshMembers();
    } catch (error) { setWorkspaceError(error instanceof Error ? error.message : "تعذر تغيير الدور."); }
  }

  async function removeMember(member: WorkspaceMember) {
    if (!activeWorkspaceId || !window.confirm(`إزالة ${member.name || member.openId} من مساحة العمل؟`)) return;
    try {
      const response = await apiFetch(`/api/workspaces/${encodeURIComponent(activeWorkspaceId)}/members/${encodeURIComponent(member.openId)}`, { method: "DELETE" });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر إزالة العضو.");
      await refreshMembers();
    } catch (error) { setWorkspaceError(error instanceof Error ? error.message : "تعذر إزالة العضو."); }
  }

  function openKeyManager(providerId: string) {
    setSelectedProviderId(providerId);
    setKeyInput("");
    setShowKeyForm(true);
  }

  async function saveProviderKey() {
    if (!selectedProvider || !keyInput.trim()) return;
    setIsSavingKey(true);
    try {
      const response = await apiFetch(`/api/providers/${selectedProvider.id}/key`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ secret: keyInput }) });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "Unable to save provider key");
      setKeyInput("");
      setProviders((items) => items.map((item) => item.id === selectedProvider.id ? { ...item, configured: true, status: "attention" } : item));
      setToast(`${selectedProvider.name} key saved securely. Validating…`);
      await validateProvider(selectedProvider.id);
    } catch (error) {
      setToast(error instanceof Error ? error.message : "Unable to save provider key");
    } finally {
      setIsSavingKey(false);
    }
  }

  async function removeProviderKey(provider: Provider) {
    if (!window.confirm(`Remove the ${provider.name} key from TaskMesh?`)) return;
    try {
      const response = await apiFetch(`/api/providers/${provider.id}/key`, { method: "DELETE" });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "Unable to remove provider key");
      setProviders((items) => items.map((item) => item.id === provider.id ? { ...item, configured: false, models: 0, liveModels: [], status: "attention", remaining: null, unit: "not exposed" } : item));
      setToast(`${provider.name} key removed from TaskMesh.`);
      window.setTimeout(() => setToast(""), 3200);
    } catch (error) {
      setToast(error instanceof Error ? error.message : "Unable to remove provider key");
    }
  }

  const knownRemaining = providers.filter((provider) => provider.remaining !== null);
  const totalRemaining = useMemo(() => knownRemaining.length ? knownRemaining.reduce((sum, item) => sum + (item.remaining ?? 0), 0) : null, [knownRemaining]);
  const activeProviderCount = providers.filter((provider) => provider.configured).length;
  const liveModelCount = providers.reduce((sum, provider) => sum + provider.models, 0);
  const attentionProviders = providers.filter((provider) => provider.status === "attention");
  const selectedProvider = providers.find((provider) => provider.id === selectedProviderId) ?? providers[0];
  const promptEstimate = Math.max(1, Math.ceil(task.length / 4));
  const outputEstimate = 600;
  const bufferedEstimate = Math.ceil((promptEstimate + outputEstimate) * 1.25);
  const routeCapacity = providers.find((provider) => provider.id === "gemini")?.remaining ?? null;
  const selectedChatProvider = chatProviderId === "auto" ? undefined : providers.find((provider) => provider.id === chatProviderId);
  const chatModels = selectedChatProvider?.liveModels ?? [];
  const comparisonCandidates = useMemo(() => providers.flatMap((provider) => (provider.liveModels ?? []).map((model) => ({ value: `${provider.id}::${model.id}`, providerId: provider.id, providerName: provider.name, modelId: model.id, label: `${provider.name} · ${model.id}` }))), [providers]);

  useEffect(() => {
    if (comparisonCandidates.length && !comparisonCandidates.some((item) => item.value === comparisonModelA)) setComparisonModelA(comparisonCandidates[0].value);
    if (comparisonCandidates.length > 1 && (!comparisonCandidates.some((item) => item.value === comparisonModelB) || comparisonModelB === comparisonModelA)) setComparisonModelB(comparisonCandidates.find((item) => item.value !== comparisonModelA)?.value ?? comparisonCandidates[1].value);
  }, [comparisonCandidates, comparisonModelA, comparisonModelB]);

  function handleNav(label: string) {
    setActiveNav(label);
    const targetId = label === "Overview" ? "overview" : label === "Executions" ? "executions" : label === "Models" ? "models" : label === "API keys" ? "api-keys" : label === "Workspace access" ? "workspace-members" : label === "Usage" ? "usage" : "extensions";
    document.getElementById(targetId)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  useEffect(() => {
    if (!activeWorkspaceId) return;
    let cancelled = false;
    async function syncRegistry() {
      try {
        const usageResponse = await apiFetch("/api/usage/summary?days=30");
        if (usageResponse.ok && !cancelled) setUsageSummary(await usageResponse.json() as UsageSummary);
        if (!canReadProviders) return;
        const response = await apiFetch("/api/providers");
        const payload = await response.json() as { providers?: Array<Pick<Provider, "id" | "name" | "quota" | "quotaLabel" | "unit" | "keyUrl" | "configured" | "usage" | "retired" | "modelAvailability" | "classificationMode" | "catalogSource" | "pricingSource" | "classificationCheckedAt" | "classificationFreshUntil" | "classificationFresh" | "freePolicySummary">> };
        if (!payload.providers || cancelled) return;
        setProviders((current) => payload.providers!.map((remote) => {
          const existing = current.find((item) => item.id === remote.id) ?? current[0];
          return { ...existing, ...remote, status: remote.retired ? "retired" : "attention", unit: "not exposed", models: 0, remaining: null, used: remote.usage.tokens };
        }));
        await Promise.all(payload.providers.filter((provider) => provider.configured).map(async (provider) => {
          try {
            const modelsResponse = await apiFetch(`/api/providers/${provider.id}/models`);
            const modelsPayload = await modelsResponse.json() as { models?: Provider["liveModels"]; modelAvailability?: Provider["modelAvailability"]; freePolicySummary?: string; classificationCheckedAt?: string; classificationFreshUntil?: string | null; quotaHeaders?: Record<string, string | null>; error?: string };
            if (!modelsResponse.ok) throw new Error(modelsPayload.error ?? "Provider validation failed");
            const headers = modelsPayload.quotaHeaders ?? {};
            const parseQuotaHeader = (value: string | null | undefined) => value && /^\d+(?:\.\d+)?$/.test(value) ? Number(value) : null;
            const tokenRemaining = parseQuotaHeader(headers["x-ratelimit-remaining-tokens"]);
            const requestRemaining = parseQuotaHeader(headers["x-ratelimit-remaining-requests"]);
            const hasTokenQuota = tokenRemaining !== null;
            const hasRequestQuota = requestRemaining !== null;
            if (!cancelled) setProviders((current) => current.map((item) => item.id === provider.id ? { ...item, configured: true, status: modelsPayload.models?.length ? "healthy" : "attention", error: undefined, models: modelsPayload.models?.length ?? 0, liveModels: modelsPayload.models ?? [], modelAvailability: modelsPayload.modelAvailability ?? item.modelAvailability, freePolicySummary: modelsPayload.freePolicySummary ?? item.freePolicySummary, classificationCheckedAt: modelsPayload.classificationCheckedAt ?? item.classificationCheckedAt, classificationFreshUntil: modelsPayload.classificationFreshUntil ?? item.classificationFreshUntil, remaining: hasTokenQuota ? tokenRemaining : hasRequestQuota ? requestRemaining : null, unit: hasTokenQuota ? "tokens" : hasRequestQuota ? "requests" : "not exposed" } : item));
          } catch (error) {
            if (!cancelled) setProviders((current) => current.map((item) => item.id === provider.id ? { ...item, status: "attention", error: error instanceof Error ? error.message : "Provider sync failed", models: 0, remaining: null, unit: "not exposed" } : item));
          }
        }));
      } catch {
        if (!cancelled) setToast("Live provider data is unavailable.");
      }
    }
    syncRegistry();
    return () => { cancelled = true; };
  }, [activeWorkspaceId, canReadProviders]);

  async function syncGithub() {
    try {
      const response = await apiFetch("/api/github/status");
      const payload = await response.json() as GithubState;
      setGithub(payload);
      if (!githubRepo && payload.repositories[0]) setGithubRepo(payload.repositories[0].fullName);
    } catch { setGithub({ connected: false, user: null, repositories: [], error: "تعذر تحميل حالة GitHub." }); }
  }

  useEffect(() => { if (activeWorkspaceId && canAccessGithub) void syncGithub(); }, [activeWorkspaceId, canAccessGithub]);

  async function loadGithubFiles(repoFullName = githubRepo) {
    const repo = github.repositories.find(item => item.fullName === repoFullName);
    if (!repo) { setGithubFiles([]); return; }
    try {
      const response = await apiFetch(`/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/files?ref=${encodeURIComponent(repo.defaultBranch)}`);
      const payload = await response.json() as { files?: GithubFile[]; error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر تحميل قائمة الملفات");
      setGithubFiles(payload.files ?? []);
      setGithubPath(current => current === "__all__" || payload.files?.some(file => file.path === current) ? current : (payload.files?.[0]?.path ?? "__all__"));
      setGithubFile(""); setGithubSha("");
    } catch (error) { setGithubFiles([]); setToast(error instanceof Error ? error.message : "تعذر تحميل قائمة الملفات"); }
  }

  useEffect(() => { if (github.connected && githubRepo) void loadGithubFiles(githubRepo); }, [github.connected, githubRepo]);

  async function connectGithubAccount() {
    if (!githubToken.trim()) return;
    setGithubBusy(true);
    try {
      const response = await apiFetch("/api/github/connection", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: githubToken }) });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر ربط GitHub");
      setGithubToken("");
      await syncGithub();
      setToast("تم ربط GitHub وحفظ التوكن مشفرًا.");
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر ربط GitHub"); }
    finally { setGithubBusy(false); window.setTimeout(() => setToast(""), 3200); }
  }

  async function disconnectGithubAccount() {
    if (!window.confirm("إزالة اتصال GitHub من TaskMesh؟")) return;
    setGithubBusy(true);
    try { await apiFetch("/api/github/connection", { method: "DELETE" }); setGithub({ connected: false, user: null, repositories: [] }); setGithubRepo(""); setToast("تم فصل GitHub."); }
    catch { setToast("تعذر فصل GitHub."); }
    finally { setGithubBusy(false); }
  }

  function selectedGithubRepo() { return github.repositories.find(repo => repo.fullName === githubRepo); }
  async function readGithubSelectedFile(): Promise<string> {
    const repo = selectedGithubRepo();
    if (!repo || !githubPath) return "";
    setGithubBusy(true);
    try {
      const endpoint = githubPath === "__all__"
        ? `/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/context?ref=${encodeURIComponent(repo.defaultBranch)}`
        : `/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/file?path=${encodeURIComponent(githubPath)}&ref=${encodeURIComponent(repo.defaultBranch)}`;
      const response = await apiFetch(endpoint);
      const payload = await response.json() as { error?: string; content?: string; sha?: string; truncated?: boolean };
      if (!response.ok) throw new Error(payload.error ?? "تعذر قراءة الملف");
      const content = payload.content ?? "";
      setGithubFile(content); setGithubSha(payload.sha ?? ""); setToast(githubPath === "__all__" ? `تم تحميل سياق ${payload.truncated ? "الملفات ضمن الحد الآمن" : "كل الملفات النصية"} من GitHub.` : "تم تحميل الملف من GitHub.");
      return content;
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر قراءة الملف"); }
    finally { setGithubBusy(false); }
    return "";
  }

  async function commitGithubSelectedFile() {
    const repo = selectedGithubRepo();
    if (!repo || !githubPath.trim() || !githubCommitMessage.trim()) return;
    setGithubBusy(true);
    try {
      const response = await apiFetch(`/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/commit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: githubPath, content: githubFile, message: githubCommitMessage, branch: repo.defaultBranch, sha: githubSha || undefined }) });
      const payload = await response.json() as { error?: string; commitUrl?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر إنشاء commit");
      setToast(`تم إنشاء commit في ${repo.fullName}.`); if (payload.commitUrl) window.open(payload.commitUrl, "_blank", "noopener,noreferrer");
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر إنشاء commit"); }
    finally { setGithubBusy(false); }
  }

  async function createGithubPr() {
    const repo = selectedGithubRepo();
    if (!repo || !githubPrTitle.trim() || !githubPrHead.trim() || !githubPrBase.trim()) return;
    setGithubBusy(true);
    try {
      const response = await apiFetch(`/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/pulls`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: githubPrTitle, head: githubPrHead, base: githubPrBase }) });
      const payload = await response.json() as { error?: string; url?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر إنشاء Pull Request");
      setToast(`تم إنشاء Pull Request في ${repo.fullName}.`); if (payload.url) window.open(payload.url, "_blank", "noopener,noreferrer");
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر إنشاء Pull Request"); }
    finally { setGithubBusy(false); }
  }

  function applyAssistantToGithubFile(content: string) {
    const fenced = content.match(/```(?:[\w.+-]+)?\s*\n([\s\S]*?)```/);
    setGithubFile((fenced?.[1] ?? content).trim());
    setToast("تم نقل اقتراح Chat AI إلى محرر GitHub للمراجعة قبل الحفظ.");
    document.getElementById("extensions")?.scrollIntoView({ behavior: "smooth", block: "start" });
    window.setTimeout(() => setToast(""), 3200);
  }

  async function commitAssistantToGithub(content: string) {
    const repo = selectedGithubRepo();
    if (!repo || !githubPath || githubPath === "__all__") { setToast("اختر مستودعًا وملفًا واحدًا قبل رفع رد Chat AI."); return; }
    const extracted = content.match(/```(?:[\w.+-]+)?\s*\n([\s\S]*?)```/)?.[1]?.trim() ?? content.trim();
    if (!extracted) { setToast("لا يوجد محتوى صالح لرفعه."); return; }
    const confirmed = window.confirm(`سيتم رفع رد Chat AI إلى ${repo.fullName}/${githubPath} على فرع ${repo.defaultBranch} وإنشاء commit. هل تريد المتابعة؟`);
    if (!confirmed) return;
    setGithubBusy(true);
    try {
      const response = await apiFetch(`/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/commit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: githubPath, content: extracted, message: githubCommitMessage || `Update ${githubPath} from TaskMesh`, branch: repo.defaultBranch, sha: githubSha || undefined }),
      });
      const payload = await response.json() as { error?: string; commitUrl?: string; fileSha?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر رفع رد Chat AI إلى GitHub");
      setGithubFile(extracted);
      if (payload.fileSha) setGithubSha(payload.fileSha);
      setToast("تم رفع رد Chat AI وإنشاء commit بنجاح.");
      if (payload.commitUrl) window.open(payload.commitUrl, "_blank", "noopener,noreferrer");
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر رفع رد Chat AI إلى GitHub"); }
    finally { setGithubBusy(false); }
  }

  async function addChatFiles(files: FileList | null) {
    if (!files?.length) return;
    const selected = Array.from(files).slice(0, 20);
    try {
      const additions = await Promise.all(selected.map(async (file) => {
        if (file.size > 200_000 || /(^|\/)(\.env(?:\..*)?|.*\.(?:pem|key|p12|pfx|crt|cer|der|jks))$/i.test(file.name)) throw new Error(`الملف غير مسموح أو يتجاوز 200 KB: ${file.name}`);
        const content = await file.text();
        return { id: `${file.name}-${file.lastModified}-${file.size}`, name: file.name, content, size: file.size };
      }));
      setChatAttachments(current => {
        const combined = [...current.filter(existing => !additions.some(file => file.id === existing.id)), ...additions].slice(0, 20);
        if (combined.reduce((total, file) => total + file.size, 0) > MAX_CHAT_ATTACHMENT_BYTES) return current;
        return combined;
      });
      setToast(`تم إرفاق ${additions.length} ملفات بسياق Chat.`);
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر قراءة الملفات"); }
    finally { if (chatFileInputRef.current) chatFileInputRef.current.value = ""; }
  }

  async function commitAssistantFiles(content: string) {
    const repo = selectedGithubRepo();
    const files = extractAssistantFiles(content);
    if (!repo || files.length < 2) { setToast("يجب أن يحتوي رد AI على ملفين بصيغة path=... قبل الرفع الجماعي."); return; }
    const confirmed = window.confirm(`سيتم رفع ${files.length} ملفات إلى ${repo.fullName} في commit واحد على فرع ${repo.defaultBranch}. هل تريد المتابعة؟`);
    if (!confirmed) return;
    setGithubBusy(true);
    try {
      const response = await apiFetch(`/api/github/repos/${encodeURIComponent(repo.owner)}/${encodeURIComponent(repo.name)}/commit-many`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ files, message: githubCommitMessage || `Update ${files.length} files from TaskMesh`, branch: repo.defaultBranch }),
      });
      const payload = await response.json() as { error?: string; commitUrl?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر رفع الملفات إلى GitHub");
      setToast(`تم رفع ${files.length} ملفات وإنشاء commit واحد بنجاح.`);
      if (payload.commitUrl) window.open(payload.commitUrl, "_blank", "noopener,noreferrer");
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر رفع الملفات إلى GitHub"); }
    finally { setGithubBusy(false); }
  }

  async function validateProvider(providerId = selectedProviderId) {
    const providerToValidate = providers.find((provider) => provider.id === providerId);
    if (!providerToValidate) return;
    setSelectedProviderId(providerId);
    setIsValidating(true);
    try {
      const response = await apiFetch(`/api/providers/${providerToValidate.id}/validate`, { method: "POST" });
      const payload = await response.json() as { models?: Provider["liveModels"]; error?: string };
      if (!response.ok) throw new Error(payload.error ?? "Provider validation failed");
      setProviders((items) => items.map((item) => item.id === providerToValidate.id ? { ...item, configured: true, models: payload.models?.length ?? 0, liveModels: payload.models ?? [], status: payload.models?.length ? "healthy" : "attention" } : item));
      setShowKeyForm(false);
      setToast(`${providerToValidate.name}: ${payload.models?.length ?? 0} نماذج مجانية مؤكدة من الكتالوج الحالي.`);
    } catch (error) {
      setToast(error instanceof Error ? error.message : "Provider validation failed.");
    } finally {
      setIsValidating(false);
      window.setTimeout(() => setToast(""), 3200);
    }
  }

  function syncBranchContinuations(messages: ChatMessage[]) {
    return messages.map((item, index) => {
      if (item.role !== "user" || !item.branches?.length) return item;
      const selected = Math.min(Math.max(item.activeBranch ?? 0, 0), item.branches.length - 1);
      const branches = item.branches.map((branch, branchIndex) => branchIndex === selected ? { ...branch, continuation: messages.slice(index + 1) } : branch);
      return { ...item, activeBranch: selected, branches };
    });
  }

  function beginMessageEdit(message: ChatMessage) {
    setEditingMessageId(message.id);
    setEditDraft(message.content);
  }

  function saveMessageEdit(messageId: string) {
    const content = editDraft.trim();
    if (!content || isChatRunning) return;
    const current = syncBranchContinuations(chatMessages);
    const index = current.findIndex((item) => item.id === messageId && item.role === "user");
    if (index < 0) return;
    const target = current[index];
    const branches = target.branches?.map((branch) => ({ ...branch, continuation: [...branch.continuation] })) ?? [{ content: target.content, continuation: current.slice(index + 1) }];
    if (target.branches?.length) {
      const active = Math.min(Math.max(target.activeBranch ?? 0, 0), branches.length - 1);
      branches[active] = { ...branches[active], continuation: current.slice(index + 1) };
    }
    branches.push({ content, continuation: [] });
    const updatedMessage: ChatMessage = { ...target, content, branches, activeBranch: branches.length - 1, status: undefined };
    const branchedTranscript = [...current.slice(0, index), updatedMessage];
    setChatMessages(branchedTranscript);
    setEditingMessageId(null);
    setEditDraft("");
    setChatInput("");
    void sendChat(content, messageId, branchedTranscript);
  }

  function selectChatBranch(messageIndex: number, branchIndex: number) {
    const current = syncBranchContinuations(chatMessages);
    const message = current[messageIndex];
    if (!message?.branches || branchIndex < 0 || branchIndex >= message.branches.length) return;
    const branch = message.branches[branchIndex];
    const selectedMessage = { ...message, content: branch.content, activeBranch: branchIndex };
    setChatMessages([...current.slice(0, messageIndex), selectedMessage, ...branch.continuation]);
    setEditingMessageId(null);
  }

  function updateChatInput(value: string) {
    setChatInput(value);
    const match = value.match(/(?:^|\n)\/([\p{L}\p{N}_-]*)$/u);
    setSlashMenuOpen(Boolean(match));
    setSlashQuery(match?.[1] ?? "");
  }

  function insertPromptTemplate(templateId: string) {
    const template = promptTemplates.find((item) => item.id === templateId);
    if (!template) return;
    const nextValue = chatInput.replace(/(?:^|\n)\/[\p{L}\p{N}_-]*$/u, (match) => `${match.startsWith("\n") ? "\n" : ""}${template.content}`);
    setChatInput(nextValue);
    setSlashMenuOpen(false);
    setSlashQuery("");
    requestAnimationFrame(() => {
      const textarea = chatTextareaRef.current;
      const placeholderStart = nextValue.indexOf("[CONTEXT]");
      if (!textarea) return;
      textarea.focus();
      if (placeholderStart >= 0) textarea.setSelectionRange(placeholderStart, placeholderStart + "[CONTEXT]".length);
      else textarea.setSelectionRange(nextValue.length, nextValue.length);
    });
  }

  async function sendChat(messageOverride?: string, existingUserId?: string, transcript = chatMessages) {
    const message = (messageOverride ?? chatInput).trim();
    if (!message || isChatRunning) return;
    const selectedComparisons = comparisonMode
      ? [comparisonModelA, comparisonModelB].map((value) => comparisonCandidates.find((candidate) => candidate.value === value)).filter((item): item is (typeof comparisonCandidates)[number] => Boolean(item))
      : [];
    if (comparisonMode && selectedComparisons.length !== 2) {
      setToast("اختر نموذجين متاحين ومختلفين قبل المقارنة.");
      return;
    }
    let githubContentForChat = githubFile;
    if (github.connected && githubRepo && githubPath && !githubContentForChat) {
      githubContentForChat = await readGithubSelectedFile();
    }
    const userId = `user-${Date.now()}`;
    const assistantId = `assistant-${Date.now()}`;
    const existingIndex = existingUserId ? transcript.findIndex((item) => item.id === existingUserId) : -1;
    const contextTranscript = existingIndex >= 0 ? transcript.slice(0, existingIndex) : transcript;
    const conversationContext = contextTranscript
      .filter((item) => item.status !== "loading")
      .slice(-8)
      .map((item) => `${item.role === "user" ? "User" : "Assistant"}: ${item.content}`)
      .join("\n\n");
    const multiFileOutputInstruction = `\n\nMULTI-FILE EDIT OUTPUT CONTRACT:\nWhen editing one or more files, return every edited file completely (not a diff or patch). Use one separate block per file and include its exact repository path. Preferred format: \`\`\`tsx path=src/App.tsx\ncomplete file content\n\`\`\`. Also accepted: a preceding File: or Path: label, a Markdown filename heading, <file path="...">...</file>, or JSON {"files":[{"path":"...","content":"..."}]}. Never combine files in one block, never omit the path, and never return only a unified diff if the user wants to commit the changes.`;
    const uploadedFilesContext = chatAttachments.length
      ? `\n\nFiles uploaded with this request:\n${chatAttachments.map(file => `\n===== ${file.name} =====\n${file.content}`).join("")}${multiFileOutputInstruction}`
      : "";
    const githubContext = github.connected
      ? `\n\nGitHub is connected as @${github.user?.login ?? "user"}. The user can read files, review edits, create commits, and open pull requests. Current repository: ${githubRepo || "none selected"}. Current selection: ${githubPath === "__all__" ? "all safe text files (bounded context)" : githubPath || "none selected"}.${githubContentForChat ? `\nCurrent GitHub content loaded for analysis:\n${githubContentForChat}` : "\nNo GitHub file content is currently loaded; ask the user to choose a file or load the repository context."}${multiFileOutputInstruction}`
      : "\n\nGitHub is not connected. Do not claim that you can read or modify the user's repositories.";
    const controller = new AbortController();
    chatAbortRef.current = controller;
    setTask(message);
    setChatInput("");
    const comparisonResults: ChatComparisonResult[] = selectedComparisons.map((item) => ({ providerId: item.providerId, provider: item.providerName, model: item.modelId, content: "", status: "loading" }));
    const assistantPlaceholder: ChatMessage = comparisonMode
      ? { id: assistantId, role: "assistant", content: "", comparisonResults, status: "loading" }
      : { id: assistantId, role: "assistant", content: "جارٍ اختيار نموذج مجاني مؤكد وفق التفضيل…", status: "loading" };
    const requestTranscript = existingUserId ? transcript : [...transcript, { id: userId, role: "user" as const, content: message }];
    setChatMessages(syncBranchContinuations([...requestTranscript, assistantPlaceholder]));
    setIsChatRunning(true);
    const requestTargets = comparisonMode
      ? selectedComparisons.map((item) => ({ providerId: item.providerId, model: item.modelId }))
      : [{ providerId: chatProviderId === "auto" ? undefined : chatProviderId, model: chatModel === "auto" ? undefined : chatModel }];
    const sendToModel = async (target: { providerId?: string; model?: string }, resultIndex: number) => {
      try {
        const response = await apiFetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: controller.signal,
          body: JSON.stringify({ message, providerId: target.providerId, model: target.model, priority: chatPriority, taskTypeOverride: taskTypeOverride === "auto" ? undefined : taskTypeOverride, context: `${conversationContext}${githubContext}${uploadedFilesContext}` }),
        });
        const result = await response.json() as { output?: string; actualTokens?: number; error?: string; model?: string; provider?: string; providerId?: string; switched?: boolean; selectionReason?: string; attempts?: Array<{ providerId: string; model: string; error: string }>; priority?: RoutingPriority; taskType?: TaskType; taskConfidence?: number; taskClassificationReason?: string; taskTypeOverridden?: boolean };
        if (!response.ok) throw new Error(result.error ?? "فشل طلب المحادثة");
        const output = result.output?.trim() || "لم يُرجع المزود نصًا.";
        setChatMessages((items) => syncBranchContinuations(items.map((item) => {
          if (item.id !== assistantId) return item;
          if (comparisonMode) {
            const results = item.comparisonResults?.map((entry, index) => index === resultIndex ? { ...entry, providerId: result.providerId ?? entry.providerId, provider: result.provider ?? entry.provider, model: result.model ?? entry.model, content: output, actualTokens: result.actualTokens, status: undefined, error: undefined } : entry) ?? [];
            return { ...item, comparisonResults: results, status: results.every((entry) => entry.status !== "loading") ? undefined : "loading" };
          }
          return { ...item, content: output, provider: result.provider, model: result.model, selectionReason: result.selectionReason, switched: result.switched, attempts: result.attempts, actualTokens: result.actualTokens, taskType: result.taskType, taskConfidence: result.taskConfidence, taskClassificationReason: result.taskClassificationReason, taskTypeOverridden: result.taskTypeOverridden, status: undefined };
        })));
        setProviders((items) => items.map((provider) => provider.id === (result.providerId ?? target.providerId ?? "") ? { ...provider, used: provider.used + (result.actualTokens ?? 0), usage: { ...provider.usage, requests: provider.usage.requests + 1, tokens: provider.usage.tokens + (result.actualTokens ?? 0) } } : provider));
        const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
        const classificationLog = `${result.taskType ?? "general"} · ثقة ${Math.round((result.taskConfidence ?? 0) * 100)}% · أولوية ${result.priority ?? "balanced"} · ${result.taskClassificationReason ?? "تصنيف افتراضي"}`;
        const label = comparisonMode ? "MODEL COMPARISON COMPLETED" : "CHAT COMPLETED";
        setLogs((items) => [{ time: now, tone: "mint", label, detail: `${result.provider ?? target.providerId ?? "free provider"}/${result.model ?? target.model ?? "free model"} · ${result.actualTokens ?? 0} tokens · ${classificationLog}` }, ...items]);
      } catch (error) {
        const stopped = error instanceof DOMException && error.name === "AbortError";
        const messageText = stopped ? "تم إيقاف الطلب." : error instanceof Error ? error.message : "فشل طلب المزود";
        setChatMessages((items) => syncBranchContinuations(items.map((item) => {
          if (item.id !== assistantId) return item;
          if (comparisonMode) {
            const results = item.comparisonResults?.map((entry, index) => index === resultIndex ? { ...entry, content: messageText, status: "error" as const, error: messageText } : entry) ?? [];
            return { ...item, comparisonResults: results, status: results.every((entry) => entry.status !== "loading") ? undefined : "loading" };
          }
          return { ...item, content: messageText, status: "error" };
        })));
        if (!stopped) setLogs((items) => [{ time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }), tone: "amber", label: "CHAT PAUSED", detail: messageText.slice(0, 96) }, ...items]);
        return { error: messageText };
      }
      return { error: "" };
    };

    try {
      const outcomes = await Promise.all(requestTargets.map((target, index) => sendToModel(target, index)));
      const hasErrors = outcomes.some((outcome) => outcome.error);
      const aborted = controller.signal.aborted;
      setToast(aborted ? "تم إيقاف المحادثة." : hasErrors ? "انتهى الطلب مع تعذر إكمال أحد الردود؛ تحقق من كل عمود." : comparisonMode ? "اكتملت المقارنة المتوازية بين النموذجين." : "اكتملت إجابة Chat AI عبر مزود مجاني.");
      setChatAttachments([]);
    } finally {
      chatAbortRef.current = null;
      setIsChatRunning(false);
      window.setTimeout(() => setToast(""), 3200);
    }
  }

  function createNewChat() {
    if (isChatRunning) stopChat();
    const session = newChatSession();
    setChatSessions((sessions) => [...sessions, session]);
    setActiveChatId(session.id);
    setChatMessages(session.messages);
    setChatInput("");
  }

  function openChat(session: ChatSession) {
    if (isChatRunning) stopChat();
    setActiveChatId(session.id);
    setChatMessages(session.messages.length ? session.messages : initialChatMessages);
    setChatInput("");
  }

  function toggleChatPin(sessionId: string) {
    setChatSessions((sessions) => sessions.map((session) => {
      if (session.id !== sessionId) return session;
      const updated = { ...session, pinned: !session.pinned, updatedAt: new Date().toISOString() };
      void saveChatSession(updated); return updated;
    }));
  }

  function renameChat(session: ChatSession) {
    const title = window.prompt("اسم المحادثة", session.title)?.trim();
    if (!title) return;
    const updated = { ...session, title, updatedAt: new Date().toISOString() };
    setChatSessions((sessions) => sessions.map((item) => item.id === session.id ? updated : item));
    void saveChatSession(updated);
  }

  async function deleteChat(session: ChatSession) {
    if (!canWriteConversations) { setToast("صلاحية تعديل المحادثات غير متاحة لدورك."); return; }
    if (!window.confirm(`حذف المحادثة «${session.title}»؟`)) return;
    try {
      const response = await apiFetch(`/api/chat/sessions/${encodeURIComponent(session.id)}`, { method: "DELETE" });
      const payload = await response.json() as { error?: string };
      if (!response.ok) throw new Error(payload.error ?? "تعذر حذف المحادثة.");
      const remaining = chatSessions.filter((item) => item.id !== session.id);
      const next = remaining.length ? remaining : [newChatSession()];
      setChatSessions(next);
      if (activeChatId === session.id) {
        setActiveChatId(next[0].id);
        setChatMessages(next[0].messages);
        setChatInput("");
      }
    } catch (error) { setToast(error instanceof Error ? error.message : "تعذر حذف المحادثة."); }
  }

  function stopChat() {
    chatAbortRef.current?.abort();
  }

  function clearChat() {
    if (isChatRunning) stopChat();
    setChatMessages(initialChatMessages);
    setChatInput("");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup"><div className="brand-mark"><span></span><span></span></div><div><strong>TaskMesh</strong><small>ORCHESTRATOR</small></div></div>
        <div className="workspace-switch"><div className="workspace-dot">{activeWorkspace?.name.slice(0, 1).toUpperCase() ?? "W"}</div><div className="workspace-switch-copy"><small>WORKSPACE</small><select className="workspace-selector" value={activeWorkspaceId} onChange={(event) => setActiveWorkspaceId(event.target.value)} aria-label="اختر مساحة العمل">{workspaces.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}</select></div><ChevronRight size={15} /></div>
        <div className="nav-section"><span className="eyebrow">CONTROL PLANE</span>
          {[{icon: LayoutDashboard, label: "Overview"}, {icon: Users, label: "Workspace access"}, {icon: Activity, label: "Usage"}, {icon: Route, label: "Executions"}, {icon: Layers3, label: "Models"}, {icon: KeyRound, label: "API keys"}, {icon: Puzzle, label: "Extensions"}].filter(({ label }) => canReadProviders || !["Models", "API keys", "Extensions"].includes(label)).map(({ icon: Icon, label }) => <button key={label} className={`nav-item ${activeNav === label ? "active" : ""}`} onClick={() => handleNav(label)}><Icon size={17} /><span>{label}</span>{label === "Executions" && canRunExecution && <b>{logs.length.toString().padStart(2, "0")}</b>}</button>)}
        </div>
        <div className="nav-section secondary"><span className="eyebrow">SYSTEM</span>
          {[{icon: Settings2, label: "Routing rules"}, {icon: ShieldCheck, label: "Security"}].map(({ icon: Icon, label }) => <button key={label} className="nav-item" onClick={() => setToast(`${label} controls are available in the next setup step.`)}><Icon size={17} /><span>{label}</span></button>)}
        </div>
        <div className="sidebar-bottom"><div className="health-row"><span className="live-dot"></span><span>All systems nominal</span><span className="mono">99.98%</span></div><div className="user-card"><div className="avatar">{userName.slice(0, 2).toUpperCase()}</div><div className="user-card-copy"><strong>{userName}</strong><small>{userEmail}</small></div><button className="logout-button" title="تسجيل الخروج" onClick={onLogout}><LogOut size={15} /></button></div></div>
      </aside>

      <main className="main-content">
        <header className="topbar"><div className="mobile-brand"><Menu size={20} /><strong>TaskMesh</strong></div><div className="crumbs"><span>Workspace</span><ChevronRight size={13} /><strong>{activeNav}</strong></div><div className="top-actions"><button className="icon-button"><Search size={17} /></button><button className="help-button"><CircleHelp size={16} /> Help</button><div className="online-pill"><span className="live-dot"></span> Live</div></div></header>

        <div className="content-wrap" id="overview">
          <section className="hero-row"><div><div className="eyebrow accent"><span className="live-dot"></span> EXECUTION CONSOLE / 04 DEC 2026</div><h1>Route work around limits.</h1><p className="hero-subtitle">A transparent control plane for orchestrating free-tier AI capacity across providers.</p></div><button className="outline-button" onClick={() => setShowKeyForm(true)} disabled={!canManageWorkspace}><Plus size={16} /> Add provider</button></section>

          <section className="workspace-management panel" id="workspace-members">
            <div className="panel-head"><div><span className="eyebrow">WORKSPACE ACCESS</span><h2><Users size={17} /> {activeWorkspace?.name ?? "إدارة مساحة العمل"}</h2></div><span className={`workspace-role-badge ${activeWorkspace ? `role-${activeWorkspace.role}` : ""}`}>{activeWorkspace ? roleLabel(activeWorkspace.role) : "جارٍ التحميل"}</span></div>
            <p className="panel-copy">المساحة الحالية: {activeWorkspace?.name ?? "—"} · دورك: {activeWorkspace ? roleLabel(activeWorkspace.role) : "—"}. المحادثات والاستخدام مفصولان حسب حسابك والمساحة المحددة.</p>
            <div className="workspace-create-row"><input className="key-secret-input" value={workspaceName} onChange={(event) => setWorkspaceName(event.target.value)} placeholder="اسم مساحة جديدة" aria-label="اسم مساحة العمل الجديدة" /><button className="outline-button" onClick={() => void createWorkspaceFromForm()} disabled={workspaceBusy || !workspaceName.trim()}><Plus size={13} /> إنشاء Workspace</button><button className="text-button" onClick={() => void refreshMembers()} disabled={!activeWorkspaceId || workspaceBusy}><RefreshCw size={13} /> تحديث الأعضاء</button></div>
            {workspaceError && <div className="workspace-error" role="alert">{workspaceError}</div>}
            <div className="workspace-members-head"><strong><Users size={14} /> الأعضاء والأدوار ({workspaceMembers.length})</strong>{canManageWorkspace && <span>المالك/المسؤول يدير الأعضاء</span>}</div>
            <div className="workspace-members-list">{workspaceMembers.map((member) => <div className="workspace-member-row" key={member.openId}><div><strong>{member.name || member.openId}</strong><small>{member.email || member.openId}</small></div><span className={`workspace-role-badge role-${member.role}`}>{roleLabel(member.role)}</span>{canManageWorkspace && member.role !== "owner" && (activeWorkspace?.role === "owner" || member.role !== "admin") && <div className="workspace-member-actions"><select value={member.role} onChange={(event) => void changeMemberRole(member, event.target.value as WorkspaceRole)} aria-label={`تغيير دور ${member.name || member.openId}`}><option value="admin" disabled={activeWorkspace?.role !== "owner"}>مسؤول</option><option value="member">عضو</option><option value="viewer">مشاهد</option></select><button className="danger-action" onClick={() => void removeMember(member)}>إزالة</button></div>}</div>)}{activeWorkspaceId && !workspaceMembers.length && <p className="panel-copy">لا يوجد أعضاء لعرضهم أو تعذر تحميل القائمة.</p>}</div>
            {canManageWorkspace && <div className="workspace-invite-row"><UserPlus size={16} /><input className="key-secret-input" value={inviteOpenId} onChange={(event) => setInviteOpenId(event.target.value)} placeholder="openId لحساب Manus مسجل" aria-label="openId العضو المدعو" /><select value={inviteRole} onChange={(event) => setInviteRole(event.target.value as Exclude<WorkspaceRole, "owner">)}><option value="member">عضو</option><option value="viewer">مشاهد</option><option value="admin" disabled={activeWorkspace?.role !== "owner"}>مسؤول</option></select><button className="run-button" onClick={() => void inviteMember()} disabled={workspaceBusy || !inviteOpenId.trim()}>دعوة عضو</button><small>يجب أن يكون الحساب مسجلًا في TaskMesh.</small></div>}
            {!canManageWorkspace && activeWorkspace && <p className="panel-copy">لديك صلاحية {roleLabel(activeWorkspace.role)} فقط؛ إدارة الدعوات والأدوار متاحة للمالك أو المسؤول.</p>}
          </section>

          {canReadProviders && <section className="metric-grid"><div className="metric-card"><div className="metric-label"><span>ACTIVE PROVIDERS</span><Database size={15} /></div><div className="metric-value">{activeProviderCount}<span>/ {providers.length}</span></div><div className="metric-foot"><span className="positive"><ShieldCheck size={13} /> secret status</span><span>live</span></div></div><div className="metric-card"><div className="metric-label"><span>FREE MODELS</span><Cpu size={15} /></div><div className="metric-value">{liveModelCount}<span> discovered</span></div><div className="metric-foot"><span className="positive"><ShieldCheck size={13} /> provider APIs</span><span>live registry</span></div></div><div className="metric-card"><div className="metric-label"><span>CAPACITY REMAINING</span><Activity size={15} /></div><div className="metric-value">{totalRemaining === null ? "—" : totalRemaining}<span>{totalRemaining === null ? " not exposed" : " observed"}</span></div><div className="metric-foot"><span className="positive"><Radio size={13} /> headers</span><span>{totalRemaining === null ? "not returned" : "live"}</span></div></div><div className="metric-card warning-card"><div className="metric-label"><span>ROUTING ALERTS</span><AlertTriangle size={15} /></div><div className="metric-value">{attentionProviders.length}<span> attention</span></div><div className="metric-foot"><span className="warning"><ArrowDownRight size={13} /> {attentionProviders[0]?.name ?? "None"}</span><span>live status</span></div></div></section>}

          {canReadProviders && <section className="key-management panel" id="api-keys"><div className="panel-head"><div><span className="eyebrow">SECURE CREDENTIALS</span><h2>API keys</h2></div><LockKeyhole size={17} /></div><p className="panel-copy">Keys are encrypted on the server with AES-256-GCM. They never return to the browser after saving.</p><div className="key-table">{providers.map((provider) => <div className="key-row" key={provider.id}><div className="key-provider"><span className="provider-mark small-mark" style={{ color: provider.color, borderColor: `${provider.color}44`, background: `${provider.color}12` }}>{provider.mark}</span><div><strong>{provider.name}</strong><small>{provider.configured ? "Encrypted key configured" : "No key configured"}</small></div></div><span className={`key-state ${provider.configured ? "configured" : "missing"}`}>{provider.configured ? "Configured" : "Missing"}</span><div className="key-actions">{canManageWorkspace && <><button onClick={() => openKeyManager(provider.id)} disabled={provider.retired}>{provider.retired ? "Retired" : provider.configured ? "Change" : "Add"}</button><button onClick={() => validateProvider(provider.id)} disabled={isValidating || provider.retired}>Validate</button><button className="danger-action" onClick={() => removeProviderKey(provider)} disabled={!provider.configured}>Remove</button></>}</div></div>)}</div></section>}

          {canReadProviders && <>
          <section className="section-heading"><div><span className="eyebrow">CAPACITY MAP</span><h2>Provider health</h2></div><button className="text-button" onClick={() => window.location.reload()}><RefreshCw size={14} /> Sync live registry</button></section>
          <section className="provider-grid" id="models">{providers.map((provider) => <article className="provider-card" key={provider.id}><div className="provider-top"><div className="provider-id"><div className="provider-mark" style={{ color: provider.color, borderColor: `${provider.color}44`, background: `${provider.color}12` }}>{provider.mark}</div><div><strong>{provider.name}</strong><span><span className={`health-dot ${provider.status}`}></span>{provider.retired ? "متقاعد" : provider.configured ? (provider.status === "healthy" ? "متصل" : "يحتاج مراجعة") : "المفتاح مطلوب"}</span></div></div>{canManageWorkspace && <button className="kebab" onClick={() => { setSelectedProviderId(provider.id); setShowKeyForm(true); }}>•••</button>}</div><div className="quota-row"><span>{provider.quotaLabel}</span><span className="mono">{provider.remaining === null ? "Not exposed" : `${provider.remaining.toLocaleString()} ${provider.unit}`}</span></div><div className="quota-track"><span style={{ width: provider.remaining === null ? "0%" : "100%", background: provider.remaining === null ? "#31434d" : provider.color }}></span></div><div className="provider-foot"><span><Layers3 size={13} /> {provider.models ? `${provider.models} نماذج مجانية مؤكدة` : provider.retired ? "المزوّد متقاعد" : "لا توجد نماذج مجانية مؤكدة"}</span><span className="quota-tag">{provider.remaining === null ? "الحصة غير مكشوفة" : "حصة مرصودة"}</span></div><div className="provider-usage"><span>الاستخدام المحلي: {provider.usage.requests} طلب · {provider.usage.tokens} tokens</span></div><div className="provider-policy"><small className={provider.classificationFresh === false ? "stale" : "fresh"}>مصدر التصنيف · {provider.classificationCheckedAt === "live" ? "بيانات مباشرة" : provider.classificationCheckedAt ?? "—"} · {provider.classificationFresh === false ? "مراجعة منتهية" : "مراجعة سارية"}</small><p>{provider.freePolicySummary ?? "لا توجد سياسة مجانية مؤكدة لهذا المزوّد."}</p>{provider.catalogSource && <a href={provider.catalogSource} target="_blank" rel="noreferrer">فتح كتالوج المزوّد <ArrowUpRight size={11} /></a>}{provider.pricingSource && <a href={provider.pricingSource} target="_blank" rel="noreferrer">فتح مصدر سياسة السعر <ArrowUpRight size={11} /></a>}</div>{!provider.retired && <a className="provider-key-link" href={provider.keyUrl} target="_blank" rel="noreferrer">إعداد مفتاح API <ArrowUpRight size={11} /></a>}</article>)}</section>
          </>}
          <section className="panel" id="usage"><div className="panel-head"><div><span className="eyebrow">USAGE & COST</span><h2>الاستخدام والتكلفة</h2></div><Activity size={17} /></div><p className="panel-copy">سجل الاستخدام المحلي لآخر {usageSummary?.days ?? 30} يومًا، وهو مرتبط بحسابك فقط. الحصص المرصودة من headers وليست رصيدًا محاسبيًا.</p><div className="metric-grid"><div className="metric-card"><div className="metric-label"><span>REQUESTS / 30D</span></div><div className="metric-value">{usageSummary?.total.requests ?? 0}</div></div><div className="metric-card"><div className="metric-label"><span>TOKENS / 30D</span></div><div className="metric-value">{(usageSummary?.total.tokens ?? 0).toLocaleString()}</div></div><div className="metric-card warning-card"><div className="metric-label"><span>COST</span></div><div className="metric-value">—</div><div className="metric-foot"><span className="warning">غير متاحة</span><span>لا توجد أسعار موثوقة</span></div></div></div><div className="key-table">{(usageSummary?.byProvider ?? []).map((item) => <div className="key-row" key={item.providerId}><div className="key-provider"><strong>{providers.find((provider) => provider.id === item.providerId)?.name ?? item.providerId}</strong><small>{item.requests} طلب · {item.tokens.toLocaleString()} tokens</small></div><span className="key-state configured">آخر 30 يومًا</span></div>)}{usageSummary?.timeseries.length === 0 && <p className="panel-copy">لا توجد أحداث استخدام مسجلة بعد.</p>}</div><p className="panel-copy">{usageSummary?.pricing.message ?? "جاري تحميل بيانات الاستخدام…"}</p></section>

          {activeWorkspace?.role === "viewer" && <section className="panel viewer-chat-panel"><div className="panel-head"><div><span className="eyebrow">READ ONLY</span><h2>محتوى المحادثة</h2></div><span className="workspace-role-badge role-viewer">مشاهدة فقط</span></div><div className="chat-thread" aria-live="polite">{chatMessages.map((message) => <div className={`chat-message ${message.role}`} key={message.id}><div className="chat-avatar">{message.role === "assistant" ? <Bot size={15} /> : "CS"}</div><div className="chat-bubble-wrap"><div className="chat-bubble" dir="auto">{message.content}</div>{message.role === "assistant" && (message.provider || message.model) && <div className="chat-route"><Sparkles size={11} /> {message.provider} · {message.model}</div>}</div></div>)}</div></section>}
          <section className="chat-history-panel panel" id="chat-history"><div className="panel-head"><div><span className="eyebrow">CONVERSATION ARCHIVE</span><h2>Chat history</h2></div>{canWriteConversations && <button className="run-button history-new" onClick={createNewChat}><Plus size={13} /> شات جديد</button>}</div><p className="panel-copy">المحادثات محفوظة في قاعدة البيانات ويمكنك الرجوع إليها أو تثبيتها أو إعادة تسميتها.</p><div className="chat-history-list">{[...chatSessions].sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.updatedAt.localeCompare(a.updatedAt)).map((session) => <div className={`chat-history-row ${session.id === activeChatId ? "active" : ""}`} key={session.id}><button className="chat-history-open" onClick={() => openChat(session)}><span className="chat-history-title">{session.pinned && <Pin size={12} fill="currentColor" />}{session.title}</span><small>{session.messages.filter((message) => message.role === "user").length} رسائل · {new Date(session.updatedAt).toLocaleDateString("ar-EG")}</small></button>{canWriteConversations && <div className="chat-history-actions"><button title={session.pinned ? "إلغاء التثبيت" : "تثبيت"} onClick={() => toggleChatPin(session.id)}><Pin size={13} fill={session.pinned ? "currentColor" : "none"} /></button><button title="تغيير الاسم" onClick={() => renameChat(session)}><Pencil size={13} /></button><button title="حذف" className="history-delete" onClick={() => deleteChat(session)}><Trash2 size={13} /></button></div>}</div>)}</div></section>

          {canRunExecution && <section className="workspace-grid" id="executions">
            <div className="orchestration-panel panel">
              <div className="panel-head">
                <div><span className="eyebrow">CHAT AI / FREE ROUTING</span><h2>Chat AI · محادثة ذكية</h2></div>
                <div className="chat-head-actions"><label className="comparison-toggle" dir="rtl"><input type="checkbox" checked={comparisonMode} onChange={(event) => setComparisonMode(event.target.checked)} disabled={isChatRunning} /><span>مقارنة نموذجين</span></label><span className="running-chip"><span className="live-dot"></span>{isChatRunning ? "جارٍ التنفيذ" : "جاهز"}</span></div>
              </div>
              <div className={`chat-toolbar ${comparisonMode ? "comparison-toolbar" : ""}`}>
                <label><span>المزود</span><select value={chatProviderId} onChange={(event) => { setChatProviderId(event.target.value); setChatModel("auto"); }} disabled={comparisonMode}><option value="auto">تلقائي · أفضل مسار مجاني</option>{providers.filter((provider) => provider.configured).map((provider) => <option key={provider.id} value={provider.id}>{provider.name}</option>)}</select></label>
                <label><span>النموذج</span><select value={chatModel} onChange={(event) => setChatModel(event.target.value)} disabled={comparisonMode || (chatProviderId !== "auto" && !chatModels.length)}><option value="auto">تلقائي · نموذج مجاني مؤكد</option>{chatModels.map((model) => <option key={model.id} value={model.id}>{model.id}{model.qualityRank ? ` · جودة ${model.qualityRank}/5` : ""}{model.speedRank ? ` · سرعة ${model.speedRank}/5` : ""}</option>)}</select></label><label><span>أولوية التوجيه</span><select value={chatPriority} onChange={(event) => setChatPriority(event.target.value as TaskPrioritySelection)}><option value="auto">تلقائي حسب نوع المهمة</option><option value="balanced">متوازن يدويًا</option><option value="quality">الجودة يدويًا</option><option value="speed">السرعة يدويًا</option><option value="quota">الحصة يدويًا</option></select></label><label><span>تجاوز نوع المهمة</span><select value={taskTypeOverride} onChange={(event) => setTaskTypeOverride(event.target.value as TaskType | "auto")}><option value="auto">اكتشاف تلقائي</option><option value="coding">برمجة</option><option value="research">بحث</option><option value="writing">كتابة</option><option value="data-analysis">تحليل بيانات</option><option value="debugging">تصحيح أخطاء</option><option value="translation">ترجمة</option><option value="general">عام</option></select></label>
                {comparisonMode && <div className="comparison-model-pickers" dir="rtl"><label><span>النموذج الأول</span><select value={comparisonModelA} onChange={(event) => setComparisonModelA(event.target.value)} disabled={isChatRunning}>{comparisonCandidates.map((candidate) => <option key={candidate.value} value={candidate.value} disabled={candidate.value === comparisonModelB}>{candidate.label}</option>)}</select></label><label><span>النموذج الثاني</span><select value={comparisonModelB} onChange={(event) => setComparisonModelB(event.target.value)} disabled={isChatRunning}>{comparisonCandidates.map((candidate) => <option key={candidate.value} value={candidate.value} disabled={candidate.value === comparisonModelA}>{candidate.label}</option>)}</select></label><small>{comparisonCandidates.length < 2 ? "يلزم تفعيل مزودين/نموذجين مجانيين مؤكدين." : "سيتم إرسال الطلبين بالتوازي إلى النماذج المجانية المؤكدة."}</small></div>}
                <span className={`chat-github-status ${github.connected ? "connected" : "disconnected"}`}><Github size={12} /> {github.connected ? `GitHub متصل · ${github.user?.login}` : "GitHub غير متصل"}</span>
                {github.connected && <button className="chat-github-link" onClick={() => document.getElementById("extensions")?.scrollIntoView({ behavior: "smooth", block: "start" })}><Code2 size={12} /> {githubFile ? "محرر الملف" : "فتح GitHub"}</button>}
                <button className="chat-clear" onClick={clearChat} disabled={isChatRunning}><Trash2 size={13} /> مسح</button>
              </div>
              <div ref={chatThreadRef} className={`chat-thread ${comparisonMode ? "comparison-thread" : ""}`} aria-live="polite">
                {chatMessages.map((message, messageIndex) => <div className={`chat-message ${message.role} ${message.comparisonResults?.length ? "comparison-message" : ""}`} key={message.id}>
                  <div className="chat-avatar">{message.role === "assistant" ? <Bot size={15} /> : "CS"}</div>
                  <div className="chat-bubble-wrap">
                    {message.role === "user" && editingMessageId === message.id ? <div className="chat-edit-form"><textarea value={editDraft} onChange={(event) => setEditDraft(event.target.value)} autoFocus aria-label="تعديل رسالة المستخدم" /><div><button className="chat-edit-cancel" onClick={() => { setEditingMessageId(null); setEditDraft(""); }}><X size={12} /> إلغاء</button><button className="chat-edit-save" onClick={() => saveMessageEdit(message.id)} disabled={!editDraft.trim() || isChatRunning}><Check size={12} /> حفظ وإنشاء فرع</button></div></div>
                      : message.role === "assistant" && message.comparisonResults?.length ? <div className="comparison-grid" dir="rtl">{message.comparisonResults.map((result, resultIndex) => <section className={`comparison-column ${result.status === "error" ? "has-error" : ""}`} key={`${result.providerId}-${result.model}-${resultIndex}`}><header><strong>{result.provider ?? result.providerId}</strong><span>{result.model}</span></header><div className="chat-bubble comparison-answer" dir="auto">{result.status === "loading" && <><RefreshCw className="spin" size={13} /> جارٍ انتظار رد هذا النموذج…</>}{result.status !== "loading" && result.content}{result.actualTokens ? <small>{result.actualTokens.toLocaleString()} tokens</small> : null}</div></section>)}</div>
                        : <div className="chat-bubble" dir="auto">{message.status === "loading" && <RefreshCw className="spin" size={13} />}{message.content}</div>}
                    {message.role === "user" && message.branches && message.branches.length > 1 && <div className="chat-branch-controls" aria-label="التنقل بين فروع الرسالة"><button title="الفرع السابق" aria-label="الفرع السابق" onClick={() => selectChatBranch(messageIndex, (message.activeBranch ?? 0) - 1)} disabled={(message.activeBranch ?? 0) <= 0}><ChevronRight size={13} /></button><span>{(message.activeBranch ?? 0) + 1} / {message.branches.length}</span><button title="الفرع التالي" aria-label="الفرع التالي" onClick={() => selectChatBranch(messageIndex, (message.activeBranch ?? 0) + 1)} disabled={(message.activeBranch ?? 0) >= message.branches.length - 1}><ChevronLeft size={13} /></button></div>}
                    {canWriteConversations && message.role === "user" && editingMessageId !== message.id && <button className="chat-edit-trigger" onClick={() => beginMessageEdit(message)} disabled={isChatRunning} title="تعديل الرسالة وإنشاء فرع"><Pencil size={12} /> تعديل</button>}
                    {canManageWorkspace && message.role === "assistant" && !message.comparisonResults?.length && message.id !== "welcome" && message.status !== "loading" && github.connected && githubRepo && <div className="chat-github-actions">{githubPath && githubPath !== "__all__" && <><button className="chat-apply-github" onClick={() => applyAssistantToGithubFile(message.content)} disabled={githubBusy}><Code2 size={12} /> نقل الرد للمراجعة</button><button className="chat-apply-github" onClick={() => void commitAssistantToGithub(message.content)} disabled={githubBusy}><Github size={12} /> رفع الرد وإنشاء commit</button></>}{extractAssistantFiles(message.content).length > 1 && <button className="chat-apply-github" onClick={() => void commitAssistantFiles(message.content)} disabled={githubBusy}><Github size={12} /> رفع {extractAssistantFiles(message.content).length} ملفات في commit واحد</button>}{assistantHasUnifiedDiff(message.content) && extractAssistantFiles(message.content).length < 2 && <span className="chat-route-reason">تم اكتشاف diff؛ اطلب من Chat AI إعادة الملفات كاملة مع مسار كل ملف لتمكين الرفع الجماعي.</span>}</div>}
                    {message.role === "assistant" && !message.comparisonResults?.length && (message.provider || message.model) && <div className="chat-route"><Sparkles size={11} /> {message.provider} · {message.model} {message.actualTokens ? `· ${message.actualTokens.toLocaleString()} tokens` : ""}</div>}{message.taskType && <div className="chat-route-reason">نوع المهمة: {message.taskType}{message.taskTypeOverridden ? " (تجاوز يدوي)" : ""} · الثقة: {Math.round((message.taskConfidence ?? 0) * 100)}%</div>}{message.taskClassificationReason && <div className="chat-route-reason">سبب التصنيف: {message.taskClassificationReason}</div>}{message.selectionReason && <div className="chat-route-reason">سبب الاختيار: {message.selectionReason}</div>}
                    {message.switched && <div className="chat-fallback"><Route size={12} /><span>تم تفعيل fallback وتمرير handoff بعد {message.attempts?.length ?? 1} محاولة سابقة.</span></div>}
                  </div>
                </div>)}
              </div>
              <div className="chat-composer">
                <Bot size={17} />
                <textarea ref={chatTextareaRef} dir="auto" value={chatInput} onChange={(event) => updateChatInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape" && slashMenuOpen) { setSlashMenuOpen(false); return; } if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); if (slashMenuOpen) { const first = promptTemplates.find((template) => `${template.label} ${template.id}`.toLocaleLowerCase().includes(slashQuery.toLocaleLowerCase())); if (first) insertPromptTemplate(first.id); } else void sendChat(); } }} placeholder="اكتب طلبك هنا… اكتب / في بداية السطر لإدراج قالب." rows={2} />
                {slashMenuOpen && <div className="prompt-template-menu" dir="rtl" role="listbox" aria-label="قوالب الأوامر">{promptTemplates.filter((template) => !slashQuery || `${template.label} ${template.id}`.toLocaleLowerCase().includes(slashQuery.toLocaleLowerCase())).map((template) => <button type="button" role="option" key={template.id} onMouseDown={(event) => event.preventDefault()} onClick={() => insertPromptTemplate(template.id)}><strong>/{template.id} · {template.label}</strong><small>{template.description}</small></button>)}{promptTemplates.filter((template) => !slashQuery || `${template.label} ${template.id}`.toLocaleLowerCase().includes(slashQuery.toLocaleLowerCase())).length === 0 && <span>لا توجد قوالب مطابقة.</span>}</div>}
                <div className="chat-composer-actions"><input ref={chatFileInputRef} type="file" multiple accept="text/*,.json,.md,.tsx,.ts,.jsx,.js,.css,.html,.py,.go,.rs,.java,.sql,.yaml,.yml" hidden onChange={(event) => void addChatFiles(event.target.files)} /><button className="chat-apply-github" onClick={() => chatFileInputRef.current?.click()} disabled={isChatRunning}><Paperclip size={13} /> إرفاق ملفات {chatAttachments.length ? `(${chatAttachments.length})` : ""}</button><span className="chat-hint">ملفات نصية متعددة · حد 20 ملفًا</span>{isChatRunning ? <button className="chat-stop" onClick={stopChat}><Square size={13} fill="currentColor" /> إيقاف</button> : <button className="run-button" onClick={() => void sendChat()} disabled={!chatInput.trim() || (comparisonMode && (comparisonCandidates.length < 2 || comparisonModelA === comparisonModelB))}><Send size={14} /> إرسال</button>}</div>
                {chatInput.includes("[CONTEXT]") && <small className="template-context-hint">[CONTEXT] محدد داخل الحقل — اكتب لاستبداله بالمحتوى المطلوب.</small>}
                {chatAttachments.length > 0 && <div className="chat-attachments" aria-label="الملفات المرفقة">{chatAttachments.map(file => <span className="chat-attachment" key={file.id}>{file.name}<button type="button" onClick={() => setChatAttachments(current => current.filter(item => item.id !== file.id))} aria-label={`إزالة ${file.name}`}><X size={11} /></button></span>)}</div>}
              </div>
              <div className="handoff-callout"><div className="handoff-icon"><Route size={17} /></div><div><strong>Handoff protocol is active</strong><p>كل تحويل بين النماذج يحمل الهدف والسياق والخطوات المتبقية داخل المحادثة.</p></div><ChevronRight size={17} /></div>
            </div>

            <div className="side-stack"><div className="panel cost-panel"><div className="panel-head compact"><div><span className="eyebrow">CURRENT STEP</span><h2>Pre-flight check</h2></div><span className="shield-icon"><ShieldCheck size={17} /></span></div><div className="cost-number">{bufferedEstimate.toLocaleString()} <span>tokens buffered</span></div><div className="cost-breakdown"><div><span>Prompt + context</span><strong>{promptEstimate.toLocaleString()}</strong></div><div><span>Est. output</span><strong>{outputEstimate.toLocaleString()}</strong></div><div className="buffer-line"><span>Safety buffer</span><strong>+ 25%</strong></div></div><div className="route-result"><div className="route-result-head"><span className={`health-dot ${routeCapacity === null ? "attention" : "healthy"}`}></span><strong>{routeCapacity === null ? "Capacity not exposed" : "Route approved"}</strong><span className="mono">{routeCapacity === null ? "provider check" : `${routeCapacity.toLocaleString()} left`}</span></div><p>{routeCapacity === null ? "The provider did not return a remaining-quota header; live response handling will guard this request." : "Observed provider capacity is available for this step."}</p></div></div><div className="panel handoff-panel"><div className="panel-head compact"><div><span className="eyebrow">CONTEXT TRANSFER</span><h2>Handoff preview</h2></div><Code2 size={16} /></div><div className="code-window"><div className="code-title"><span className="live-dot"></span> structured_handoff.json <span>•••</span></div><pre>{`{\n  "objective": "...AI workspace",\n  "completed": [],\n  "current": "generated on run",\n  "remaining": []\n}`}</pre></div><button className="full-width-button" onClick={() => setToast("Handoff payload copied to the secure execution context.")}>Inspect handoff <ChevronRight size={14} /></button></div></div></section>}

          {canRunExecution && <>
          <section className="section-heading log-heading"><div><span className="eyebrow">OBSERVABILITY</span><h2>Execution log</h2></div><span className="log-live"><Radio size={14} /> streaming events</span></section><section className="log-panel panel">{logs.length ? logs.slice(0, 5).map((log, index) => <div className="log-row" key={`${log.time}-${index}`}><span className="mono log-time">{log.time}</span><span className={`log-signal ${log.tone}`}></span><span className="log-label">{log.label}</span><span className="log-detail">{log.detail}</span>{index === 0 && <span className="new-pill">NEW</span>}</div>) : <div className="log-empty"><Radio size={15} /> No live execution events yet. Run the task to create provider-backed logs.</div>}</section>
          </>}
          {canAccessGithub && <section className="extensions-panel panel" id="extensions"><div className="panel-head"><div><span className="eyebrow">INTEGRATION LAYER</span><h2>GitHub workspace</h2></div><Github size={17} /></div><p className="panel-copy">اربط حساب GitHub لإدارة المستودعات وقراءة الملفات وإنشاء commits وPull Requests. التوكن يُفحص ثم يُخزن مشفرًا ولا يعود للمتصفح.</p>
            {!github.connected ? (canManageWorkspace ? <div className="github-connect"><label>GitHub Personal Access Token<input className="key-secret-input" type="password" value={githubToken} onChange={(event) => setGithubToken(event.target.value)} placeholder="ghp_… أو github_pat_…" autoComplete="new-password" /></label><div className="github-actions"><a className="get-key-link" href="https://github.com/settings/tokens/new?scopes=repo,read:user" target="_blank" rel="noreferrer">إنشاء token بصلاحيات repo وread:user <ArrowUpRight size={12} /></a><button className="run-button" onClick={() => void connectGithubAccount()} disabled={githubBusy || !githubToken.trim()}>{githubBusy ? <RefreshCw className="spin" size={13} /> : <Github size={13} />} ربط GitHub</button></div>{github.error && <div className="github-error">{github.error}</div>}</div> : <p className="panel-copy">إعداد GitHub متاح للمالك أو المسؤول فقط.</p>) : <div className="github-workspace"><div className="github-account"><div><strong>متصل باسم @{github.user?.login}</strong><small>{github.repositories.length} مستودع متاح · GitHub Models يعمل كمسار نماذج مستقل</small></div><div className="github-actions"><button className="text-button" onClick={() => void syncGithub()} disabled={githubBusy}><RefreshCw size={13} /> تحديث</button>{canManageWorkspace && <button className="key-actions github-disconnect" onClick={() => void disconnectGithubAccount()} disabled={githubBusy}>فصل</button>}</div></div><div className="github-grid"><label>المستودع<select value={githubRepo} onChange={(event) => { setGithubRepo(event.target.value); setGithubFile(""); setGithubSha(""); }}>{github.repositories.map(repo => <option key={repo.id} value={repo.fullName}>{repo.fullName}{repo.private ? " · private" : ""}</option>)}</select></label><label>الملف<select value={githubPath} onChange={(event) => { setGithubPath(event.target.value); setGithubFile(""); setGithubSha(""); }}><option value="__all__">كل الملفات النصية · سياق AI</option>{githubFiles.map(file => <option key={file.path} value={file.path}>{file.path} · {(file.size / 1024).toFixed(1)} KB</option>)}</select></label><button className="outline-button" onClick={() => void readGithubSelectedFile()} disabled={githubBusy || !githubRepo || !githubFiles.length}>قراءة {githubPath === "__all__" ? "كل الملفات" : "الملف"}</button></div><label>{githubPath === "__all__" ? "سياق الملفات المرسل إلى Chat AI (للقراءة والتحليل)" : "محتوى الملف"}<textarea className="github-editor" value={githubFile} readOnly={!canManageWorkspace} onChange={(event) => setGithubFile(event.target.value)} placeholder={githubPath === "__all__" ? "اضغط قراءة كل الملفات لتحميل السياق…" : "اقرأ ملفًا من المستودع ثم عدّل محتواه هنا…"} rows={7} /></label>{canManageWorkspace && <><div className="github-commit-row"><input className="key-secret-input" value={githubCommitMessage} onChange={(event) => setGithubCommitMessage(event.target.value)} placeholder="رسالة commit" /><button className="run-button" onClick={() => void commitGithubSelectedFile()} disabled={githubBusy || githubPath === "__all__" || !githubFile || !githubRepo}>إنشاء commit</button></div><div className="github-pr-row"><input className="key-secret-input" value={githubPrTitle} onChange={(event) => setGithubPrTitle(event.target.value)} placeholder="عنوان Pull Request" /><input className="key-secret-input" value={githubPrHead} onChange={(event) => setGithubPrHead(event.target.value)} placeholder="head branch" /><input className="key-secret-input" value={githubPrBase || (selectedGithubRepo()?.defaultBranch ?? "")} onChange={(event) => setGithubPrBase(event.target.value)} placeholder="base branch" /><button className="outline-button" onClick={() => void createGithubPr()} disabled={githubBusy || !githubPrTitle || !githubPrHead}>فتح Pull Request</button></div></>}</div>}
            <div className="extension-grid github-secondary"><button className="extension-card" onClick={() => setToast("Webhook bridge محفوظ كامتداد مستقل.")}><span className="extension-icon"><Route size={16} /></span><span><strong>Webhook bridge</strong><small>Start tasks from external events</small></span><span className="extension-status">Configure</span></button><button className="extension-card" onClick={() => setToast("OpenAI-compatible API محفوظ كامتداد مستقل.")}><span className="extension-icon"><Code2 size={16} /></span><span><strong>OpenAI-compatible API</strong><small>Route existing clients through TaskMesh</small></span><span className="extension-status">Configure</span></button></div></section>}

          <footer><span><LockKeyhole size={13} /> Keys are encrypted at rest and never exposed to the browser.</span><span className="mono">TASKMESH v0.8.4</span></footer>
        </div>
      </main>
      {canManageWorkspace && showKeyForm && selectedProvider && <div className="modal-backdrop" onClick={() => setShowKeyForm(false)}><div className="modal" onClick={(event) => event.stopPropagation()}><button className="modal-close" onClick={() => setShowKeyForm(false)}><X size={17} /></button><div className="modal-icon"><KeyRound size={19} /></div><span className="eyebrow">ENCRYPTED KEY STORAGE</span><h2>{selectedProvider.configured ? "Change" : "Add"} {selectedProvider.name} key</h2><p>The key is sent over HTTPS, encrypted on the server, and never returned to the browser. It is used immediately to validate the provider.</p><label>Provider<select value={selectedProvider.id} onChange={(event) => { setSelectedProviderId(event.target.value); setKeyInput(""); }}>{providers.map((provider) => <option key={provider.id} value={provider.id}>{provider.name}</option>)}</select></label><a className="get-key-link" href={selectedProvider.keyUrl} target="_blank" rel="noreferrer">Get API key from {selectedProvider.name} <ArrowUpRight size={13} /></a><label>API key<input className="key-secret-input" type="password" value={keyInput} onChange={(event) => setKeyInput(event.target.value)} placeholder={selectedProvider.configured ? "Enter replacement key" : "Paste key here"} autoComplete="new-password" /></label><button className="run-button modal-submit" onClick={saveProviderKey} disabled={isSavingKey || isValidating || !keyInput.trim()}>{isSavingKey || isValidating ? <RefreshCw className="spin" size={15} /> : <ShieldCheck size={15} />} {isSavingKey ? "Encrypting…" : isValidating ? "Validating…" : "Save & validate key"}</button><small><LockKeyhole size={12} /> Encrypted ciphertext is stored only in the managed database.</small></div></div>}
      {toast && <div className="toast"><Check size={15} /> {toast}</div>}
    </div>
  );
}
