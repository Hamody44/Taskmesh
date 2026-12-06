export const SANDBOX_STORAGE_KEY = "taskmesh-sandbox-session-v1";
export const MAX_SANDBOX_FILE_BYTES = 200_000;
export const MAX_SANDBOX_FILES = 50;

export type SandboxFile = { path: string; content: string; language?: string };
export type SandboxSession = { id: string; files: SandboxFile[]; activeFile: string; createdAt: string; updatedAt: string };
export type SandboxConsoleEntry = { id: string; level: "log" | "info" | "warn" | "error"; message: string; timestamp: string };

export function normalizeSandboxPath(value: string | undefined) {
  const path = value?.trim().replace(/^['"`]|['"`]$/g, "").replace(/^\.\//, "").replace(/^b\//, "");
  if (!path || path === "/dev/null" || path.includes("..") || path.startsWith("/") || /[\u0000-\u001f\u007f]/.test(path)) return "";
  return path;
}

export function sandboxLanguage(path: string) {
  const extension = path.split(".").pop()?.toLowerCase();
  return extension === "html" ? "html" : extension === "css" ? "css" : extension === "js" ? "javascript" : extension;
}

export function isPreviewFile(path: string) {
  return path === "index.html" || path.toLowerCase().endsWith(".html") || path.toLowerCase().endsWith(".css") || path.toLowerCase().endsWith(".js");
}

export function extractAssistantFiles(content: string): SandboxFile[] {
  const files: SandboxFile[] = [];
  const addFile = (rawPath: string | undefined, rawContent: string) => {
    const path = normalizeSandboxPath(rawPath);
    const value = rawContent.replace(/^\n|\n$/g, "");
    if (path && value.trim() && !files.some((file) => file.path === path) && new Blob([value]).size <= MAX_SANDBOX_FILE_BYTES) {
      files.push({ path, content: value, language: sandboxLanguage(path) });
    }
  };

  if (/(?:^|\n)diff --git\s+a\/[^\s]+\s+b\/[^\s]+|(?:^|\n)\+\+\+\s+b\/[^\s]+/m.test(content)) return [];

  const fence = /```([^\n]*)\n([\s\S]*?)```/g;
  for (const match of content.matchAll(fence)) {
    const info = match[1].trim();
    const precedingLines = content.slice(0, match.index ?? 0).split("\n").slice(-6).join("\n");
    const infoPath = info.match(/(?:path|file)\s*[:=]\s*[`'\"]?([^\s`'\"]+)[`'\"]?/i)?.[1];
    const labeledPath = precedingLines.match(/(?:^|\n)\s*(?:#{1,6}\s*)?(?:[*_]{0,2})?(?:path|file)\s*(?:[*_]{0,2})\s*[:=]\s*[`'\"]?([^\s`'\"]+)[`'\"]?\s*(?:[*_]{0,2})\s*$/i)?.[1];
    const headingPath = precedingLines.match(/(?:^|\n)\s*#{1,6}\s*[`'\"]?([^\s`'\"]+)[`'\"]?\s*$/)?.[1];
    const barePath = precedingLines.split("\n").at(-1)?.trim().replace(/^[`'\"]|[`'\"]$/g, "");
    const candidate = infoPath ?? labeledPath ?? (headingPath && /[/.]/.test(headingPath) ? headingPath : undefined) ?? (barePath && /[/.]/.test(barePath) ? barePath : undefined);
    addFile(candidate, match[2]);
  }

  for (const match of content.matchAll(/<file\s+(?:path|name)\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)<\/file>/gi)) addFile(match[1], match[2]);
  const jsonCandidates = [content, ...Array.from(content.matchAll(/```(?:json)?\s*\n([\s\S]*?)```/gi), (match) => match[1])];
  for (const candidate of jsonCandidates) {
    try {
      const parsed = JSON.parse(candidate.trim()) as { files?: Array<{ path?: string; content?: string }> };
      if (Array.isArray(parsed.files)) parsed.files.forEach((file) => typeof file.path === "string" && typeof file.content === "string" && addFile(file.path, file.content));
    } catch { /* Not JSON; other formats were already checked. */ }
  }
  return files;
}

function escapeScriptContent(value: string) { return value.replace(/<\/script/gi, "<\\/script"); }
function injectBeforeBody(html: string, value: string) {
  return /<\/body\s*>/i.test(html) ? html.replace(/<\/body\s*>/i, `${value}</body>`) : `${html}${value}`;
}

export function buildSandboxDocument(files: SandboxFile[], sessionToken = "sandbox") {
  const valid = files.filter((file) => isPreviewFile(file.path));
  const htmlFile = valid.find((file) => file.path === "index.html") ?? valid.find((file) => file.path.toLowerCase().endsWith(".html"));
  const css = valid.filter((file) => file.path.toLowerCase().endsWith(".css")).map((file) => `/* ${file.path} */\n${file.content}`).join("\n\n");
  const js = valid.filter((file) => file.path.toLowerCase().endsWith(".js")).map((file) => `/* ${file.path} */\n${escapeScriptContent(file.content)}`).join("\n\n");
  const bridge = `<script>(function(){const token=${JSON.stringify(sessionToken)};const send=(level,args)=>{try{parent.postMessage({source:"taskmesh-sandbox",token,level,message:Array.from(args).map(v=>{try{return typeof v==="string"?v:JSON.stringify(v)}catch{return String(v)}}).join(" ")},"*")}catch{}};["log","info","warn","error"].forEach(level=>{const original=console[level];console[level]=function(){send(level,arguments);original.apply(console,arguments)}});window.onerror=function(message,source,line,column,error){send("error",[message+" (line "+line+")"]);return false};window.onunhandledrejection=function(event){send("error",["Unhandled promise rejection",event.reason])};})();</script>`;
  const styles = css ? `<style data-taskmesh-sandbox>${css}</style>` : "";
  const scripts = js ? `<script data-taskmesh-sandbox>${js}</script>` : "";
  const csp = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'none'; font-src data:;">`;
  const base = htmlFile?.content ?? `<!doctype html><html><head><meta charset="UTF-8"><title>Taskmesh Sandbox</title></head><body><div id="app"></div></body></html>`;
  const withHead = /<head[\s>]/i.test(base) ? base.replace(/<head([^>]*)>/i, `<head$1>${csp}`) : `<!doctype html><html><head>${csp}</head><body>${base}</body></html>`;
  return injectBeforeBody(withHead, `${styles}${bridge}${scripts}`);
}

export function createSandboxSession(files: SandboxFile[] = []): SandboxSession {
  const now = new Date().toISOString();
  return { id: `sandbox-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, files, activeFile: files[0]?.path ?? "", createdAt: now, updatedAt: now };
}

export function readSavedSandboxSession() {
  try {
    const raw = localStorage.getItem(SANDBOX_STORAGE_KEY);
    if (!raw) return createSandboxSession();
    const parsed = JSON.parse(raw) as SandboxSession;
    if (!Array.isArray(parsed.files) || parsed.files.length > MAX_SANDBOX_FILES) return createSandboxSession();
    return { ...parsed, files: parsed.files.filter((file) => normalizeSandboxPath(file.path) === file.path && new Blob([file.content]).size <= MAX_SANDBOX_FILE_BYTES) };
  } catch { return createSandboxSession(); }
}
