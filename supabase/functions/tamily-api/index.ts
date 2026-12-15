// Tamily API: the only bridge between the website and the pipeline (brief §4.2, Phase 7).
// Only the signed-in owner (public.app_owner) gets through. Actions: load, save_entry,
// save_author, save_styles, draft, create, retry, delete. Saving = one commit in Tamily-back.
//
// Secrets (GH_PIPELINE_TOKEN, GEMINI_API_KEY) are read from Deno.env only; never logged, never
// returned. SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are provided by Supabase automatically.

import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { type Schema, Validator } from "@cfworker/json-schema";
import {
  type Author, DRAFT_SCHEMA, draftPrompt, type Entry, entryProblems, type HistoryRow, isDate,
  parseYaml, putAuthorName, putEntry, readDraft, readEntry, type Styles, stylesProblems,
  TRIAL_DATE, UserError,
} from "./logic.ts";

const REPO = "https://api.github.com/repos/FightKlub/Tamily-back/contents/";
const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/";
const ALLOWED_ORIGINS = new Set([
  "https://fightklub.github.io", // Tamily-Front on GitHub Pages
  "http://localhost:3000", // website on the owner's PC
]);
type Body = Record<string, unknown>;
type File = { text: string; sha: string | null };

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
  } catch (err) {
    if (err instanceof UserError) return json({ error: err.message }, err.status, origin);
    // never leak details; always answer with CORS headers
    console.error("tamily-api:", err instanceof Error ? err.name : "unknown error");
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

  let body: Body;
  try {
    body = await req.json();
  } catch {
    throw new UserError("bad request");
  }
  const actions: Record<string, () => Promise<unknown>> = {
    load: () => load(body),
    save_entry: () => saveEntry(body),
    save_author: () => saveAuthor(body),
    save_styles: () => saveStyles(body),
    draft: () => draft(body),
    create: () => create(admin, body),
    retry: () => retry(admin, body),
    delete: () => remove(admin, body),
  };
  const name = String(body.action ?? "");
  if (!Object.hasOwn(actions, name)) throw new UserError("unknown action");
  return json(await actions[name](), 200, origin);
}

// ---------------------------------------------------------------- Tamily-back files
async function github(path: string, init: RequestInit = {}): Promise<Response> {
  const token = Deno.env.get("GH_PIPELINE_TOKEN");
  if (!token) throw new UserError("GH_PIPELINE_TOKEN is missing in the Edge Function secrets", 500);
  const r = await fetch(REPO + path, {
    ...init,
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "tamily-api",
    },
  });
  if (r.status === 401 || r.status === 403) {
    throw new UserError(
      "GitHub refused the pipeline token: it may have expired or lack Contents read/write on " +
        "Tamily-back (docs/secrets.md, GH_PIPELINE_TOKEN)", 502);
  }
  return r;
}

async function readFile(path: string): Promise<File> {
  const r = await github(`${path}?ref=main`);
  if (r.status === 404) return { text: "", sha: null };
  if (!r.ok) throw new UserError(`GitHub could not read ${path} (HTTP ${r.status})`, 502);
  const f = await r.json();
  const bytes = Uint8Array.from(atob(String(f.content).replace(/\s/g, "")), (c) => c.charCodeAt(0));
  return { text: new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes), sha: f.sha };
}

async function writeFile(path: string, text: string, sha: string | null, message: string) {
  let bin = "";
  for (const b of new TextEncoder().encode(text)) bin += String.fromCharCode(b);
  const r = await github(path, {
    method: "PUT",
    body: JSON.stringify({ message, content: btoa(bin), branch: "main", ...(sha ? { sha } : {}) }),
  });
  if (r.status === 409 || r.status === 422) throw changed();
  if (!r.ok) throw new UserError(`GitHub could not save ${path} (HTTP ${r.status})`, 502);
  const d = await r.json();
  return { sha: d.content.sha as string, commit: d.commit.sha as string };
}

const changed = () =>
  new UserError("This file changed since you opened it. Reload the page, then save again.", 409);

function checkSha(file: File, sent: unknown) {
  if ((file.sha ?? null) !== (sent ?? null)) throw changed();
}

