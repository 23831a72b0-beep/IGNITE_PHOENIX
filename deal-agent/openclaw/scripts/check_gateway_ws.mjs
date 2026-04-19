import WebSocket from "ws";

const url = process.env.OPENCLAW_GATEWAY_WS_URL || "ws://127.0.0.1:18789";
const timeoutMs = Number(process.env.OPENCLAW_WS_TIMEOUT_MS || 5000);

const ws = new WebSocket(url);
const timer = setTimeout(() => {
  console.error(`WebSocket timeout after ${timeoutMs}ms: ${url}`);
  ws.terminate();
  process.exit(1);
}, timeoutMs);

ws.on("open", () => {
  clearTimeout(timer);
  console.log(`WebSocket connection OK: ${url}`);
  ws.close();
});

ws.on("error", (err) => {
  clearTimeout(timer);
  console.error(`WebSocket connection failed: ${url}`);
  console.error(err.message);
  process.exit(1);
});

ws.on("close", (code, reason) => {
  if (code === 1000) {
    process.exit(0);
  }
  if (code !== 0) {
    console.error(`WebSocket closed with code=${code}, reason=${reason.toString()}`);
    process.exit(1);
  }
});
