#!/usr/bin/env node
// Two real bridge processes share this simulated daemon and a claim directory.
const fs = require("node:fs");
const prefix = process.env.INTENTD_DATA_DIR + "/";
const note = JSON.parse(fs.readFileSync(prefix + "note.json"));
const method = process.argv[3];
const args = JSON.parse(process.argv[5]);
const workspace = { id: "demo", worktreePath: "/demo", status: "Active" };
async function call() {
  if (method !== "workspace.list" && args.workspaceId !== workspace.id) throw Error("Wrong workspace");
  if (["note.get", "note.add", "task.updateNoteStatus"].includes(method) && args.noteId !== note.id) throw Error("Wrong note");
  switch (method) {
    case "workspace.list":
      return { workspaces: [workspace] };
    case "note.list":
      return { notes: [note] };
    case "note.get":
      return { note };
    case "note.add":
      if (args.position !== "end" || typeof args.content !== "string") throw Error("Wrong append");
      fs.appendFileSync(prefix + "append-attempts", "append\n");
      if (fs.existsSync(prefix + "drop-append")) throw Error("Facade lost the append reply");
      note.content += args.content;
      note.rev++;
      fs.writeFileSync(prefix + "next", JSON.stringify(note));
      fs.renameSync(prefix + "next", prefix + "note.json");
      return { ok: true, noteId: note.id };
    case "task.updateNoteStatus":
      fs.appendFileSync(prefix + "writes", args.status + "\n");
      await new Promise((resolve) => setTimeout(resolve, 100));
      note.metadata.task.status = args.status;
      note.rev++;
      fs.writeFileSync(prefix + "next", JSON.stringify(note));
      fs.renameSync(prefix + "next", prefix + "note.json");
      return { ok: true, status: args.status };
    default:
      throw Error("Unexpected method: " + method);
  }
}
call().then((result) => console.log(JSON.stringify(result)));
