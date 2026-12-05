import type { NextFunction, Request, Response } from "express";
import { sdk, type AuthenticatedUser } from "./sdk";

/** Protect first-party REST routes with the same verified Manus session as tRPC. */
export async function requireApiAuthentication(req: Request, res: Response, next: NextFunction): Promise<void> {
  if (!["GET", "HEAD", "OPTIONS"].includes(req.method)) {
    const origin = req.get("origin");
    const host = req.get("host");
    try {
      const parsedOrigin = origin ? new URL(origin) : null;
      if (!parsedOrigin || parsedOrigin.origin !== origin || parsedOrigin.host.toLowerCase() !== host?.toLowerCase() ||
        (process.env.NODE_ENV === "production" && parsedOrigin.protocol !== "https:")) {
        res.status(403).json({ error: "Cross-origin request rejected." });
        return;
      }
    } catch {
      res.status(403).json({ error: "Cross-origin request rejected." });
      return;
    }
  }

  try {
    res.locals.user = await sdk.authenticateRequest(req);
    next();
  } catch {
    res.status(401).json({ error: "Authentication required." });
  }
}

export function currentOwnerOpenId(res: Response): string {
  return (res.locals.user as AuthenticatedUser).openId;
}