async function schemaCheck(name: string, data: unknown) {
  const schema = JSON.parse((await readFile(`config/schemas/${name}.schema.json`)).text) as Schema;
  const res = new Validator(schema, "2020-12", false).validate(data);
  if (!res.valid) {
    const e = res.errors[res.errors.length - 1];
    throw new UserError(`Not saved. ${e.instanceLocation}: ${e.error}`);
  }
}

const monthPath = (date: string) => `config/content/${date.slice(0, 7)}.yaml`;
const entriesOf = (f: File) => (f.text ? parseYaml<Entry[] | null>(f.text) ?? [] : []);

async function allEntries(): Promise<Entry[]> {
  const r = await github("config/content?ref=main");
  if (r.status === 404) return [];
  if (!r.ok) throw new UserError("GitHub could not list the content files", 502);
  const names = ((await r.json()) as { name: string }[]).map((f) => f.name)
    .filter((n) => /^\d{4}-\d{2}\.yaml$/.test(n));
  return (await Promise.all(names.map((n) => readFile(`config/content/${n}`)))).flatMap(entriesOf);
}

// ---------------------------------------------------------------- actions
async function load(body: Body) {
  const month = String(body.month ?? "");
  if (!isDate(`${month}-01`)) throw new UserError("month must be YYYY-MM");
  const [content, authors, styles, history] = await Promise.all([
    readFile(`config/content/${month}.yaml`), readFile("config/authors.yaml"),
    readFile("config/styles.yaml"), readFile("config/history.json"),
  ]);
  return {
    entries: entriesOf(content), contentSha: content.sha,
    authors: parseYaml<Author[]>(authors.text), authorsSha: authors.sha,
    styles: parseYaml<Styles>(styles.text), stylesText: styles.text, stylesSha: styles.sha,
    history: (JSON.parse(history.text || "[]") as HistoryRow[])
      .map((h) => ({ date: h.date, quote: h.quote, status: h.status ?? "published" })),
  };
}

async function saveEntry(body: Body) {
  const entry = readEntry(body.entry);
  const path = monthPath(entry.date);
  const [file, authors, styles, history, others] = await Promise.all([
    readFile(path), readFile("config/authors.yaml"), readFile("config/styles.yaml"),
    readFile("config/history.json"), allEntries(),
  ]);
  checkSha(file, body.sha);
  const problems = entryProblems(entry, others, JSON.parse(history.text || "[]"),
    parseYaml<Author[]>(authors.text), parseYaml<Styles>(styles.text));
  if (problems.length) throw new UserError(problems.join(" "));
  const text = putEntry(file.text, entry);
  await schemaCheck("content", parseYaml(text));
  const done = text === file.text ? { sha: file.sha, commit: null } : await writeFile(
    path, text, file.sha, `content: ${entry.date}${entry.approved ? " approved" : " edited"} (website)`);
  return { ...done, entries: parseYaml<Entry[]>(text) };
}

async function saveAuthor(body: Body) {
  const path = "config/authors.yaml";
  const file = await readFile(path);
  checkSha(file, body.sha);
  const id = String(body.id ?? "");
  const text = putAuthorName(file.text, id, body.name_ta as string);
  await schemaCheck("authors", parseYaml(text));
  if (text === file.text) return { sha: file.sha, commit: null };
  return await writeFile(path, text, file.sha, `authors: Tamil name of ${id} (website)`);
}

async function saveStyles(body: Body) {
  const path = "config/styles.yaml";
  const file = await readFile(path);
  checkSha(file, body.sha);
  if (typeof body.text !== "string" || body.text.length > 50000) throw new UserError("no text sent");
  const data = parseYaml<Styles>(body.text);
  await schemaCheck("styles", data);
  const problems = stylesProblems(data);
  if (problems.length) throw new UserError(`Not saved. ${problems.join(" ")}`);
  if (body.text === file.text) return { sha: file.sha, commit: null };
  return await writeFile(path, body.text, file.sha, "styles: edited (website)");
}

