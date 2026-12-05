import { getProviderSecret, providerSecretMetadata, removeProviderSecret, setProviderSecret } from "./keyVault";

const secretId = "github-account";
const apiBase = "https://api.github.com";

type GithubUser = { login: string; name: string | null; avatar_url: string; html_url: string };
type GithubRepo = { id: number; full_name: string; name: string; owner: { login: string }; private: boolean; html_url: string; default_branch: string; description: string | null; updated_at: string };
type GithubTreeItem = { path: string; mode: string; type: "blob" | "tree"; sha: string; size?: number; url: string };

type GithubError = Error & { status?: number };

function githubError(message: string, status = 502): GithubError {
  const error = new Error(message) as GithubError;
  error.status = status;
  return error;
}

function headers(token: string) {
  return {
    Accept: "application/vnd.github+json",
    Authorization: `Bearer ${token}`,
    "X-GitHub-Api-Version": "2022-11-28",
    "Content-Type": "application/json",
    "User-Agent": "TaskMesh-AI-Orchestrator",
  };
}

async function githubRequest<T>(token: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiBase}${path}`, { ...init, headers: { ...headers(token), ...(init?.headers ?? {}) } });
  const raw = await response.text();
  let payload: unknown = null;
  try { payload = raw ? JSON.parse(raw) : null; } catch { payload = null; }
  if (!response.ok) {
    const githubMessage = typeof payload === "object" && payload && "message" in payload && typeof payload.message === "string" ? payload.message : `GitHub request failed (${response.status})`;
    const message = response.status === 401
      ? "GitHub token غير صالح أو منتهي الصلاحية."
      : response.status === 403
        ? "رفض GitHub الطلب. تأكد من أن التوكن يملك صلاحية Contents: write للمستودع، وأن SSO مصادق عليه إن كان المستودع تابعًا لمنظمة."
        : response.status === 404
          ? "المستودع أو المسار غير موجود، أو لا يملك التوكن صلاحية الوصول إليه."
          : response.status === 409
            ? "حدث تعارض في GitHub. قد يكون الفرع تغيّر أو أن sha المرسل قديم؛ أعد تحميل الملف ثم حاول مرة أخرى."
            : githubMessage;
    throw githubError(message, response.status);
  }
  return payload as T;
}

async function requireToken(ownerOpenId: string, workspaceId?: string) {
  const token = await getProviderSecret(ownerOpenId, secretId, workspaceId);
  if (!token) throw githubError("Connect a GitHub account first.", 401);
  return token;
}

export async function connectGithub(ownerOpenId: string, token: string, workspaceId?: string) {
  const value = token.trim();
  if (!value) throw githubError("GitHub token is required.", 400);
  const user = await githubRequest<GithubUser>(value, "/user");
  await setProviderSecret(ownerOpenId, secretId, value, workspaceId);
  return { connected: true, user: { login: user.login, name: user.name, avatarUrl: user.avatar_url, url: user.html_url } };
}

export async function disconnectGithub(ownerOpenId: string, workspaceId?: string) {
  return { removed: await removeProviderSecret(ownerOpenId, secretId, workspaceId) };
}

export async function githubStatus(ownerOpenId: string, workspaceId?: string) {
  const metadata = await providerSecretMetadata(ownerOpenId, [secretId], workspaceId);
  const configured = metadata[secretId]?.configured === true;
  if (!configured) return { connected: false, user: null, repositories: [] };
  try {
    const token = await requireToken(ownerOpenId, workspaceId);
    const [user, repositories] = await Promise.all([
      githubRequest<GithubUser>(token, "/user"),
      githubRequest<GithubRepo[]>(token, "/user/repos?per_page=50&sort=updated&affiliation=owner,collaborator,organization_member"),
    ]);
    return {
      connected: true,
      user: { login: user.login, name: user.name, avatarUrl: user.avatar_url, url: user.html_url },
      repositories: repositories.map(repo => ({ id: repo.id, fullName: repo.full_name, name: repo.name, owner: repo.owner.login, private: repo.private, url: repo.html_url, defaultBranch: repo.default_branch, description: repo.description, updatedAt: repo.updated_at })),
    };
  } catch (error) {
    if ((error as GithubError).status === 401) return { connected: false, user: null, repositories: [], error: "GitHub token is invalid or expired." };
    throw error;
  }
}

function repoPath(owner: string, repo: string) {
  if (!/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(repo)) throw githubError("Invalid repository identifier.", 400);
  return `${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;
}

