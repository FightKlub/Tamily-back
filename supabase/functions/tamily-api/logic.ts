// Pure logic of the Tamily API (no Deno, no network): tested with `npm test` in supabase/functions.
// Hard rule 2: the owner's Tamil is copied byte-for-byte. Files are edited in place (comments and
// untouched entries stay as they are) and re-read after every edit to prove nothing else changed.
import { Document, isMap, isSeq, parseDocument, Scalar, YAMLMap, YAMLSeq } from "yaml";

export type Entry = {
  date: string;
  quote: string;
  author_id: string;
  source: string;
  background: string;
  music: string;
  layout: string;
  meaning: string;
  translation_en: string;
  approved: boolean;
};
export type Author = { id: string; name_en: string; name_ta: string };
export type HistoryRow = { date: string; quote: string; status?: string };
export type Styles = {
  colours: { name: string; hex: string }[];
  layouts: Record<string, unknown>;
  music_moods: Record<string, string>;
  defaults: { layout: string; mood: string; colour: string };
};

export class UserError extends Error {
  status: number;
  constructor(message: string, status = 400) {
    super(message);
    this.status = status;
  }
}

export const TRIAL_DATE = "2099-01-01";
export const TEXT_FIELDS = [
  "quote", "author_id", "source", "background", "music", "layout", "meaning", "translation_en",
] as const;
const LOCKED = ["quote", "author_id", "meaning", "translation_en"] as const;
const MAX_LEN = 2000;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

export function isDate(d: unknown): d is string {
  if (typeof d !== "string" || !DATE.test(d)) return false;
  const t = new Date(`${d}T00:00:00Z`);
  return !Number.isNaN(t.getTime()) && t.toISOString().slice(0, 10) === d;
}

export function parseYaml<T>(text: string): T {
  const doc = parseDocument(text);
  if (doc.errors.length) throw new UserError(`The file is not valid YAML: ${doc.errors[0].message}`);
  return doc.toJS() as T;
}

// Character sets by code number: an escape in the source can get lost on the way to Supabase.
const charSet = (...codes: number[]) => new RegExp(`[${String.fromCharCode(...codes)}]`, "g");
const INVISIBLE = charSet(0x200b, 0x200c, 0x200d, 0x2060, 0xfeff);
const LINE_BREAKS = charSet(0x85, 0x2028, 0x2029);
const ESC = String.fromCharCode(92) + "u"; // backslash + u

// same rule as tools/validate_config.py quote_key: for COMPARING only, never stored
export function quoteKey(q: string): string {
  return q.normalize("NFC").replace(INVISIBLE, "").split(/\s+/)
    .filter(Boolean).join(" ");
}

/** The entry exactly as sent (no trimming), or a UserError. */
export function readEntry(raw: unknown): Entry {
  if (!raw || typeof raw !== "object") throw new UserError("no entry sent");
  const r = raw as Record<string, unknown>;
  if (!isDate(r.date)) throw new UserError("the date must be a real day, YYYY-MM-DD");
  if (r.date === TRIAL_DATE) throw new UserError("2099-01-01 is reserved for test runs");
  const out: Record<string, unknown> = { date: r.date };
  for (const f of TEXT_FIELDS) {
    const v = r[f] ?? "";
    if (typeof v !== "string" || v.length > MAX_LEN) throw new UserError(`${f}: not a valid text`);
    out[f] = v;
  }
  out.approved = r.approved === true;
  return out as Entry;
}

