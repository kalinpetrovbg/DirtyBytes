import { fileType } from "./scanner.js";
export async function collectFolder(directory) {
  const entries = [];
  const pending = [{ directory, path: directory.name }];
  while (pending.length) {
    const current = pending.pop();
    for await (const handle of current.directory.values()) {
      const path = `${current.path}/${handle.name}`;
      if (handle.kind === "directory") {
        pending.push({ directory: handle, path });
      } else if (fileType(handle)) {
        entries.push({
          name: handle.name,
          path,
          getFile: () => handle.getFile(),
        });
      }
    }
  }
  return entries.sort((a, b) => a.path.localeCompare(b.path));
}

export function download(blob, name) {
  const url = URL.createObjectURL(blob),
    a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export async function copyFile(output, row) {
  let folder = await output.getDirectoryHandle(row.classification, {
    create: true,
  });
  const parts = row.relative_path.split("/");
  const name = parts.pop();
  for (const part of parts)
    folder = await folder.getDirectoryHandle(part, { create: true });
  let target = name,
    suffix = 1;
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name,
    extension = dot > 0 ? name.slice(dot) : "";
  while (true) {
    try {
      await folder.getFileHandle(target);
      target = `${stem} (${++suffix})${extension}`;
    } catch (e) {
      if (e.name === "NotFoundError") break;
      throw e;
    }
  }
  const handle = await folder.getFileHandle(target, { create: true });
  const writer = await handle.createWritable();
  try {
    await writer.write(row.file);
    await writer.close();
  } catch (e) {
    await writer.abort();
    throw e;
  }
}

// Capture entries synchronously while the drop event still grants access.
export async function droppedFiles(transfer) {
  const items = Array.from(transfer.items || []).filter(i => i.kind === "file");
  const pending = items.map(i => i.webkitGetAsEntry?.());
  const files = [];
  if (!pending.length || pending.some(e => !e)) {
    for (const file of transfer.files) {
      if (fileType(file)) files.push({ name:file.name, path:file.webkitRelativePath || file.name, getFile:() => file });
    }
  } else {
    while (pending.length) {
      const entry = pending.pop();
      if (entry.isDirectory) {
        const reader = entry.createReader();
        while (true) {
          const batch = await new Promise((ok, fail) => reader.readEntries(ok, fail));
          if (!batch.length) break;
          pending.push(...batch);
        }
      } else if (fileType(entry)) {
        files.push({ name:entry.name, path:entry.fullPath.slice(1),
          getFile:() => new Promise((ok, fail) => entry.file(ok, fail)) });
      }
    }
  }
  if (new Set(files.map(item => item.path)).size !== files.length)
    throw Error("Duplicate paths. Drop their parent folder instead.");
  return files.sort((a,b) => a.path.localeCompare(b.path));
}

export async function exportHTML(rows) {
  const response = await fetch(new URL("./report.html", import.meta.url));
  if (!response.ok) throw Error("Unable to load the report template.");
  const template = await response.text();
  const data = JSON.stringify(rows, ["relative_path", "classification", "marked_safe",
    "falconsai_nsfw", "nudenet_score", "size_bytes", "modified_ms", "detected_seconds",
    "duplicate_of", "cached", "reason", "error"]).replaceAll("<", "\\u003c");
  const html = template.replace("__SCAN_DATA__", () => data);
  download(new Blob([html], {type:"text/html;charset=utf-8"}), "dirtybytes-report.html");
}
