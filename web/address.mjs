/**
 * The address rules of the dashboard: under which names it answers, and what the page of another site gets.
 *
 * Node loads this file before Next.js (`node --import`: src/hypo_harness/webstack.py, the Dockerfile, package.json), so the rules stand before every answer of
 * the server: pages, /api/*, papers, files, errors and upgrades. The dashboard of dth has the same rules. tests/logic/test_address_logic.py checks them.
 */
import http from "node:http";
import { isIPv4, isIPv6 } from "node:net";

const setting = (name) => (process.env[`HPH_${name}`] ?? "").trim().toLowerCase();
const NAMES = ["localhost", setting("HOST"), ...setting("PUBLISHED_HOST").split(",").map((name) => name.trim())].filter(Boolean);
const NOT_THIS_NAME = "the dashboard answers at an address, as localhost and at the names in HPH_PUBLISHED_HOST: set HPH_PUBLISHED_HOST to the name you use (docs/DEPLOY_TRAEFIK.md)";
const NOT_THIS_PAGE = "data goes to the dashboard itself and to programs, not to a page of another site";

const HOST = /^(?:\[([^\][%]*)\]|([^\][:]*))(?::[0-9]+)?$/;
// a plain path whose first part is not `api` and not a file or tool of Next.js
const PAGE = /^\/(?!api(?:\/|$))(?:[a-z0-9][\w-]*(?:\/[\w-]+)*\/?)?$/i;

/** Why this request gets no answer, or null. `raw` is the list of header names and values as they came. */
function refusal(method, target, raw, upgrade) {
  const sent = (name) => raw.filter((_, i) => i % 2 === 1 && raw[i - 1].toLowerCase() === name).map((v) => v.toLowerCase());
  const hosts = sent("host");
  const [, six, name] = (hosts.length === 1 && HOST.exec(hosts[0])) || [];
  if (!(six === undefined ? isIPv4(name ?? "") || NAMES.includes(name) : isIPv6(six)) || !target.startsWith("/")) return NOT_THIS_NAME;
  const own = sent("origin").every((o) => /^https?:\/\//.test(o) && o.replace(/^https?:\/\//, "") === hosts[0]) && sent("sec-fetch-site").every((s) => s === "same-origin" || s === "none");
  const link = !upgrade && (method === "GET" || method === "HEAD") && PAGE.test(target.split("?")[0]);
  return own || link ? null : NOT_THIS_PAGE;
}

const emit = http.Server.prototype.emit;
http.Server.prototype.emit = function (event, req, out, ...rest) {
  const upgrade = event === "upgrade" || event === "connect";
  if (!upgrade && !["request", "checkContinue", "checkExpectation"].includes(event)) return emit.call(this, event, req, out, ...rest);
  const why = refusal(req.method, req.url, req.rawHeaders, upgrade);
  if (why === null) return emit.call(this, event, req, out, ...rest);
  if (upgrade) return out.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
  const api = /^\/api(?:\/|$)/i.test(req.url);
  const text = api ? JSON.stringify({ error: why }) : `${why}\n`;
  out.writeHead(403, { "Content-Type": `${api ? "application/json" : "text/plain"}; charset=utf-8`, "Content-Length": Buffer.byteLength(text), "Cache-Control": "no-store", Connection: "close" });
  return out.end(text);
};

globalThis[Symbol.for("hph.address.rules")] = true;      // src/instrumentation.ts: a server without them answers nothing
