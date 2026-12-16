import test from "node:test";
import assert from "node:assert/strict";
import {
  HANDOFF_STATUSES,
  HANDOFF_TAG,
  formatReportAppend,
  inspectApprovedNotes,
  mergeAcceptanceCriteria,
  parseHandoffContent,
  parseApprovedNotes,
  planReads,
  peelClaimReport,
  resolveOwnerAgent,
  resolveWorkspaceFolder,
  truncateText,
  validateAgentId,
  validateNoteId,
} from "../src/handoff.js";

function sizes(rows: { noteId: string; content: string }[]) {
  const text = JSON.stringify({ notes: rows.map(n => ({ ...n, truncated: false })) });
  const result = { content: [{ type: "text", text }] };
  return { outputChars: text.length, resultChars: JSON.stringify(result).length };
}

test("plan-reads counts compact JSON in UTF-16 and splits at one escaped unit over budget", () => {
  const notes = [{ noteId: "a", content: "😀\n" }, { noteId: "b", content: '"\\\u0001' }];
  const exact = sizes(notes).outputChars;
  assert.deepEqual(planReads({ notes }, exact), [{ noteIds: ["a", "b"], rawChars: 6, ...sizes(notes) }]);
  assert.deepEqual(planReads({ notes }, exact - 1), [
    { noteIds: ["a"], rawChars: 3, ...sizes(notes.slice(0, 1)) },
    { noteIds: ["b"], rawChars: 3, ...sizes(notes.slice(1)) },
  ]);
});

test("plan-reads respects raw and selection limits and rejects incomplete or unshippable notes", () => {
  const notes = Array.from({ length: 65 }, (_, i) => ({ noteId: "id-" + i, content: "x" }));
  assert.deepEqual(planReads({ notes }, 48000).map(b => b.noteIds.length), [64, 1]);
  assert.deepEqual(planReads({ notes: notes.slice(0, 3), totalMaxChars: 2 }, 48000).map(b => b.noteIds.length), [2, 1]);
  assert.throws(() => planReads({ notes: [{ noteId: "a", content: "x".repeat(400_001) }] }, 480_000));
  assert.throws(() => planReads({ notes, maxCharsPerNote: 42 }, 480_000));
  assert.throws(() => planReads({ notes: notes.slice(0, 1) }, 12));
  assert.throws(() => planReads({ notes: [notes[0], notes[0]] }, 48000));
  assert.throws(() => planReads({ notes: [{ ...notes[0], contentTruncated: true }] }, 48000));
});

test("plan-reads fits the exact MCP boundary and rejects a single oversized result", () => {
  const note = { noteId: "a", content: '"'.repeat(50_000) };
  note.content += "文".repeat(240_000 - sizes([note]).resultChars);
  assert.equal(sizes([note]).resultChars, 240_000);
  assert.ok(sizes([note]).outputChars < 240_000);
  assert.deepEqual(planReads({ notes: [note] }, 480_000), [
    { noteIds: ["a"], rawChars: note.content.length, ...sizes([note]) },
  ]);
  assert.throws(() => planReads({ notes: [{ ...note, content: note.content + "!" }] }, 480_000), /cannot fit/);
});

test("plan-reads splits 333144 units even with a stale larger connector budget", () => {
  const notes = Array.from({ length: 22 }, (_, i) => ({
    noteId: "sample-" + String(i + 1).padStart(2, "0"),
    content: '# "Title"\n'.repeat(100).padEnd(i === 20 ? 44_000 : i === 21 ? 1_000 : 11_400, "文"),
  }));
  notes[21]!.content += "z".repeat(333_144 - sizes(notes).outputChars);
  assert.equal(sizes(notes).outputChars, 333_144);
  const batches = planReads({ notes, maxOutputChars: 480_000 }, 480_000);
  assert.equal(batches.length, 2);
  assert.deepEqual(batches.flatMap(b => b.noteIds), notes.map(n => n.noteId));
  const split = batches[0]!.noteIds.length;
  assert.deepEqual(batches.map(b => b.outputChars), [sizes(notes.slice(0, split)).outputChars, sizes(notes.slice(split)).outputChars]);
  assert.ok([notes.slice(0, split), notes.slice(split)].every(rows => sizes(rows).resultChars <= 240_000));
});

