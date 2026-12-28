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
