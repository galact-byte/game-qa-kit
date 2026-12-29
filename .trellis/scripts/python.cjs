/* global require, module, __dirname, process, console, Buffer, setTimeout, clearTimeout */
/* eslint-disable @typescript-eslint/no-require-imports -- CommonJS entry point for Node 18 projects. */
const { spawnSync } = require("node:child_process");
const { basename, join, relative, resolve, sep } = require("node:path");
const fs = require("node:fs");
const { createHash } = require("node:crypto");

// Prove disjoint literal top-level directories only. Leave all glob matching,
// ambiguous frontmatter and non-canonical paths to the Python matcher.
function unrelatedRules(text, directory) {
  if (!directory) return false;
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const end = lines.indexOf("---", 1);
  if (end < 2 || lines[0] !== "---") return false;
  const header = lines.slice(1, end);
  if (header.some((line) => /[^\x20-\x7e]/.test(line))) return false;
  const keys = header.filter((line) => line.includes("paths:"));
  if (keys.length !== 1 || !keys[0].startsWith("paths:")) return false;
  const value = keys[0].slice(6).trim();
  let patterns;
  if (value.startsWith("[") && value.endsWith("]")) {
    patterns = value.slice(1, -1).split(",");
  } else if (!value) {
    const items = header.slice(header.indexOf(keys[0]) + 1);
    if (!items.every((line) => /^ *- +/.test(line))) return false;
    patterns = items.map((line) => line.trim().slice(1));
  } else return false;
  return (
    patterns.length > 0 &&
    patterns.every((item) => {
      const literal = /^([a-zA-Z0-9_.-]+)\/[a-zA-Z0-9_.*?/-]*$/.exec(
        item.trim(),
      );
      return literal && literal[1].toLowerCase() !== directory;
    })
  );
}

function eventDirectory(root, event, hook) {
  const tool = event.tool_name || event.toolName;
  if (tool === "apply_patch" || resolve(event.cwd) !== root) return null;
  if (event.tool_input != null && event.toolInput != null) return null;
  const input = event.tool_input ?? event.toolInput;
  const path = hook.startsWith(".github/")
    ? event.toolArgs?.path
    : (input?.file_path ?? input?.path);
  if (
    typeof path !== "string" ||
    !path ||
    path !== path.trim() ||
    path.split(/[\\/]/).includes("..")
  )
    return null;
  if (sep === "/" && path.includes("\\")) return null;
  const target = resolve(root, path);
  if (
    fs.realpathSync.native(target) !== target ||
    fs.realpathSync.native(root) !== root
  )
    return null;
  const first = relative(root, target).split(sep)[0];
  return first !== ".." && /^[a-zA-Z0-9_.-]+$/.test(first)
    ? first.toLowerCase()
    : null;
}

function noPathRules(dir, directory) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = join(dir, entry.name);
    if (entry.isSymbolicLink()) return false;
    if (entry.isDirectory()) {
      if (!noPathRules(file, directory)) return false;
    } else if (entry.name.toLowerCase().endsWith(".md")) {
      if (!entry.isFile()) return false;
      const fd = fs.openSync(file, "r");
      try {
        const head = Buffer.alloc(16384);
        const length = fs.readSync(fd, head, 0, head.length, 0);
        if (length < head.length && length < fs.fstatSync(fd).size)
          return false;
        const text = head.toString("utf8", 0, length).replace(/^\uFEFF+/, "");
        if (
          text.startsWith("---") &&
          (!/\n---(?:\r?\n|$)/.test(text) ||
            (text.includes("paths:") && !unrelatedRules(text, directory())))
        )
          return false;
      } finally {
        fs.closeSync(fd);
      }
    }
  }
  return true;
}

function managedSpecHook(args) {
  if (args.length !== 1 || basename(args[0]) !== "inject-spec-context.py")
    return false;
  const root = resolve(__dirname, "../..");
  const hook = relative(root, resolve(args[0])).split(sep).join("/");
  // Antigravity queues events even without a match.
  if (hook.startsWith("../") || hook.startsWith(".agents/")) return false;
  try {
    const { hashes } = JSON.parse(
      fs.readFileSync(join(root, ".trellis/.template-hashes.json"), "utf8"),
    );
    for (const file of [hook, ".trellis/scripts/common/spec_match.py"]) {
      if (!hashes?.[file]) return false;
      const source = fs
        .readFileSync(join(root, file), "utf8")
        .replace(/\r\n/g, "\n");
      if (createHash("sha256").update(source).digest("hex") !== hashes[file])
        return false;
    }
    return hook;
  } catch {
    return false;
  }
}

function emptySpecHook(hook, event) {
  if (!hook) return false;
  const root = resolve(__dirname, "../..");
  try {
    let directory;
    return noPathRules(
      join(root, ".trellis/spec"),
      () => (directory ??= eventDirectory(root, event, hook)),
    );
  } catch {
    return false;
  }
}

function fileEvent(event, hook) {
  const name = event?.hook_event_name ?? event?.hookEventName;
  if ((event?.tool_name || event?.toolName) === "ApplyPatch") return false;
  if (name == null && hook.includes(".github") && event?.toolName) return true;
  return ["PreToolUse", "PostToolUse", "postToolUse", "AfterTool"].includes(
    name,
  );
}