test("plan-reads honors optional maxResultChars for hub headroom and clamps to 240000", () => {
  const quoteHeavy = (id: string) => ({ noteId: id, content: '"'.repeat(40_000) });
  const a = quoteHeavy("a");
  const b = quoteHeavy("b");
  assert.ok(sizes([a]).resultChars > 160_000 && sizes([a]).resultChars <= 220_000);
  assert.ok(sizes([a, b]).outputChars < 220_000);
  assert.ok(sizes([a, b]).resultChars > 220_000);
  const batches = planReads({ notes: [a, b], maxResultChars: 220_000 }, 240_000);
  assert.equal(batches.length, 2);
  assert.ok(batches.every(batch => batch.resultChars <= 220_000));
  assert.throws(() => planReads({ notes: [a], maxResultChars: sizes([a]).resultChars - 1 }, 240_000), /cannot fit/);
  const over = { noteId: "big", content: "x".repeat(240_000) };
  assert.throws(() => planReads({ notes: [over], maxResultChars: 300_000 }, 480_000), /cannot fit/);
});

test("note grants are exact, disjoint, and only taken from the closed leading header", () => {
  const parsed = parseApprovedNotes("---\r\nowner_agent_id: owner\r\napproved_read_notes: spec, Facts\r\n" +
    "approved_append_notes: findings\r\n---\r\napproved_read_notes: peer");
  assert.deepEqual(parsed, { read: new Set(["spec", "Facts"]), append: new Set(["findings"]) });
  assert.equal(parsed?.read.has("facts"), false);
  assert.deepEqual(parseApprovedNotes("---\napproved_read_notes:\n---"), { read: new Set(), append: new Set() });
  assert.deepEqual(parseApprovedNotes("---\nowner_agent_id: owner\n---\napproved_read_notes: peer"),
    { read: new Set(), append: new Set() });
  for (const malformed of [
    "approved_read_notes: facts",
    "---\napproved_read_notes: facts",
    "---\napproved_read_notes: facts\n---not-closed",
    "---\n## Gemini Handoff Report (draft)\napproved_read_notes: facts\n---",
    ...["approved_read_notes: *", "approved_read_notes: [facts]",
      "approved_read_notes: [Facts](intent://local/note/facts)", "approved_read_notes: facts,",
      "approved_read_notes: facts,facts", "approved_read_notes: facts\napproved_read_notes:",
      "approved_read_notes: facts\napproved_append_notes missing-colon",
      "  approved_read_notes: facts", "APPROVED_READ_NOTES: facts", '"approved_read_notes": facts',
    ].map((line) => `---\n${line}\n---`),
  ]) assert.equal(parseApprovedNotes(malformed), null, malformed);
});

test("constants match specification", () => {
  assert.equal(HANDOFF_TAG, "gemini-handoff");
  assert.deepEqual(HANDOFF_STATUSES, ["in_progress", "complete", "blocked"]);
});

test("validateNoteId accepts valid ids and rejects invalid or spec", () => {
  assert.equal(
    validateNoteId("  eb862ae9-5c8f-4bd4-8aad-4a2985beeb9a  "),
    "eb862ae9-5c8f-4bd4-8aad-4a2985beeb9a",
  );
  assert.equal(validateNoteId("task_1.v2"), "task_1.v2");

  assert.throws(() => validateNoteId(""), /invalid/i);
  assert.throws(() => validateNoteId("   "), /invalid/i);
  assert.throws(() => validateNoteId("spec"), /spec/i);
  assert.throws(() => validateNoteId("SPEC"), /spec/i);
  assert.throws(() => validateNoteId("../secret"), /invalid/i);
  assert.throws(() => validateNoteId("note id with spaces"), /invalid/i);
  assert.throws(() => validateNoteId("a".repeat(129)), /invalid/i);
});

