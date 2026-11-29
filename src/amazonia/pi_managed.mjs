// Only this trusted extension is loaded. No workspace JS or host shell tools.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

export default function(pi) {
  const configPath = process.env.AMAZONIA_TOOL_CONFIG;
  const python = process.env.AMAZONIA_TOOL_PYTHON;
  if (!configPath || !python) throw new Error("Managed Pi configuration missing");
  const config = JSON.parse(readFileSync(configPath, "utf8"));
  const allowed = new Set(["PATH","SYSTEMROOT","WINDIR","TEMP","TMP","TMPDIR",
    "HOME","USERPROFILE","LOCALAPPDATA","APPDATA","LANG","LC_ALL",
    "DOCKER_HOST","DOCKER_CONTEXT","DOCKER_CONFIG","XDG_RUNTIME_DIR"]);
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => allowed.has(k.toUpperCase())));
  env.AMAZONIA_TOOL_CONFIG = configPath;
  function register(name, description, properties, required) {
    pi.registerTool({
      name, label: name, description,
      parameters: { type: "object", properties, required, additionalProperties: false },
      async execute(_id, args) {
        const result = spawnSync(python, ["-I", "-m", "amazonia.managed_code"], {
          cwd: config.agent_dir, env, input: JSON.stringify({tool: name, args}),
          encoding: "utf8", timeout: Math.max(30000, (config.test_timeout+25)*1000),
          maxBuffer: 2000000, windowsHide: true
        });
        if (result.error || result.status !== 0) throw new Error("Managed tool process failed");
        const reply = JSON.parse(result.stdout);
        if (!reply.ok) throw new Error(reply.text);
        return {content: [{type: "text", text: reply.text}], details: {}};
      }
    });
  }
  register("list_code", "List accessible code files in the approved Git worktree.", {}, []);
  register("read_code", "Read a relative UTF-8 file from the approved worktree.",
    {path:{type:"string"}}, ["path"]);
  if (config.write) register("write_code", "Create or replace a relative UTF-8 code file in the approved worktree.",
    {path:{type:"string"},content:{type:"string"}}, ["path","content"]);
  if (config.tests.length) register("run_approved_test", "Run one approved test by one-based number in a disposable offline container.",
    {number:{type:"integer",minimum:1,maximum:config.tests.length}}, ["number"]);
  const names = ["list_code", "read_code", ...(config.write?["write_code"]:[]),
    ...(config.tests.length?["run_approved_test"]:[])];
  pi.on("session_start", () => { pi.setActiveTools(names); });
}
