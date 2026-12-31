// Backroom's approvals for Pi, which has none of its own: before a tool runs, the page is asked.
// BACKROOM_MODE says what runs without asking. No answer means no.
import { resolve, sep } from "node:path";

const READS = ["read", "grep", "find", "ls"];
const EDITS = ["edit", "write"];

export default function (pi: any) {
	// The service sends nothing until it sees this command: if the guard did not load, Pi stays idle.
	pi.registerCommand("backroom-guard", { description: "Backroom asks before tools run", handler: async () => {} });

	pi.on("tool_call", async (event: any, ctx: any) => {
		const mode = process.env.BACKROOM_MODE;
		const path = String(event.input?.path ?? event.input?.file_path ?? ".");
		const inside = (resolve(ctx.cwd, path) + sep).startsWith(resolve(ctx.cwd) + sep);
		if (inside && READS.includes(event.toolName)) return;
		if (mode === "plan") return { block: true, reason: "Plan mode only reads inside the project." };
		if (inside && mode === "acceptEdits" && EDITS.includes(event.toolName)) return;
		const ok = await ctx.ui.confirm(event.toolName, JSON.stringify(event.input));
		if (!ok) return { block: true, reason: "The user did not allow this." };
	});
}
