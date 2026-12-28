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
