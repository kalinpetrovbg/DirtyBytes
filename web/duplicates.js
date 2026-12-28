// Hash in bounded chunks, including the previous digest in each step.
// No content or fingerprints leave the current scan.
async function fingerprint(file, controls) {
  const size = 4 * 1024 * 1024;
  let hash = new Uint8Array();
  for (let offset = 0; offset < file.size; offset += size) {
    await controls.checkpoint();
    if (controls.stopped()) return null;
    const bytes = await file.slice(offset, offset + size).arrayBuffer();
    const block = new Uint8Array(hash.length + bytes.byteLength);
    block.set(hash);
    block.set(new Uint8Array(bytes), hash.length);
    hash = new Uint8Array(await crypto.subtle.digest("SHA-256", block));
  }
  return hash.join(".");
}

export function duplicateIndex(controls) {
  const buckets = new Map();
  return async (file, kind) => {
    const key = kind + "/" + file.size;
    const bucket = buckets.get(key);
    if (!bucket) {
      return { remember: record => buckets.set(key, { file, record, matches: new Map() }) };
    }
    if (bucket.file) {
      try {
        const first = await fingerprint(bucket.file, controls);
        if (first !== null) bucket.matches.set(first, bucket.record);
      } catch {
        // The previous original may no longer be readable. Scan the new file.
      }
      bucket.file = null;
    }
    const hash = await fingerprint(file, controls);
    return {
      original: bucket.matches.get(hash),
      remember: record => { if (hash !== null) bucket.matches.set(hash, record); },
    };
  };
}
