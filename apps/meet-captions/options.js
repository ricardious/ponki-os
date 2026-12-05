const token = document.getElementById("token");
const port = document.getElementById("port");
const status = document.getElementById("status");

chrome.storage.local.get(["port", "token"]).then((saved) => {
  token.value = saved.token ?? "";
  port.value = saved.port ?? 8765;
});

document.getElementById("save").addEventListener("click", async () => {
  const value = Number(port.value);
  if (token.value.trim().length < 32 || !(value >= 1024 && value <= 65535)) {
    status.textContent = "Token o puerto no válidos.";
    return;
  }
  await chrome.storage.local.set({ token: token.value.trim(), port: value });
  status.textContent = "Guardado.";
});
