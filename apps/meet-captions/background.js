// Posts caption blocks to the PonkiOS receiver on this PC. Nothing goes anywhere else.
function badge(text, color) {
  chrome.action.setBadgeText({ text });
  if (color) chrome.action.setBadgeBackgroundColor({ color });
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith("https://meet.google.com/")) {
    return false;
  }
  (async () => {
    const { port = 8765, token = "" } = await chrome.storage.local.get(["port", "token"]);
    if (!token) {
      badge("?", "#b45309");
      reply(false);
      return;
    }
    try {
      const response = await fetch(`http://127.0.0.1:${port}/captions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify(message),
      });
      const ok = response.status === 204;
      badge(ok ? "on" : String(response.status), ok ? "#15803d" : "#b91c1c");
      reply(ok || response.status === 400); // 400 will not get better by resending
    } catch {
      badge("off", "#6b7280"); // `ponki classes live` is not running
      reply(false);
    }
  })();
  return true;
});