async function draft(body: Body) {
  const quote = body.quote;
  if (typeof quote !== "string" || !quote.trim() || quote.length > 2000) {
    throw new UserError("Type the quote first.");
  }
  const key = Deno.env.get("GEMINI_API_KEY");
  if (!key) throw new UserError("GEMINI_API_KEY is missing in the Edge Function secrets", 500);
  const agent = parseYaml<{ gemini_model: string; gemini_fallback_models: string[] }>(
    (await readFile("config/agent.yaml")).text);
  const request = JSON.stringify({
    contents: [{ role: "user", parts: [{
      text: draftPrompt(quote, String(body.author ?? ""), String(body.source ?? "")) }] }],
    generationConfig: { responseMimeType: "application/json", responseJsonSchema: DRAFT_SCHEMA },
  });
  let status = 0;
  for (const model of [agent.gemini_model, ...agent.gemini_fallback_models]) {
    const r = await fetch(`${GEMINI}${model}:generateContent`, {
      method: "POST",
      headers: { "x-goog-api-key": key, "Content-Type": "application/json" },
      body: request,
    });
    status = r.status;
    if (!r.ok) continue; // busy, rate-limited or retired: next model
    const d = await r.json();
    const parts = (d.candidates?.[0]?.content?.parts ?? []) as { text?: string }[];
    return readDraft(parts.map((p) => p.text ?? "").join(""), quote);
  }
  throw new UserError(status === 429
    ? "Gemini's free limit is reached for now. Wait a minute and try again."
    : `Gemini did not answer (HTTP ${status}). Try again later.`, 502);
}

const MODES = ["create", "rerender", "fresh"];

async function queue(admin: SupabaseClient, job: Record<string, unknown>) {
  const date = job.entry_date as string;
  if (date !== TRIAL_DATE) {
    const entry = entriesOf(await readFile(monthPath(date))).find((e) => e.date === date);
    if (!entry) throw new UserError(`There is no saved entry for ${date}.`);
    if (!entry.approved) throw new UserError("Approve and save this entry first.");
  }
  const { data, error } = await admin.from("jobs").insert(job).select("id").single();
  if (error?.code === "23505") throw new UserError("This day is already waiting in the queue.", 409);
  if (error) throw new UserError("The job could not be queued.", 500);
  return { job: data.id };
}

async function create(admin: SupabaseClient, body: Body) {
  if (!isDate(body.date)) throw new UserError("choose a day");
  const mode = String(body.mode ?? "create");
  if (!MODES.includes(mode)) throw new UserError("unknown mode");
  const simulate = body.date === TRIAL_DATE && body.simulate ? String(body.simulate) : null;
  return await queue(admin, { entry_date: body.date, mode, simulate });
}

async function retry(admin: SupabaseClient, body: Body) {
  const { data: job } = await admin.from("jobs").select("entry_date, mode, state")
    .eq("run_key", String(body.run_key ?? "")).maybeSingle();
  if (!job) throw new UserError("This run cannot be retried here: use Create.", 404);
  const stage = String(body.stage ?? "");
  if (!/^[a-z_:]{2,40}/.test(stage)) throw new UserError("unknown stage");
  return await queue(admin, {
    entry_date: job.entry_date, mode: job.mode, retry_from: stage.slice(0, 100) });
}

async function remove(admin: SupabaseClient, body: Body) {
  if (!isDate(body.date)) throw new UserError("choose a day");
  const { count } = await admin.from("jobs").select("id", { count: "exact", head: true })
    .eq("entry_date", body.date).in("state", ["queued", "claimed"]);
  if (count) throw new UserError("A run for this day is waiting or working. Try again after it.", 409);
  const folder = `entries/${body.date}`;
  const bucket = admin.storage.from("shorts");
  const { data: files, error } = await bucket.list(folder, { limit: 100 });
  if (error) throw new UserError("Storage could not be read.", 502);
  const paths = (files ?? []).map((f) => `${folder}/${f.name}`);
  if (paths.length) {
    const { error: e } = await bucket.remove(paths);
    if (e) throw new UserError("Storage could not delete the files.", 502);
  }
  return { deleted: paths };
}