test("validateAgentId accepts canonical agent-{uuid} only", () => {
  const valid = "agent-4629125c-8107-4514-a410-6d9f56397ccc";
  assert.equal(validateAgentId(`  ${valid} `), valid);
  assert.equal(validateAgentId(valid.toUpperCase()), valid.toUpperCase());
  assert.equal(validateAgentId("agent-not-a-uuid"), null);
  assert.equal(validateAgentId("4629125c-8107-4514-a410-6d9f56397ccc"), null);
  assert.equal(validateAgentId(""), null);
  assert.equal(validateAgentId(undefined), null);
  assert.equal(validateAgentId(null), null);
});

test("resolveWorkspaceFolder prefers worktreePath and falls back to repositoryPath", () => {
  assert.equal(
    resolveWorkspaceFolder({
      worktreePath: "/path/to/worktree",
      repositoryPath: "/path/to/repo",
    }),
    "/path/to/worktree",
  );
  assert.equal(
    resolveWorkspaceFolder({
      worktreePath: null,
      repositoryPath: "/path/to/plain-folder",
    }),
    "/path/to/plain-folder",
  );
  assert.equal(
    resolveWorkspaceFolder({
      worktreePath: "   ",
      repositoryPath: "  /path/to/repo  ",
    }),
    "/path/to/repo",
  );
  assert.equal(resolveWorkspaceFolder({}), null);
});

test("parseHandoffContent parses LF/CRLF frontmatter, quotes, aliases, and acceptance criteria", () => {
  const content = [
    "---",
    'owner_agent_id: "agent-4629125c-8107-4514-a410-6d9f56397ccc"',
    "targetFolder: '/tmp/sample-repo'",
    "status: not_started",
    "# comment line ignored",
    "---",
    "",
    "# Implement Feature X",
    "",
    "Some context here.",
    "",
    "## Acceptance Criteria",
    "- [ ] Unit tests pass",
    "- [x] Lint is clean",
    "1. Update README",
    "",
    "## Notes",
    "- Not an acceptance criterion",
  ].join("\r\n");

  const parsed = parseHandoffContent(content);
  assert.equal(
    parsed.frontmatter.ownerAgentId,
    "agent-4629125c-8107-4514-a410-6d9f56397ccc",
  );
  assert.equal(parsed.frontmatter.workspaceFolder, "/tmp/sample-repo");
  assert.equal(parsed.frontmatter.status, "not_started");
  assert.deepEqual(parsed.acceptanceCriteria, [
    "Unit tests pass",
    "Lint is clean",
    "Update README",
  ]);
  assert.ok(parsed.body.startsWith("# Implement Feature X"));
});

test("parseHandoffContent handles malformed owner_agent_id and missing frontmatter", () => {
  const content = [
    "---",
    "ownerAgentId: invalid-agent-id",
    "workspace_folder: /tmp/ws",
    "---",
    "### Acceptance Criteria",
    "* Works without crashes",
  ].join("\n");

  const parsed = parseHandoffContent(content);
  assert.equal(parsed.frontmatter.ownerAgentIdRaw, "invalid-agent-id");
  assert.equal(parsed.frontmatter.ownerAgentId, null);
  assert.equal(parsed.frontmatter.workspaceFolder, "/tmp/ws");
  assert.deepEqual(parsed.acceptanceCriteria, ["Works without crashes"]);

  const noFrontmatter = parseHandoffContent("# Plain Markdown\nNo criteria");
  assert.equal(noFrontmatter.frontmatter.ownerAgentId, null);
  assert.deepEqual(noFrontmatter.acceptanceCriteria, []);
});

test("mergeAcceptanceCriteria combines task metadata and markdown items without duplicates", () => {
  const merged = mergeAcceptanceCriteria(
    ["Unit tests pass", { text: "Zero warnings" }, { description: "Docs updated" }],
    ["Unit tests pass", "E2E smoke check passes"],
  );
  assert.deepEqual(merged, [
    "Unit tests pass",
    "Zero warnings",
    "Docs updated",
    "E2E smoke check passes",
  ]);
});

