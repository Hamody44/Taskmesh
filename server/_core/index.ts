import "dotenv/config";
import express from "express";
import { createServer } from "http";
import { createExpressMiddleware } from "@trpc/server/adapters/express";
import { registerOAuthRoutes } from "./oauth";
import { publicPlatformScript } from "./publicConfig";
import { appRouter } from "../routers";
import { createContext } from "./context";
import { currentOwnerOpenId, requireApiAuthentication } from "./apiAuth";
import { serveStatic, setupVite } from "./vite";
import { executeWithFallback, getProviderDefinition, getUsage, getUsageSummary, listFreeModels, providerStatus, removeManagedProviderKey, resolveFreeChatRoute, setManagedProviderKey } from "../providerAdapters";
import { RoutingPriority } from "../modelRegistry";
import { commitGithubFile, commitGithubFiles, connectGithub, createGithubPullRequest, disconnectGithub, githubStatus, listGithubFiles, readGithubContext, readGithubFile } from "../githubIntegration";
import { deleteChatSession, listChatSessions, upsertChatSession } from "../chatStore";

async function startServer() {
  const app = express();
  const server = createServer(app);
  // Keep request bodies bounded; ordinary prompts and GitHub edits fit well below this limit.
  app.use(express.json({ limit: "1mb" }));
  app.use(express.urlencoded({ limit: "1mb", extended: true }));
  app.get("/api/health", (_req, res) => res.json({ status: "ok" }));
  app.get("/api/platform/config.js", (_req, res) => {
    res.set("Cache-Control", "no-store").type("application/javascript").send(publicPlatformScript());
  });
  app.get("/manus-routes.json", (_req, res) => {
    res.type("application/json").send({ routes: [{ path: "/", title: "TaskMesh AI Orchestrator" }] });
  });
  app.use(["/api/providers", "/api/usage", "/api/github", "/api/chat", "/api/orchestrator"], requireApiAuthentication);
  app.get("/api/providers", async (_req, res) => {
    res.json({ providers: await providerStatus(currentOwnerOpenId(res)) });
  });
  app.get("/api/providers/:providerId/models", async (req, res) => {
    try {
      res.json(await listFreeModels(currentOwnerOpenId(res), req.params.providerId));
    } catch (error) {
      const status = (error as { status?: number }).status ?? 400;
      res.status(status).json({ error: error instanceof Error ? error.message : "Unable to fetch provider models" });
    }
  });
  app.post("/api/providers/:providerId/validate", async (req, res) => {
    try {
      const result = await listFreeModels(currentOwnerOpenId(res), req.params.providerId);
      res.json({ ...result, validated: true });
    } catch (error) {
      const status = (error as { status?: number }).status ?? 400;
      res.status(status).json({ error: error instanceof Error ? error.message : "Provider validation failed" });
    }
  });
  app.put("/api/providers/:providerId/key", async (req, res) => {
    try {
      const secret = typeof req.body?.secret === "string" ? req.body.secret : "";
      if (!secret.trim()) {
        res.status(400).json({ error: "secret is required" });
        return;
      }
      res.json(await setManagedProviderKey(currentOwnerOpenId(res), req.params.providerId, secret));
    } catch (error) {
      res.status(400).json({ error: error instanceof Error ? error.message : "Unable to save provider key" });
    }
  });
  app.delete("/api/providers/:providerId/key", async (req, res) => {
    try {
      res.json(await removeManagedProviderKey(currentOwnerOpenId(res), req.params.providerId));
    } catch (error) {
      res.status(400).json({ error: error instanceof Error ? error.message : "Unable to remove provider key" });
    }
  });
  app.get("/api/usage", async (_req, res) => {
    res.json({ usage: await getUsage(currentOwnerOpenId(res)) });
  });
  app.get("/api/usage/summary", async (req, res) => {
    try {
      const days = typeof req.query.days === "string" ? Number(req.query.days) : 30;
      res.json(await getUsageSummary(currentOwnerOpenId(res), Number.isFinite(days) ? days : 30));
    } catch (error) {
      res.status(503).json({ error: error instanceof Error ? error.message : "Unable to load usage summary" });
    }
  });
  app.get("/api/github/status", async (_req, res) => {
    try { res.json(await githubStatus(currentOwnerOpenId(res))); }
    catch (error) { res.status((error as { status?: number }).status ?? 502).json({ error: error instanceof Error ? error.message : "Unable to load GitHub status" }); }
  });
  app.put("/api/github/connection", async (req, res) => {
    try {
      const token = typeof req.body?.token === "string" ? req.body.token : "";
      res.json(await connectGithub(currentOwnerOpenId(res), token));
    } catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to connect GitHub" }); }
  });
  app.delete("/api/github/connection", async (_req, res) => {
    try { res.json(await disconnectGithub(currentOwnerOpenId(res))); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to disconnect GitHub" }); }
  });
  app.get("/api/github/repos/:owner/:repo/file", async (req, res) => {
    try { res.json(await readGithubFile(currentOwnerOpenId(res), req.params.owner, req.params.repo, typeof req.query.path === "string" ? req.query.path : "", typeof req.query.ref === "string" ? req.query.ref : undefined)); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to read GitHub file" }); }
  });
  app.get("/api/github/repos/:owner/:repo/files", async (req, res) => {
    try { res.json(await listGithubFiles(currentOwnerOpenId(res), req.params.owner, req.params.repo, typeof req.query.ref === "string" ? req.query.ref : undefined)); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to list GitHub files" }); }
  });
  app.get("/api/github/repos/:owner/:repo/context", async (req, res) => {
    try { res.json(await readGithubContext(currentOwnerOpenId(res), req.params.owner, req.params.repo, typeof req.query.ref === "string" ? req.query.ref : undefined)); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to load GitHub context" }); }
  });
  app.post("/api/github/repos/:owner/:repo/commit", async (req, res) => {
    try { res.json(await commitGithubFile(currentOwnerOpenId(res), req.params.owner, req.params.repo, req.body ?? {})); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to create GitHub commit" }); }
  });
  app.post("/api/github/repos/:owner/:repo/commit-many", async (req, res) => {
    try { res.json(await commitGithubFiles(currentOwnerOpenId(res), req.params.owner, req.params.repo, req.body ?? {})); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to create multi-file GitHub commit" }); }
  });
  app.post("/api/github/repos/:owner/:repo/pulls", async (req, res) => {
    try { res.json(await createGithubPullRequest(currentOwnerOpenId(res), req.params.owner, req.params.repo, req.body ?? {})); }
    catch (error) { res.status((error as { status?: number }).status ?? 400).json({ error: error instanceof Error ? error.message : "Unable to create GitHub pull request" }); }
  });
  app.get("/api/chat/sessions", async (_req, res) => {
    try { res.json({ sessions: await listChatSessions(currentOwnerOpenId(res)) }); }
    catch (error) { res.status(503).json({ error: error instanceof Error ? error.message : "Unable to load chat history" }); }
  });
  app.put("/api/chat/sessions/:sessionId", async (req, res) => {
    try {
      const body = req.body ?? {};
      if (!Array.isArray(body.messages)) { res.status(400).json({ error: "messages must be an array" }); return; }
      res.json({ session: await upsertChatSession(currentOwnerOpenId(res), { id: req.params.sessionId, title: typeof body.title === "string" ? body.title : "محادثة جديدة", pinned: body.pinned === true, messages: body.messages }) });
    } catch (error) { res.status(400).json({ error: error instanceof Error ? error.message : "Unable to save chat history" }); }
  });
  app.delete("/api/chat/sessions/:sessionId", async (req, res) => {
    try { res.json(await deleteChatSession(currentOwnerOpenId(res), req.params.sessionId)); }
    catch (error) { res.status(400).json({ error: error instanceof Error ? error.message : "Unable to delete chat history" }); }
  });
  app.post("/api/chat", async (req, res) => {
    const { message, providerId, model, context, priority } = req.body as { message?: string; providerId?: string; model?: string; context?: string; priority?: RoutingPriority };
    if (!message?.trim()) {
      res.status(400).json({ error: "message is required" });
      return;
    }
    const abortController = new AbortController();
    const abortRequest = () => { if (!res.writableEnded) abortController.abort(); };
    req.once("aborted", abortRequest);
    res.once("close", abortRequest);
    try {
      const validPriority: RoutingPriority = priority === "quality" || priority === "speed" || priority === "quota" ? priority : "balanced";
      const route = await resolveFreeChatRoute(currentOwnerOpenId(res), providerId, model, validPriority);
      const result = await executeWithFallback(currentOwnerOpenId(res), route.providerId, route.model, message.trim(), context?.trim() ?? "", route.priority, abortController.signal);
      const selectedProvider = getProviderDefinition(result.providerId);
      res.json({ provider: selectedProvider?.name ?? result.providerId, selectionReason: route.selectionReason, priority: route.priority, ...result });
    } catch (error) {
      const status = (error as { status?: number }).status ?? 502;
      res.status(status).json({ error: error instanceof Error ? error.message : "Chat request failed", attempts: (error as { attempts?: unknown[] }).attempts ?? [] });
    } finally {
      req.off("aborted", abortRequest);
      res.off("close", abortRequest);
    }
  });
  app.post("/api/orchestrator/execute", async (req, res) => {
    const { providerId, model, prompt, context } = req.body as { providerId?: string; model?: string; prompt?: string; context?: string };
    if (!providerId || !model || !prompt) {
      res.status(400).json({ error: "providerId, model, and prompt are required" });
      return;
    }
    try {
      const definition = getProviderDefinition(providerId);
      if (!definition) {
        res.status(400).json({ error: "Unknown provider" });
        return;
      }
      const verifiedModels = await listFreeModels(currentOwnerOpenId(res), providerId);
      if (!verifiedModels.models.some((candidate) => candidate.id === model)) {
        res.status(400).json({ error: "The selected model is not currently verified as free for this provider." });
        return;
      }
      const result = await executeWithFallback(currentOwnerOpenId(res), providerId, model, prompt, context, "balanced");
      const selectedProvider = getProviderDefinition(result.providerId);
      res.json({ provider: selectedProvider?.name ?? definition.name, ...result });
    } catch (error) {
      const status = (error as { status?: number }).status ?? 502;
      res.status(status).json({ error: error instanceof Error ? error.message : "Provider execution failed", attempts: (error as { attempts?: unknown[] }).attempts ?? [] });
    }
  });
  registerOAuthRoutes(app);
  // tRPC API
  app.use(
    "/api/trpc",
    createExpressMiddleware({
      router: appRouter,
      createContext,
    })
  );
  // development mode uses Vite, production mode uses static files
  if (process.env.NODE_ENV === "development") {
    await setupVite(app, server);
  } else {
    serveStatic(app);
  }

  const port = Number(process.env.PORT || "3000");
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid PORT");
  server.on("error", error => { console.error("Server failed:", error.message); process.exit(1); });
  server.listen(port, "0.0.0.0", () => console.log(`Server listening on port ${port}`));
}

startServer().catch(error => { console.error(error); process.exit(1); });
