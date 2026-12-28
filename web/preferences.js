const $ = id => document.getElementById(id);
function read(key, fallback) {
  try { return JSON.parse(localStorage.getItem("dirtybytes." + key)) ?? fallback; }
  catch { return fallback; }
}
function write(key, value) {
  try { localStorage.setItem("dirtybytes." + key, JSON.stringify(value)); }
  catch { $("historyNote").textContent = "Storage unavailable. Changes apply to this tab only."; }
}
let history = read("history", []);
if (!Array.isArray(history)) history = [];
function theme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  $("theme").textContent = dark ? "Light mode" : "Dark mode";
}
theme(read("dark", matchMedia("(prefers-color-scheme: dark)").matches));
$("theme").onclick = () => {
  const dark = !document.documentElement.classList.contains("dark");
  theme(dark);
  write("dark", dark);
};
export function recordScan(groups, duration, state) {
  const summary = [new Date().toLocaleString(), state, duration,
    ...["All","NSFW","Review","Normal","Error","Duplicates"].map(k => groups[k].length)];
  history = [summary, ...history].slice(0, 30);
  write("history", history);
}
function display() {
  const body = $("historyRows");
  body.replaceChildren();
  for (const entry of history) {
    if (!Array.isArray(entry)) continue;
    const row = body.insertRow();
    for (const value of entry) row.insertCell().textContent = value;
  }
  if (!history.length) {
    const cell = body.insertRow().insertCell();
    cell.colSpan = 9;
    cell.textContent = "No scans recorded.";
  }
  $("clearHistory").disabled = !history.length;
}
$("historyButton").onclick = () => { display(); $("history").showModal(); };
$("clearHistory").onclick = () => {
  history = [];
  write("history", history);
  display();
};

export function restoreSettings() {
  const fields = ["high", "review", "nude", "exclude", "videoMode", "device", "threads", "limit"];
  const saved = read("settings", {});
  const modes = [...document.querySelectorAll("[name=mode]")];
  for (const id of fields) {
    const field = $(id);
    if (typeof saved[id] !== "string") continue;
    if (field.options && ![...field.options].some(o => o.value === saved[id])) continue;
    field.value = saved[id];
  }
  for (const input of modes) if (input.value === saved.mode) input.checked = true;
  function save() {
    const settings = Object.fromEntries(fields.map(id => [id, $(id).value]));
    settings.mode = modes.find(input => input.checked).value;
    write("settings", settings);
  }
  for (const field of [...fields.map($), ...modes]) field.addEventListener("input", save);
}

// Hash only metadata so large videos need no additional reads.
export async function safeKey(path, file) {
  const identity = JSON.stringify([path, file.size, file.lastModified]);
  if (!crypto.subtle) return null;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(identity));
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
}
const stored = read("safe", []);
const safe = new Set(Array.isArray(stored) ? stored : []);
export function isSafe(key) { return safe.has(key); }
export function rememberSafe(key, value) {
  if (!key) {
    $("status").textContent = "Secure storage unavailable. Safe applies to this scan only.";
    return;
  }
  if (value) safe.add(key);
  else safe.delete(key);
  write("safe", [...safe]);
}