export function entryProblems(
  e: Entry, others: Entry[], history: HistoryRow[], authors: Author[], styles: Styles,
): string[] {
  const p: string[] = [];
  if (!e.quote.trim()) p.push("The quote is empty.");
  const author = authors.find((a) => a.id === e.author_id);
  if (!author) p.push("Choose an author from the list.");
  if (e.layout && !(e.layout in styles.layouts)) p.push(`Layout "${e.layout}" does not exist.`);
  const bg = e.background.trim().toLowerCase();
  if (bg && !/^#[0-9a-f]{6}$/.test(bg) && !styles.colours.some((c) => c.name.toLowerCase() === bg)) {
    p.push("The background must be a colour from the list or an exact #RRGGBB.");
  }
  const key = quoteKey(e.quote);
  const twin = others.find((o) => o.date !== e.date && quoteKey(o.quote) === key);
  if (twin) p.push(`This quote is already used on ${twin.date}.`);
  const made = history.find((h) =>
    (h.status ?? "published") === "published" && h.date !== e.date && quoteKey(h.quote) === key
  );
  if (made) p.push(`A Short with this quote was already made (${made.date}).`);
  if (e.approved) {
    if (!e.translation_en.trim()) p.push("Approve needs the English translation.");
    if (!e.meaning.trim()) p.push("Approve needs the Tamil meaning.");
    if (author && !author.name_ta) p.push("Approve needs the author's name in Tamil.");
  }
  return p;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

function quoted(value: string): Scalar {
  const s = new Scalar(value);
  s.type = Scalar.QUOTE_DOUBLE; // always quoted: never read back as a number, date or yes/no
  return s;
}

function print(doc: Document): string {
  // PyYAML treats these three as line breaks and would fold them into spaces: write them escaped
  return doc.toString({ lineWidth: 0, doubleQuotedAsJSON: true })
    .replace(LINE_BREAKS, (c) => ESC + c.charCodeAt(0).toString(16).padStart(4, "0"));
}

function open(text: string): Document {
  const doc = parseDocument(text);
  if (doc.errors.length) throw new UserError("The saved file is not valid YAML; fix it first.", 409);
  return doc as unknown as Document;
}

/** Put one entry into the month file's text; everything else stays as it was. */
export function putEntry(text: string, entry: Entry): string {
  const doc = open(text || "[]\n");
  if (!isSeq(doc.contents)) doc.contents = new YAMLSeq() as never;
  const seq = doc.contents as unknown as YAMLSeq;
  seq.flow = false;
  const before = (doc.toJS() ?? []) as Entry[];
  const old = before.find((x) => x.date === entry.date);
  if (old?.approved && entry.approved && LOCKED.some((f) => old[f] !== entry[f])) {
    throw new UserError("This entry is approved, so its texts are locked. Unlock it first.", 409);
  }
  let node = seq.items.find((i) => isMap(i) && i.get("date") === entry.date) as YAMLMap | undefined;
  if (!node) {
    node = new YAMLMap();
    node.set("date", new Scalar(entry.date));
    const at = before.findIndex((x) => x.date > entry.date);
    seq.items.splice(at === -1 ? seq.items.length : at, 0, node);
  }
  for (const f of TEXT_FIELDS) {
    if (node.get(f) !== entry[f]) node.set(f, quoted(entry[f]));
  }
  if (node.get("approved") !== entry.approved) node.set("approved", entry.approved);

  const out = print(doc);
  const want = [...before.filter((x) => x.date !== entry.date), entry]
    .sort((a, b) => a.date.localeCompare(b.date));
  const got = [...parseYaml<Entry[]>(out)].sort((a, b) => a.date.localeCompare(b.date));
  const norm = (l: Entry[]) => l.map((x) => [x.date, ...TEXT_FIELDS.map((f) => x[f]), x.approved]);
  if (!same(norm(got), norm(want))) throw new UserError("saving would change other text; stopped", 500);
  return out;
}

/** Set one author's Tamil name (typed by the owner) in authors.yaml. */
export function putAuthorName(text: string, id: string, nameTa: string): string {
  if (typeof nameTa !== "string" || !nameTa.trim() || nameTa.length > 200) {
    throw new UserError("the author's Tamil name is empty or too long");
  }
  const doc = open(text);
  const want = doc.toJS() as Author[];
  const row = want.find((a) => a.id === id);
  if (!row) throw new UserError("author not found");
  const node = (doc.contents as unknown as YAMLSeq).items
    .find((i) => isMap(i) && i.get("id") === id) as YAMLMap;
  node.set("name_ta", quoted(nameTa));
  row.name_ta = nameTa;
  const out = print(doc);
  if (!same(parseYaml(out), want)) throw new UserError("saving would change other text; stopped", 500);
  return out;
}

/** Cross-checks of styles.yaml that its JSON schema cannot express (as validate_config.py). */
export function stylesProblems(s: Styles): string[] {
  const p: string[] = [];
  if (!(s.defaults.layout in s.layouts)) p.push(`Default layout "${s.defaults.layout}" does not exist.`);
  if (!(s.defaults.mood in s.music_moods)) p.push(`Default mood "${s.defaults.mood}" does not exist.`);
  if (!s.colours.some((c) => c.name === s.defaults.colour)) {
    p.push(`Default colour "${s.defaults.colour}" is not in the colour list.`);
  }
  return p;
}

// ---------------------------------------------------------------- Draft with Gemini
export const DRAFT_SCHEMA = {
  type: "object",
  properties: { translation_en: { type: "string" }, meaning_ta: { type: "string" } },
  required: ["translation_en", "meaning_ta"],
};

export function draftPrompt(quote: string, authorEn: string, source: string): string {
  return [
    "You help the owner of a channel of Tamil wisdom. Read this line by a Tamil writer or leader.",
    `Line: ${quote}`,
    `Author: ${authorEn}`,
    source ? `Source: ${source}` : "",
    "Write two drafts for the owner to edit:",
    "1. translation_en: a faithful, natural English translation, one sentence, at most 25 words.",
    "2. meaning_ta: what the line means, in simple modern Tamil, one or two short sentences, at " +
    "most 25 words. Explain it in your own words; do not repeat the line itself.",
    "No quotation marks, no headings, no notes.",
  ].filter(Boolean).join("\n");
}

export function readDraft(text: string, quote: string): { translation_en: string; meaning: string } {
  let d: Record<string, unknown>;
  try {
    d = JSON.parse(text);
  } catch {
    throw new UserError("Gemini sent an unreadable answer. Try again.", 502);
  }
  const t = String(d.translation_en ?? "").trim();
  const m = String(d.meaning_ta ?? "").trim();
  if (!t || !m || quoteKey(m) === quoteKey(quote)) {
    throw new UserError("Gemini sent an incomplete draft. Try again.", 502);
  }
  return { translation_en: t, meaning: m };
}
