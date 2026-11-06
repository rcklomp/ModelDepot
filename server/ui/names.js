// Names: pure functions without the DOM, so they can be tested with node (tests/hub/test_names_js.py).

/** A file name without its last extension: "Style X.safetensors" -> "Style X", "model.q4_k_m.gguf" -> "model.q4_k_m", ".hidden" stays. */
export function stem(fileName) {
  const s = String(fileName || '');
  return s.replace(/^(.+)\.[A-Za-z0-9]{1,12}$/, '$1');
}

/** A repository name the server accepts, made from whatever the person picked: "Balls Deep - v2 (final)" -> "Balls-Deep-v2-final".
 *  The rules are the server's (server/hub/upload.py): letters, digits, "." "_" "-", it starts with a letter or digit, no "--" or "..",
 *  at most 96 characters. Returns '' when nothing usable is left (a name written only in another alphabet, say). */
export function idFrom(text) {
  return String(text || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '')       // é -> e
    .replace(/[^A-Za-z0-9._-]+/g, '-')                                                // spaces, brackets and the like -> one dash
    .replace(/-{2,}/g, '-').replace(/\.{2,}/g, '.')
    .replace(/^[^A-Za-z0-9]+/, '')
    .slice(0, 96)
    .replace(/[-.]+$/, '');
}

/** The name to suggest for an upload: the folder that was picked, else the one file's name without its extension, else nothing. */
export function suggestId(folder, paths) {
  if (folder) return idFrom(folder);
  return paths.length === 1 ? idFrom(stem(paths[0].split('/').pop())) : '';
}
