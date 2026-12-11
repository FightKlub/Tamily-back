// Tamily API: the only bridge between the website and the private pipeline (brief §4.2).
// Phase 0 placeholder: proves that only the owner's signed-in account gets through.
// Later phases add: save config, Create run, Draft with Gemini, signed download URLs, Delete.
//
// Secrets (GH_PIPELINE_TOKEN, GEMINI_API_KEY) are read from Deno.env only; never logged, never
// returned. SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are provided by Supabase automatically.

import { createClient } from "npm:@supabase/supabase-js@2";

const ALLOWED_ORIGINS = new Set([
  "https://fightklub.github.io", // Tamily-Front on GitHub Pages
  "http://localhost:3000", // website dev server
]);

function cors(origin: string | null): Record<string, string> {
  const allow = origin && ALLOWED_ORIGINS.has(origin) ? origin : "https://fightklub.github.io";
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Vary": "Origin",
  };
}

function json(body: unknown, status: number, origin: string | null): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...cors(origin), "Content-Type": "application/json" },
  });
}

Deno.serve(async (req) => {
  const origin = req.headers.get("Origin");
  try {
    return await handle(req, origin);
  } catch (_err) {
    // never leak details (could include config); always answer with CORS headers
    return json({ error: "server error" }, 500, origin);
  }
});

async function handle(req: Request, origin: string | null): Promise<Response> {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors(origin) });
  if (req.method !== "POST") return json({ error: "method not allowed" }, 405, origin);

  const auth = req.headers.get("Authorization") ?? "";
  if (!auth.startsWith("Bearer ")) return json({ error: "not signed in" }, 401, origin);

  const url = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!url || !serviceKey) return json({ error: "server error" }, 500, origin);
  const admin = createClient(url, serviceKey, { auth: { persistSession: false } });

  // Verify the user's session token with Supabase Auth (rejects anon/publishable keys).
  const { data: userData, error: userErr } = await admin.auth.getUser(auth.slice(7));
  if (userErr || !userData?.user) return json({ error: "not signed in" }, 401, origin);

  const { data: owner, error: ownerErr } = await admin
    .from("app_owner")
    .select("user_id")
    .maybeSingle();
  if (ownerErr) return json({ error: "server error" }, 500, origin);
  if (!owner || owner.user_id !== userData.user.id) {
    return json({ error: "forbidden" }, 403, origin);
  }

  return json({ ok: true, user: "owner" }, 200, origin);
}
