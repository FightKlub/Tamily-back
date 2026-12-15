// Tamil below is always read from the config files, never typed here (hard rule 2).
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { type Schema, Validator } from "@cfworker/json-schema";
import * as L from "../tamily-api/logic.ts";

const cfg = (p: string) => readFileSync(new URL(`../../../config/${p}`, import.meta.url), "utf-8")
  .replaceAll("\r\n", "\n"); // Windows checkout; GitHub serves LF
const MONTH = cfg("content/2026-12.yaml");
const AUTHORS = cfg("authors.yaml");
const STYLES = cfg("styles.yaml");
const authors = L.parseYaml<L.Author[]>(AUTHORS);
const styles = L.parseYaml<L.Styles>(STYLES);
const first = { ...L.parseYaml<L.Entry[]>(MONTH)[0], approved: false };
const TAMIL = first.quote;
const named = authors.map((a) => ({ ...a, name_ta: TAMIL }));
const full = { ...first, meaning: TAMIL + " x", translation_en: "A test.", approved: true };

test("an edit keeps comments, other entries and the Tamil bytes", () => {
  const odd = `  ${TAMIL}\u200c "q" 'z' \\ : # - \n second line `;
  const added = L.putEntry(MONTH, { ...first, date: "2026-12-20", quote: odd });
  const list = L.parseYaml<L.Entry[]>(added);
  assert.deepEqual(list.map((e) => e.date), ["2026-12-15", "2026-12-20"]);
  assert.ok(Buffer.from(list[1].quote).equals(Buffer.from(odd)));
  assert.ok(added.startsWith(MONTH.split("\n")[0]));
  for (const line of MONTH.split("\n").filter((l) => l.startsWith("  "))) {
    assert.ok(added.includes(line), line.slice(0, 20));
  }
});

test("values that look like numbers, dates or yes/no stay text", () => {
  for (const source of ["192", "2026-12-15", "yes", "null", "12:30", "#B5653B", ""]) {
    const out = L.putEntry(MONTH, { ...first, source });
    assert.equal(L.parseYaml<L.Entry[]>(out)[0].source, source);
    if (source !== first.source) assert.ok(out.includes(`source: ${JSON.stringify(source)}`));
  }
});

test("the pipeline (PyYAML) reads back exactly what was saved", () => {
  const odd = `${TAMIL}\u2028a\u0085b\u2029c\u200c\u00a0\ufeff\t"\\" \n\n end `;
  const text = L.putEntry(MONTH, { ...first, quote: odd, meaning: odd });
  const py = "import sys,json,yaml; json.dump(yaml.safe_load(sys.stdin.buffer.read()"
    + ".decode('utf-8')),sys.stdout,default=str)";
  const run = spawnSync("uv", ["run", "--quiet", "python", "-X", "utf8", "-c", py], {
    input: text, encoding: "utf-8", cwd: fileURLToPath(new URL("../../..", import.meta.url)) });
  assert.equal(run.status, 0, run.stderr);
  const back = JSON.parse(run.stdout);
  assert.equal(back[0].quote, odd);
  assert.equal(back[0].meaning, odd);
});

test("new month file and date order", () => {
  let text = L.putEntry("", { ...first, date: "2027-01-09" });
  text = L.putEntry(text, { ...first, date: "2027-01-02" });
  assert.deepEqual(L.parseYaml<L.Entry[]>(text).map((e) => e.date), ["2027-01-02", "2027-01-09"]);
  const schema = JSON.parse(cfg("schemas/content.schema.json")) as Schema;
  assert.ok(new Validator(schema, "2020-12").validate(L.parseYaml(text)).valid);
  assert.ok(!new Validator(schema, "2020-12").validate([{ date: "x" }]).valid);
});

test("approved texts are locked until unlocked", () => {
  const approved = L.putEntry(MONTH, full);
  assert.throws(() => L.putEntry(approved, { ...full, meaning: "other" }), /locked/);
  assert.ok(L.putEntry(approved, { ...full, meaning: "other", approved: false }));
  assert.ok(L.putEntry(approved, { ...full, background: "olive" }));
});

test("author name: only that name changes", () => {
  const out = L.putAuthorName(AUTHORS, "kapilar", TAMIL);
  const after = L.parseYaml<L.Author[]>(out);
  assert.equal(after.find((a) => a.id === "kapilar")!.name_ta, TAMIL);
  assert.deepEqual(after.filter((a) => a.id !== "kapilar"), authors.filter((a) => a.id !== "kapilar"));
  assert.throws(() => L.putAuthorName(AUTHORS, "nobody", TAMIL), /not found/);
});

test("entry checks", () => {
  const ok = (e: L.Entry, h: L.HistoryRow[] = [], o: L.Entry[] = []) =>
    L.entryProblems(e, o, h, named, styles);
  assert.deepEqual(ok(full), []);
  assert.deepEqual(ok({ ...full, background: "#12abEF" }), []);
  assert.match(ok({ ...full, background: "blue sky" })[0], /background/);
  assert.match(ok({ ...full, meaning: "" })[0], /meaning/);
  assert.match(ok(full, [{ date: "2026-11-01", quote: TAMIL + " " }])[0], /already made/);
  assert.deepEqual(ok(full, [{ date: "2026-11-01", quote: TAMIL, status: "discarded" }]), []);
  assert.deepEqual(ok(full, [{ date: full.date, quote: TAMIL }]), []);
  assert.match(ok(full, [], [{ ...full, date: "2026-12-16" }])[0], /already used/);
  const nameless = authors.map((a) => ({ ...a, name_ta: "" }));
  assert.match(L.entryProblems(full, [], [], nameless, styles)[0], /name in Tamil/);
});

test("bad input is refused", () => {
  assert.throws(() => L.readEntry({ ...first, date: "2026-02-31" }), /real day/);
  assert.throws(() => L.readEntry({ ...first, date: "2026-13-01" }), /real day/);
  assert.throws(() => L.readEntry({ ...first, date: L.TRIAL_DATE }), /reserved/);
  assert.throws(() => L.readEntry({ ...first, quote: 5 }), /quote/);
  assert.throws(() => L.parseYaml("a: [1"), /not valid YAML/);
  assert.equal(L.readEntry({ ...first, quote: ` ${TAMIL} ` }).quote, ` ${TAMIL} `);
});

test("styles checks", () => {
  assert.deepEqual(L.stylesProblems(styles), []);
  const bad = { ...styles, defaults: { layout: "x", mood: "y", colour: "z" } };
  assert.equal(L.stylesProblems(bad).length, 3);
});

test("draft answers", () => {
  assert.ok(L.draftPrompt(TAMIL, "A", "S").includes(TAMIL));
  const good = JSON.stringify({ translation_en: " T ", meaning_ta: TAMIL + " y" });
  assert.deepEqual(L.readDraft(good, TAMIL), { translation_en: "T", meaning: TAMIL + " y" });
  assert.throws(() => L.readDraft(JSON.stringify({ translation_en: "T", meaning_ta: TAMIL }), TAMIL));
  assert.throws(() => L.readDraft("nope", TAMIL), /unreadable/);
});