export async function readGithubFile(ownerOpenId: string, owner: string, repo: string, path: string, ref?: string, workspaceId?: string) {
  const token = await requireToken(ownerOpenId, workspaceId);
  const query = ref ? `?ref=${encodeURIComponent(ref)}` : "";
  const item = await githubRequest<{ type: string; path: string; sha: string; content?: string; encoding?: string; html_url: string }>(token, `/repos/${repoPath(owner, repo)}/contents/${path.split("/").map(encodeURIComponent).join("/")}${query}`);
  if (item.type !== "file" || !item.content) throw githubError("The selected GitHub path is not a readable file.", 400);
  const content = Buffer.from(item.content.replace(/\n/g, ""), item.encoding === "base64" ? "base64" : "utf8").toString("utf8");
  return { path: item.path, sha: item.sha, content, url: item.html_url };
}

const ignoredFile = /(^|\/)(\.env(?:\..*)?|.*\.(?:pem|key|p12|pfx|crt|cer|der|jks))$/i;
const binaryFile = /\.(?:png|jpe?g|gif|webp|ico|svg|pdf|zip|gz|tar|7z|mp3|mp4|mov|woff2?|ttf|eot|class|dll|so|bin)$/i;

export async function listGithubFiles(ownerOpenId: string, owner: string, repo: string, ref?: string, workspaceId?: string) {
  const token = await requireToken(ownerOpenId, workspaceId);
  const branch = ref?.trim() || (await githubRequest<GithubRepo>(token, `/repos/${repoPath(owner, repo)}`)).default_branch;
  const tree = await githubRequest<{ tree: GithubTreeItem[]; truncated: boolean }>(token, `/repos/${repoPath(owner, repo)}/git/trees/${encodeURIComponent(branch)}?recursive=1`);
  return {
    branch,
    truncated: tree.truncated,
    files: tree.tree.filter(item => item.type === "blob" && !ignoredFile.test(item.path) && !binaryFile.test(item.path) && (item.size ?? 0) <= 200_000).slice(0, 300).map(item => ({ path: item.path, sha: item.sha, size: item.size ?? 0 })),
  };
}

export async function readGithubContext(ownerOpenId: string, owner: string, repo: string, ref?: string, workspaceId?: string) {
  const index = await listGithubFiles(ownerOpenId, owner, repo, ref, workspaceId);
  const files: Array<{ path: string; sha: string; content: string }> = [];
  let totalBytes = 0;
  for (const item of index.files) {
    // Keep the aggregate context inside the practical window of free chat models.
    if (totalBytes >= 60_000) break;
    try {
      const file = await readGithubFile(ownerOpenId, owner, repo, item.path, index.branch, workspaceId);
      const remaining = 60_000 - totalBytes;
      const content = file.content.slice(0, remaining);
      files.push({ path: file.path, sha: file.sha, content });
      totalBytes += content.length;
    } catch { /* Skip files that GitHub cannot decode as text. */ }
  }
  return { branch: index.branch, truncated: index.truncated || files.length < index.files.length, files, content: files.map(file => `\n\n===== ${file.path} =====\n${file.content}`).join("") };
}

