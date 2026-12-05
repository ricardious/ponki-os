// Reads the captions Meet shows (CC must be on) and hands changed blocks to background.js.
// Meet rewrites a block while it refines it, so each changed block is sent whole.
// The region was located on the real page: role=region with a localized aria-label.
const LABELS = ["Subtítulos", "Captions", "Subtitles"];
const SELECTOR = LABELS.map((l) => `div[role="region"][aria-label="${l}"]`).join(",");
const session = crypto.randomUUID().replaceAll("-", "");
const ids = new WeakMap();
const sent = new Map();
let next = 0;

function read(block) {
  const lines = block.innerText.split("\n").map((s) => s.trim()).filter(Boolean);
  if (lines.length === 0) return null;
  // The speaker's name sits above the text; a block with one line has no name.
  return lines.length > 1
    ? { speaker: lines[0], text: lines.slice(1).join(" ") }
    : { speaker: "", text: lines[0] };
}

function changed() {
  const region = document.querySelector(SELECTOR);
  if (!region) return [];
  const out = [];
  for (const block of region.children) {
    const caption = read(block);
    if (!caption) continue;
    if (!ids.has(block)) ids.set(block, next++);
    const id = ids.get(block);
    if (sent.get(id) === caption.text) continue;
    out.push({ id, speaker: caption.speaker.slice(0, 120), text: caption.text.slice(0, 20000) });
  }
  return out.slice(-200);
}

setInterval(async () => {
  const blocks = changed();
  if (blocks.length === 0) return;
  try {
    if (await chrome.runtime.sendMessage({ session, blocks })) {
      for (const b of blocks) sent.set(b.id, b.text);
    }
  } catch {
    // Extension reloaded or PonkiOS not running: try again on the next round.
  }
}, 3000);
