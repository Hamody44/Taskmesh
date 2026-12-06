import { useEffect, useMemo, useRef, useState } from "react";
import { Code2, FilePlus2, FolderOpen, Play, RefreshCw, RotateCcw, Square, Trash2, X } from "lucide-react";
import {
  buildSandboxDocument, createSandboxSession, extractAssistantFiles, isPreviewFile, MAX_SANDBOX_FILE_BYTES, MAX_SANDBOX_FILES,
  normalizeSandboxPath, readSavedSandboxSession, SANDBOX_STORAGE_KEY, sandboxLanguage,
  type SandboxConsoleEntry, type SandboxFile, type SandboxSession,
} from "@/lib/sandbox";

type SandboxPanelProps = { pendingImport?: { id: string; content: string }; onImported?: () => void; onToast: (message: string) => void };
type RunState = "stopped" | "running" | "error";

function saveSession(session: SandboxSession) {
  try { localStorage.setItem(SANDBOX_STORAGE_KEY, JSON.stringify(session)); } catch { /* Storage can be unavailable or full. */ }
}
function displayValue(value: unknown) { try { return typeof value === "string" ? value : JSON.stringify(value, null, 2) ?? String(value); } catch { return String(value); } }

export default function SandboxPanel({ pendingImport, onImported, onToast }: SandboxPanelProps) {
  const [session, setSession] = useState<SandboxSession>(() => readSavedSandboxSession());
  const [consoleEntries, setConsoleEntries] = useState<SandboxConsoleEntry[]>([]);
  const [srcDoc, setSrcDoc] = useState("");
  const [runState, setRunState] = useState<RunState>("stopped");
  const [tab, setTab] = useState<"preview" | "console">("preview");
  const [notice, setNotice] = useState("");
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const timeoutRef = useRef<number | null>(null);
  const sessionTokenRef = useRef(`sandbox-${Math.random().toString(36).slice(2)}`);
  const activeFile = session.files.find((file) => file.path === session.activeFile) ?? null;
  const supportedCount = useMemo(() => session.files.filter((file) => isPreviewFile(file.path)).length, [session.files]);

  useEffect(() => { saveSession(session); }, [session]);
  useEffect(() => () => { if (timeoutRef.current) window.clearTimeout(timeoutRef.current); }, []);
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (!iframeRef.current?.contentWindow || event.source !== iframeRef.current.contentWindow) return;
      const data = event.data as { source?: string; token?: string; level?: SandboxConsoleEntry["level"]; message?: string };
      if (data?.source !== "taskmesh-sandbox" || data.token !== sessionTokenRef.current || !data.message || !data.level) return;
      setConsoleEntries((entries) => [...entries, { id: `${Date.now()}-${Math.random()}`, level: data.level!, message: data.message!, timestamp: new Date().toLocaleTimeString("ar-EG") }]);
      if (data.level === "error") { setRunState("error"); setTab("console"); }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  useEffect(() => {
    if (!pendingImport) return;
    const files = extractAssistantFiles(pendingImport.content);
    if (!files.length) {
      onToast(/diff --git|\+\+\+\s+b\//m.test(pendingImport.content) ? "تم اكتشاف unified diff وليس محتوى الملفات الكامل. أعد الطلب من Chat AI مع إرجاع كل ملف كاملًا ومساره." : "لم يتم العثور على ملفات كاملة قابلة للاستيراد.");
      onImported?.();
      return;
    }
    const duplicates = files.filter((file) => session.files.some((existing) => existing.path === file.path));
    const replace = duplicates.length > 0 && window.confirm(`الملفات التالية موجودة مسبقًا: ${duplicates.map((file) => file.path).join(", ")}. هل تريد استبدالها؟`);
    const additions = files.filter((file) => !duplicates.some((duplicate) => duplicate.path === file.path) || replace);
    if (session.files.length - duplicates.filter((file) => replace).length + additions.length > MAX_SANDBOX_FILES) { onToast(`تم تجاوز ${MAX_SANDBOX_FILES} ملفًا في جلسة Sandbox.`); onImported?.(); return; }
    const merged = [...session.files.filter((file) => !additions.some((addition) => addition.path === file.path)), ...additions].sort((a, b) => a.path.localeCompare(b.path));
    const next = { ...session, files: merged, activeFile: merged.some((file) => file.path === "index.html") ? "index.html" : additions[0]?.path ?? session.activeFile, updatedAt: new Date().toISOString() };
    setSession(next); setTab(merged.some((file) => isPreviewFile(file.path)) ? "preview" : "console");
    onToast(`تم استيراد ${additions.length} ملفات إلى Sandbox${duplicates.length && !replace ? " (تم تجاهل المكرر)" : " بنجاح"}.`);
    onImported?.();
  }, [pendingImport]);

  function updateActiveContent(content: string) {
    if (!activeFile) return;
    if (new Blob([content]).size > MAX_SANDBOX_FILE_BYTES) { setNotice("الملف يتجاوز الحد الأقصى 200 KB."); return; }
    setSession((current) => ({ ...current, files: current.files.map((file) => file.path === activeFile.path ? { ...file, content } : file), updatedAt: new Date().toISOString() }));
    setNotice("");
  }
  function selectFile(path: string) { setSession((current) => ({ ...current, activeFile: path, updatedAt: new Date().toISOString() })); }
  function newFile() {
    if (session.files.length >= MAX_SANDBOX_FILES) { onToast(`تم الوصول إلى الحد الأقصى ${MAX_SANDBOX_FILES} ملفًا.`); return; }
    const raw = window.prompt("مسار الملف (مثل index.html أو src/app.js)");
    const path = normalizeSandboxPath(raw ?? undefined);
    if (!path) { onToast(raw?.includes("..") ? "المسار يحتوي على .. وغير مسموح." : raw?.startsWith("/") ? "المسار المطلق غير مسموح." : "مسار الملف غير صالح."); return; }
    if (session.files.some((file) => file.path === path)) { onToast("الملف مكرر بالفعل."); return; }
    const file = { path, content: "", language: sandboxLanguage(path) };
    setSession((current) => ({ ...current, files: [...current.files, file].sort((a, b) => a.path.localeCompare(b.path)), activeFile: path, updatedAt: new Date().toISOString() }));
  }
  function deleteFile() {
    if (!activeFile || !window.confirm(`حذف الملف ${activeFile.path}؟`)) return;
    const remaining = session.files.filter((file) => file.path !== activeFile.path);
    setSession((current) => ({ ...current, files: remaining, activeFile: remaining[0]?.path ?? "", updatedAt: new Date().toISOString() }));
    onToast("تم حذف الملف.");
  }
  function clearAll() {
    if (session.files.length && !window.confirm("حذف جميع ملفات Sandbox؟ لا يمكن التراجع عن ذلك.")) return;
    stopPreview(); setSession(createSandboxSession()); setConsoleEntries([]); onToast("تم مسح ملفات Sandbox.");
  }
  function reset() {
    if (session.files.length && !window.confirm("إعادة Sandbox إلى آخر نسخة محفوظة؟")) return;
    stopPreview(); setSession(readSavedSandboxSession()); setConsoleEntries([]); onToast("تمت إعادة Sandbox إلى النسخة المحفوظة.");
  }
  function runPreview() {
    if (!supportedCount) { setNotice("لا توجد ملفات HTML/CSS/JavaScript صالحة للمعاينة."); setRunState("error"); setTab("preview"); return; }
    try {
      const token = sessionTokenRef.current = `sandbox-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      setConsoleEntries([]); setSrcDoc(buildSandboxDocument(session.files, token)); setRunState("running"); setTab("preview"); setNotice("");
      if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
      timeoutRef.current = window.setTimeout(() => { setNotice("انتهى وقت تشغيل المعاينة بعد 5 ثوانٍ."); setRunState("error"); setSrcDoc(""); setTab("console"); onToast("تم إيقاف المعاينة بسبب انتهاء الوقت."); }, 5000);
    } catch { setRunState("error"); setNotice("فشل بناء المعاينة."); }
  }
  function stopPreview() { if (timeoutRef.current) window.clearTimeout(timeoutRef.current); timeoutRef.current = null; setSrcDoc(""); setRunState("stopped"); }

  return <section className="sandbox-panel panel" id="sandbox">
    <div className="panel-head"><div><span className="eyebrow">TASKMESH SANDBOX</span><h2><Code2 size={17} /> مساحة تجريبية آمنة</h2></div><span className={`sandbox-status ${runState}`}><span className="live-dot" /> {runState === "running" ? "Running" : runState === "error" ? "Error" : "Stopped"}</span></div>
    <p className="panel-copy">معاينة HTML/CSS/JavaScript تجريبية داخل iframe بصلاحية <code>allow-scripts</code> فقط، وليست عزلًا كاملًا بمستوى Container أو VM. لا يتم تشغيل React أو Node.js أو Python أو أوامر النظام.</p>
    {notice && <div className="sandbox-notice" role="alert">{notice}</div>}
    <div className="sandbox-toolbar"><button className="run-button" onClick={newFile}><FilePlus2 size={13} /> New file</button><button className="outline-button" onClick={deleteFile} disabled={!activeFile}><Trash2 size={13} /> Delete</button><button className="outline-button" onClick={reset}><RotateCcw size={13} /> Reset</button><button className="outline-button" onClick={clearAll}><X size={13} /> Clear</button><span className="sandbox-file-count">{session.files.length}/{MAX_SANDBOX_FILES} ملف · {activeFile ? activeFile.path : "لا يوجد ملف نشط"}</span></div>
    <div className="sandbox-workspace">
      <aside className="sandbox-tree"><strong><FolderOpen size={14} /> File Tree</strong>{session.files.length ? session.files.map((file) => <button key={file.path} className={file.path === session.activeFile ? "active" : ""} onClick={() => selectFile(file.path)} title={file.path}>{file.path}</button>) : <p>لا توجد ملفات في Sandbox.</p>}</aside>
      <div className="sandbox-editor"><div className="sandbox-editor-head"><span>{activeFile?.path ?? "لا يوجد ملف محدد"}</span>{activeFile && <small>{new Blob([activeFile.content]).size.toLocaleString()} / {MAX_SANDBOX_FILE_BYTES.toLocaleString()} bytes · {activeFile.language ?? "text"}</small>}</div><textarea value={activeFile?.content ?? ""} onChange={(event) => updateActiveContent(event.target.value)} disabled={!activeFile} spellCheck={false} placeholder="أنشئ أو استورد ملفًا للبدء…" aria-label="Sandbox file editor" /></div>
      <div className="sandbox-output"><div className="sandbox-tabs"><button className={tab === "preview" ? "active" : ""} onClick={() => setTab("preview")}>Preview</button><button className={tab === "console" ? "active" : ""} onClick={() => setTab("console")}>Console {consoleEntries.length ? `(${consoleEntries.length})` : ""}</button></div>{tab === "preview" ? <div className="sandbox-preview-actions"><button className="run-button" onClick={runPreview}><Play size={13} /> Run</button><button className="outline-button" onClick={stopPreview}><Square size={13} /> Stop</button><button className="outline-button" onClick={runPreview}><RefreshCw size={13} /> Reload</button><div className="sandbox-frame-wrap">{srcDoc ? <iframe ref={iframeRef} title="Taskmesh Sandbox Preview" sandbox="allow-scripts" srcDoc={srcDoc} /> : <div className="sandbox-empty">{runState === "stopped" ? "اضغط Run لتشغيل المعاينة." : "لا توجد معاينة متاحة."}</div>}</div></div> : <div className="sandbox-console"><div className="sandbox-console-head"><span>Console output</span><button className="text-button" onClick={() => setConsoleEntries([])} disabled={!consoleEntries.length}>Clear console</button></div>{consoleEntries.length ? consoleEntries.map((entry) => <div className={`sandbox-log ${entry.level}`} key={entry.id}><time>{entry.timestamp}</time><strong>{entry.level}</strong><span>{entry.message}</span></div>) : <div className="sandbox-empty">لا توجد رسائل Console بعد.</div>}</div>}</div>
    </div>
  </section>;
}

export { extractAssistantFiles };
