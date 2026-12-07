// Tests the page's pure logic (tree, filter, totals) in Node, without a browser.
// Run: node tests/ui_logic.test.mjs  (also run by tests/test_ui.py when node is installed)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const html = readFileSync(join(here, "..", "simple_backup_compare", "ui.html"), "utf8");
const script = html.split('<script nonce="__NONCE__">')[1].split("</script>")[0];
const context = vm.createContext({ Intl, Map, Set });
vm.runInContext(script, context);
const S = context.SBC;
// Values made inside the vm have other prototypes: compare plain copies.
const eq = (actual, expected, msg) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected, msg);

const ALL = new Set(["NEW", "MODIFIED", "CONFLICT", "ONLY IN BACKUP"]);
let id = 0;
const item = (path, status, extra = {}) => ({
  id: id++, parts: path.split("/"), status, dir: false, size: 10, src: 0, dst: null,
  reason: "", pick: status !== "ONLY IN BACKUP", on: status === "NEW" || status === "MODIFIED", ...extra,
});

const items = [
  item("Photos/2026/img10.jpg", "NEW"),
  item("Photos/2026/img2.jpg", "NEW"),
  item("Photos/2025/old.jpg", "MODIFIED", { size: 100 }),
  item("Docs/todo.txt", "CONFLICT", { on: false }),
  item("Archive", "ONLY IN BACKUP", { dir: true, size: 0 }),
  item("Archive/x.txt", "ONLY IN BACKUP"),
  item("Empty", "NEW", { dir: true, size: 0 }),
  item("top.txt", "NEW"),
];
const byId = new Map(items.map((it) => [it.id, it]));

// tree: folders first, natural order
const root = S.buildTree(items, "\\");
eq(root.kids.map((k) => k.name), ["Archive", "Docs", "Empty", "Photos", "top.txt"]);
const photos = root.kids[3];
eq(photos.kids.map((k) => k.name), ["2025", "2026"]);
eq(photos.kids[1].kids.map((k) => k.name), ["img2.jpg", "img10.jpg"]);
assert.equal(photos.kids[1].kids[0].display, "Photos\\2026\\img2.jpg");
assert.ok(S.isFolder(root.kids[2]), "an empty folder item is a folder");

// view: counts, sizes, pickable ids
S.computeView(root, ALL, "");
assert.equal(root.v.n, 7); // the Archive folder row has children, so only its file counts
eq(root.v.counts, { "ONLY IN BACKUP": 1, CONFLICT: 1, NEW: 4, MODIFIED: 1 });
assert.equal(photos.v.size, 120);
eq([...photos.v.pick].sort(), [0, 1, 2]);
eq([...root.kids[0].v.pick], [], "only-in-backup is never pickable");
eq([...root.kids[2].v.pick], [6], "an empty new folder is pickable");

// filter by status
S.computeView(root, new Set(["MODIFIED"]), "");
assert.equal(root.v.n, 1);
assert.ok(!root.kids[1].v.match, "Docs has no MODIFIED");
eq(S.flatten(root, new Set(), false).map((n) => n.name), ["Photos"]);
eq(S.flatten(root, new Set(["Photos"]), false).map((n) => n.name), ["Photos", "2025"]);
eq(S.flatten(root, new Set(), true).map((n) => n.name), ["Photos", "2025", "old.jpg"]);

// search matches folder names too, case-insensitive
S.computeView(root, ALL, "2026");
eq([...root.v.pick].sort(), [0, 1]);
S.computeView(root, ALL, "TODO");
assert.equal(root.v.n, 1);
S.computeView(root, ALL, "nothing-like-this");
assert.equal(root.v.match, false);
eq(S.flatten(root, new Set(), true), []);

// a custom status function (the Only in backup tab filters on the clone result)
S.computeView(root, new Set(["X"]), "", (it) => (it.parts[0] === "Docs" ? "X" : "Y"));
assert.equal(root.v.n, 1);
eq(root.v.counts, { X: 1 });

// clone results: a renamed NEW file is unticked and remembers its old name
const only = { id: 100, parts: ["Old", "IMG_1.jpg"], status: "ONLY IN BACKUP", dir: false, size: 10 };
const fresh = { id: 101, parts: ["Holiday", "beach.jpg"], status: "NEW", dir: false, size: 10, on: true, pick: true };
const gone = { id: 102, parts: ["x.txt"], status: "ONLY IN BACKUP", dir: false, size: 3 };
const ids = new Map([[100, only], [101, fresh], [102, gone]]);
const ticked = new Set([101]);
const unticked = S.applyClones([
  { backup_id: 100, kind: "RENAMED", source_id: 101, source_path: "Holiday\\beach.jpg", note: "" },
  { backup_id: 102, kind: "NO MATCH", source_id: null, source_path: null, note: "" },
], ids, ticked, "\\");
eq(unticked, [101]);
assert.equal(ticked.has(101), false);
assert.equal(fresh.on, false);
assert.equal(fresh.renamedFrom, "Old\\IMG_1.jpg");
assert.equal(only.match.kind, "RENAMED");
assert.equal(gone.match.kind, "NO MATCH");

// expand all lists every folder with children
eq(S.allFolders(root).sort(), ["Archive", "Docs", "Photos", "Photos\\2025", "Photos\\2026"]);

// totals and wording
const t = S.totals(new Set([0, 2, 3, 6]), byId);
eq(t, { files: 3, bytes: 120, dirs: 1, conflicts: 1 });
assert.equal(S.describe(t), "3 files (120 B) and 1 empty folder");
assert.equal(S.humanSize(1536), "1.5 KB");
assert.equal(S.humanSize(0), "0 B");
assert.equal(S.fmtDate(null), "");

console.log("ui logic: all checks passed");
