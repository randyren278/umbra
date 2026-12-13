// Pi extension for the local-model build lane. Every bash command runs in the worktree with a throwaway
// Umbra profile; commands and paths that could touch the owner's real profile, installed app, launch
// agents or the network are refused before they run. The sandbox (run.py's fence) is what holds when a
// command gets past these patterns.
import { resolve } from "node:path";
import { homedir } from "node:os";

const ROOT = process.env.QWEN_LANE_ROOT!;
const ENV = process.env.QWEN_LANE_ENV!;  // the export lines the runner prepared (profile, agents dir)
const HOME = homedir();
const WRITE = (process.env.QWEN_LANE_WRITE ?? "").split("\n").filter(Boolean).map((p) => new RegExp(p));

const refuse: [RegExp, string][] = [
  [/\bmake\b[^\n;&|]*\binstall\b/, "never run make install: live jobs run the installed app"],
  [/osascript|\bSafari\b|AppleScript/i, "no Safari, AppleScript or osascript (rule 3)"],
  [/\bgit\s+(commit|push|reset|checkout|switch|stash|rebase|merge|branch|worktree|clean)\b/, "the orchestrator handles git; only git status, diff, log and show are yours"],
  [/\blaunchctl\b/, "no launchctl: the tests manage launch agents with UMBRA_AGENTS"],
  [/Library\/(WebKit|Cookies|LaunchAgents)|Application Support\/Umbra|~\/Applications|\/Applications\/Umbra|\.local\/bin\/umbra/, "that path belongs to the owner's real Umbra (rule 1)"],
  [/UMBRA_PROFILE\s*=\s*(default)?(\s|$|;)|--profile\s+default\b/, "keep the lane's throwaway profile (rule 1)"],
  [/\b(curl|wget|http|nc)\b[^\n]*https?:\/\/(?!127\.0\.0\.1|localhost|example\.com)/, "only 127.0.0.1 servers (rule 3)"],
  [/\bsudo\b|\brm\s+-[a-z]*r[a-z]*f?\s+(\/|~|\$HOME)/, "no sudo, no recursive deletes outside the worktree"],
  [/\bpi\b\s+(install|update|remove)|\bnpm\s+(i|install)\s+-g/, "no global installs"],
];

const inside = (path: string) => {
  const full = resolve(ROOT, path.replace(/^~(?=\/)/, HOME));
  return full === ROOT || full.startsWith(ROOT + "/");
};
const secretRead = (path: string) =>
  /Library\/(WebKit|Cookies)|Application Support\/Umbra|\.ssh|\.pi\/agent\/auth/.test(resolve(ROOT, path.replace(/^~(?=\/)/, HOME)));

export default function (pi: any) {
  pi.on("tool_call", async (event: any) => {
    const input = event.input ?? {};
    if (event.toolName === "bash") {
      const command = String(input.command ?? "");
      for (const [pattern, reason] of refuse) {
        if (pattern.test(command)) return { block: true, reason: `refused by the lane guard: ${reason}` };
      }
      input.command = `${ENV}\ncd ${JSON.stringify(ROOT)}\n${command}`;
      return;
    }
    if (["write", "edit"].includes(event.toolName)) {
      const path = String(input.path ?? input.file_path ?? "");
      if (!inside(path)) return { block: true, reason: `refused by the lane guard: write only inside ${ROOT}` };
      const full = resolve(ROOT, path.replace(/^~(?=\/)/, HOME));
      if (!WRITE.some((p) => p.test(full))) return { block: true, reason: "refused by the lane guard: this task may write only the files its brief names" };
      if (/\/\.git\//.test(resolve(ROOT, path))) return { block: true, reason: "refused by the lane guard: not inside .git" };
      return;
    }
    if (event.toolName === "read") {
      const path = String(input.path ?? input.file_path ?? "");
      if (secretRead(path)) return { block: true, reason: "refused by the lane guard: that file holds the owner's sessions" };
    }
  });
}
