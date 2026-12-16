/* Runtime config for the Quantia console (docs/api-contract.md, "Runtime config").
   Empty values = the console runs on its in-page simulator.
   The hosting stack overwrites this file at deploy time with the real API and WebSocket URLs, e.g.
   window.QUANTIA_CONFIG = { apiBase: "https://abc123.execute-api.us-east-1.amazonaws.com/prod/", wsUrl: "wss://def456.execute-api.us-east-1.amazonaws.com/prod" }; */
window.QUANTIA_CONFIG = window.QUANTIA_CONFIG || { apiBase: "", wsUrl: "" };