test("resolveOwnerAgent enforces frontmatter precedence and single task assignee fallback", () => {
  const a1 = "agent-11111111-1111-4111-8111-111111111111";
  const a2 = "agent-22222222-2222-4222-8222-222222222222";

  assert.deepEqual(resolveOwnerAgent(a1, [a2]), {
    ownerAgentId: a1,
    source: "frontmatter",
  });
  assert.deepEqual(resolveOwnerAgent(null, [a2]), {
    ownerAgentId: a2,
    source: "task_metadata",
  });
  assert.deepEqual(resolveOwnerAgent(null, [a1, a2]), {
    ownerAgentId: null,
    source: "none",
  });
  assert.deepEqual(resolveOwnerAgent(null, ["bad-id"]), {
    ownerAgentId: null,
    source: "none",
  });
  assert.deepEqual(resolveOwnerAgent(null, []), {
    ownerAgentId: null,
    source: "none",
  });
});

test("formatReportAppend formats dated heading and rejects invalid inputs", () => {
  const now = new Date("2026-12-08T10:00:00.000Z");
  const formatted = formatReportAppend("  Implemented X.\n\n- Tested Y  ", 32_000, now);
  assert.equal(
    formatted,
    "\n\n## Gemini Handoff Report (2026-12-08T10:00:00.000Z)\n\nImplemented X.\n\n- Tested Y\n",
  );

  assert.throws(() => formatReportAppend("", 32_000, now), /empty/i);
  assert.throws(() => formatReportAppend("   \n ", 32_000, now), /empty/i);
  assert.throws(() => formatReportAppend("abc\0def", 32_000, now), /nul/i);
  assert.throws(() => formatReportAppend("x".repeat(101), 100, now), /exceeds/i);
});

test("default report formatting accepts 128k UTF-16 units and never clips a report", () => {
  const markdown = "文".repeat(127_998) + "😀";
  assert.ok(formatReportAppend(markdown).endsWith(markdown + "\n"));
  assert.throws(() => formatReportAppend(markdown + "!"), /exceeds/);
});

test("truncateText preserves short strings and cleanly truncates long ones", () => {
  assert.deepEqual(truncateText("hello", 10), {
    text: "hello",
    truncated: false,
    originalChars: 5,
  });

  const long = "a".repeat(200);
  const res = truncateText(long, 100);
  assert.equal(res.truncated, true);
  assert.equal(res.originalChars, 200);
  assert.ok(res.text.length <= 100);
  assert.ok(res.text.includes("[truncated"));
});

test("claimed report framing does not peel edited Markdown and does not alias invalid Unicode", () => {
  const token = "ffffffff-ffff-4fff-bfff-ffffffffffff";
  const report = formatReportAppend('Hi "there" 😀', 32_000, new Date("2026-01-01T00:00:00Z"), token);
  const task = "Keep this";
  assert.equal(peelClaimReport(task + report), task);
  assert.equal(peelClaimReport(task + report.replace('Hi "there"', "Edited")), null);
  assert.throws(() => formatReportAppend("\ud800"), /valid Unicode/);
  assert.throws(() => formatReportAppend("😀".repeat(64_001)), /maximum allowed length/);
});

test("inspectApprovedNotes and parseHandoffContent surface explicit diagnostics on malformed headers", () => {
  const badId = inspectApprovedNotes("---\napproved_read_notes: [facts]\n---");
  assert.equal(badId.ok, false);
  if (!badId.ok) assert.match(badId.error, /invalid note ID/);

  const dup = parseHandoffContent("---\napproved_read_notes: spec, spec\n---\nBody");
  assert.match(dup.frontmatter.approvedNotesError ?? "", /duplicate note ID 'spec'/);

  const clean = parseHandoffContent("---\napproved_read_notes: spec\n---\nBody");
  assert.equal(clean.frontmatter.approvedNotesError, undefined);
});