// Match the hook's bounded single-JSON protocol. Some hosts leave stdin open.
// Replay the original bytes on reset, cwd drift or an unrecognized event.
function readEvent(args, hook) {
  let input = "";
  let done = false;
  const timer = setTimeout(() => finish(), 500);
  function finish(event) {
    if (done) return;
    done = true;
    clearTimeout(timer);
    process.stdin.destroy();
    if (
      fileEvent(event, args[0]) &&
      typeof event.cwd === "string" &&
      resolve(event.cwd) === resolve(__dirname, "../..") &&
      emptySpecHook(hook, event)
    )
      return;
    run(args, input);
  }
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (chunk) => {
    input += chunk;
    if (!chunk.trimEnd().endsWith("}")) return;
    let event;
    try {
      event = JSON.parse(input.replace(/^\uFEFF/, ""));
    } catch {
      return;
    }
    finish(event);
  });
  process.stdin.once("end", () => finish());
  process.stdin.once("error", () => finish());
}

function launch(args) {
  const hook = managedSpecHook(args);
  if (hook) readEvent(args, hook);
  else run(args);
}

// On Windows a second interpreter startup can exhaust Pi's entire context budget.
// Signal readiness on a private pipe before running user code: a nonzero script
// exit must never trigger a fallback, and stdin belongs to the hook.
const scriptBody = `
sys.argv.pop(0)
if not getattr(sys.flags, 'safe_path', False):
    sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))
import runpy
runpy.run_path(sys.argv[0], run_name='__main__')
`;

const windowsScript = `
import sys, os
if sys.version_info < (3, 9): sys.exit(1)
os.write(3, b'1')
os.close(3)
${scriptBody}`;

// Plugin hosts already run JavaScript. Only fall back before the hook starts:
// replaying a failed or timed-out hook could consume a ticket twice.
const ready = "TRELLIS_PLUGIN_READY";
const pluginScript = `
import sys, os
if sys.version_info < (3, 9): sys.exit(1)
os.write(2, b'${ready}')
${scriptBody}`;

function runSpec(hook, event, timeout, env = process.env) {
  const root = resolve(__dirname, "../..");
  const script = resolve(root, hook);
  if (event.cwd !== root || !fileEvent(event, hook)) return undefined;
  const managed = managedSpecHook([script]);
  if (!managed) return undefined;
  if (emptySpecHook(managed, event)) return { status: 0, stdout: "" };
  return runPluginPython(root, [script], timeout, env, JSON.stringify(event));
}

function runContext(root, args, timeout, env) {
  if (root !== resolve(__dirname, "../..")) return undefined;
  return runPluginPython(
    root,
    [join(__dirname, "get_context.py"), ...args],
    timeout,
    env,
    "",
  );
}

function runPluginPython(root, args, timeout, env, input) {
  const exe = process.platform === "win32" ? "python" : "python" + "3";
  const result = spawnSync(exe, ["-X", "utf8", "-c", pluginScript, ...args], {
    cwd: root,
    env,
    input,
    encoding: "utf8",
    timeout,
    windowsHide: true,
  });
  // Bun does not consistently support extra descriptors. Use captured stderr
  // for readiness; never retry an interrupted child with uncertain delivery.
  if (
    !result.stderr?.includes(ready) &&
    (result.status !== null || result.error?.code === "ENOENT")
  )
    return undefined;
  return result;
}

function run(args, input) {
  const stdin = input === undefined ? "inherit" : "pipe";
  const py3 = "python" + "3";
  const candidates =
    process.platform === "win32"
      ? [["python"], ["py", "-3"], [py3]]
      : [[py3], ["python"]];
  for (const [exe, ...prefix] of candidates) {
    if (
      exe === "python" &&
      process.platform === "win32" &&
      args[0]?.endsWith(".py")
    ) {
      const result = spawnSync(
        exe,
        ["-X", "utf8", "-c", windowsScript, ...args],
        {
          input,
          stdio: [stdin, "inherit", "inherit", "pipe"],
          windowsHide: true,
        },
      );
      if (!result.output?.[3]?.length) continue;
      process.exitCode = result.status ?? 1;
      return;
    }
    const probe = spawnSync(
      exe,
      [...prefix, "-c", "import sys;sys.exit(sys.version_info < (3,9))"],
      { stdio: "ignore", timeout: 3000, windowsHide: true },
    );
    if (probe.status !== 0) continue;
    const result = spawnSync(exe, [...prefix, "-X", "utf8", ...args], {
      input,
      stdio: [stdin, "inherit", "inherit"],
      windowsHide: true,
    });
    if (result.error) console.error(result.error.message);
    process.exitCode = result.status ?? 1;
    return;
  }
  console.error("Trellis requires Python >= 3.9 on PATH");
  process.exitCode = 1;
}

if (require.main === module) launch(process.argv.slice(2));
else {
  module.exports = (hook) => launch([resolve(__dirname, "../..", hook)]);
  module.exports.runSpec = runSpec;
  module.exports.runContext = runContext;
  module.exports.skipSpec = (hook, event) =>
    fileEvent(event, hook) &&
    emptySpecHook(managedSpecHook([resolve(__dirname, "../..", hook)]), event);
}