export async function commitGithubFile(ownerOpenId: string, owner: string, repo: string, input: { path: string; message: string; content: string; branch?: string; sha?: string }, workspaceId?: string) {
  const token = await requireToken(ownerOpenId, workspaceId);
  if (!input.path?.trim() || !input.message?.trim() || typeof input.content !== "string") throw githubError("path, message, and content are required.", 400);
  const body: Record<string, string> = { message: input.message.trim(), content: Buffer.from(input.content, "utf8").toString("base64") };
  if (input.branch?.trim()) body.branch = input.branch.trim();
  if (input.sha?.trim()) body.sha = input.sha.trim();
  const result = await githubRequest<{ commit: { sha: string; html_url: string }; content: { path: string; sha: string } }>(token, `/repos/${repoPath(owner, repo)}/contents/${input.path.split("/").map(encodeURIComponent).join("/")}`, { method: "PUT", body: JSON.stringify(body) });
  return { commitSha: result.commit.sha, commitUrl: result.commit.html_url, path: result.content.path, fileSha: result.content.sha };
}

type GithubBatchFile = { path: string; content: string; sha?: string };

function validateBatchFiles(files: GithubBatchFile[]) {
  if (!Array.isArray(files) || files.length < 2 || files.length > 50) throw githubError("Between 2 and 50 files are required for a multi-file commit.", 400);
  const seen = new Set<string>();
  for (const file of files) {
    if (!file || typeof file.path !== "string" || !file.path.trim() || typeof file.content !== "string") throw githubError("Each file requires a path and string content.", 400);
    const path = file.path.trim().replace(/^\/+/, "");
    if (seen.has(path) || path.split("/").some(part => part === "..") || ignoredFile.test(path) || binaryFile.test(path)) throw githubError(`Invalid or duplicated file path: ${path}`, 400);
    if (Buffer.byteLength(file.content, "utf8") > 200_000) throw githubError(`File exceeds the 200 KB limit: ${path}`, 400);
    seen.add(path);
  }
}

export async function commitGithubFiles(ownerOpenId: string, owner: string, repo: string, input: { files: GithubBatchFile[]; message: string; branch?: string }, workspaceId?: string) {
  const token = await requireToken(ownerOpenId, workspaceId);
  if (!input.message?.trim()) throw githubError("message is required.", 400);
  validateBatchFiles(input.files);
  const branch = input.branch?.trim();
  if (!branch) throw githubError("branch is required.", 400);
  const repository = repoPath(owner, repo);
  const reference = await githubRequest<{ object: { sha: string } }>(token, `/repos/${repository}/git/ref/heads/${encodeURIComponent(branch)}`);
  const head = await githubRequest<{ tree: { sha: string } }>(token, `/repos/${repository}/git/commits/${encodeURIComponent(reference.object.sha)}`);
  const tree = await githubRequest<{ sha: string }>(token, `/repos/${repository}/git/trees`, {
    method: "POST",
    body: JSON.stringify({ base_tree: head.tree.sha, tree: input.files.map(file => ({ path: file.path.trim().replace(/^\/+/, ""), mode: "100644", type: "blob", content: file.content })) }),
  });
  const commit = await githubRequest<{ sha: string; html_url: string }>(token, `/repos/${repository}/git/commits`, {
    method: "POST",
    body: JSON.stringify({ message: input.message.trim(), tree: tree.sha, parents: [reference.object.sha] }),
  });
  await githubRequest(token, `/repos/${repository}/git/refs/heads/${encodeURIComponent(branch)}`, {
    method: "PATCH",
    body: JSON.stringify({ sha: commit.sha, force: false }),
  });
  return { commitSha: commit.sha, commitUrl: commit.html_url, files: input.files.map(file => file.path.trim().replace(/^\/+/, "")) };
}

export async function createGithubPullRequest(ownerOpenId: string, owner: string, repo: string, input: { title: string; head: string; base: string; body?: string }, workspaceId?: string) {
  const token = await requireToken(ownerOpenId, workspaceId);
  if (!input.title?.trim() || !input.head?.trim() || !input.base?.trim()) throw githubError("title, head, and base are required.", 400);
  const result = await githubRequest<{ number: number; html_url: string; title: string }>(token, `/repos/${repoPath(owner, repo)}/pulls`, { method: "POST", body: JSON.stringify({ title: input.title.trim(), head: input.head.trim(), base: input.base.trim(), body: input.body?.trim() ?? "" }) });
  return { number: result.number, url: result.html_url, title: result.title };
}
