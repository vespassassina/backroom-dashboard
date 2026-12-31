// Backroom's approvals for Pi, which has none of its own: before a tool runs, the page is asked.
// BACKROOM_MODE says what runs without asking. No answer means no.
import { lstatSync, realpathSync } from "node:fs";
import { dirname, resolve, sep } from "node:path";

const READS = ["read", "grep", "find", "ls"];
const EDITS = ["edit", "write"];

// Where a path really leads, links followed. The part that does not exist yet keeps its names.
function real(path: string): string {
	try {
		return realpathSync(path);
	} catch {
		try {
			if (lstatSync(path).isSymbolicLink()) return sep; // a link to nowhere: where a write would land is unknown
		} catch {}
		const up = dirname(path);
		return up === path ? path : resolve(real(up), path.slice(up.length).replace(/^[\\/]+/, ""));
	}
}

// Pi expands "~", "file://" and "@" itself, so those are never taken for inside: the user is asked.
function within(cwd: string, path: string): boolean {
	if (/^(~|@|file:)/i.test(path)) return false;
	return (real(resolve(cwd, path)) + sep).startsWith(real(resolve(cwd)) + sep);
}

export default function (pi: any) {
	// The service sends nothing until it sees this command: if the guard did not load, Pi stays idle.
	pi.registerCommand("backroom-guard", { description: "Backroom asks before tools run", handler: async () => {} });

	pi.on("tool_call", async (event: any, ctx: any) => {
		const mode = process.env.BACKROOM_MODE;
		if (mode === "full") return; // turned on in a profile or the project: nothing asks
		const path = String(event.input?.path ?? event.input?.file_path ?? ".");
		const inside = within(ctx.cwd, path);
		if (inside && READS.includes(event.toolName)) return;
		if (mode === "plan") return { block: true, reason: "Plan mode only reads inside the project." };
		if (inside && mode === "acceptEdits" && EDITS.includes(event.toolName)) return;
		const ok = await ctx.ui.confirm(event.toolName, JSON.stringify(event.input));
		if (!ok) return { block: true, reason: "The user did not allow this." };
	});
}
