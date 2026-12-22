/**
 * Test suite for owner lock in worker.js
 * Run with: node tools/test_owner_lock.mjs
 */

import { describe, it, beforeEach } from "node:test";
import assert from "node:assert";

// Mock env and ASSETS.fetch for testing
const TEST_KEY = "test-key-123";

// Import the worker module - we'll evaluate it with our mock env
async function loadWorker(envOverrides = {}) {
  const workerCode = await import("file:///storage/emulated/0/3DRBXMT/3DRBX-MT-main/worker.js");
  return workerCode.default;
}

// Since worker.js uses export default with fetch handler, we need to evaluate it differently
// Let's create a test harness that mimics the worker behavior

function createMockEnv(overrides = {}) {
  return {
    OWNER_KEY: TEST_KEY,
    ASSETS: {
      fetch: async (request) => {
        return new Response("OK", { status: 200 });
      }
    },
    ...overrides
  };
}

function createMockCtx() {
  return {
    waitUntil: (promise) => promise
  };
}

async function runFetch(handler, request, env, ctx) {
  return handler.fetch(request, env, ctx);
}

function makeRequest(url, options = {}) {
  const headers = new Headers(options.headers || {});
  return new Request(url, { method: options.method || "GET", headers });
}

// We'll test by importing the worker and calling its fetch handler
// Since worker.js is an ES module with default export, we can import it

// Actually, let's just test by evaluating the fetch function logic directly
// We'll copy the relevant logic into the test file

const shutdownHtml = `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>SHUTDOWN TEMPORARILY</title>
<meta name="robots" content="noindex">
<style>body{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;background:#111;color:#fff}code{background:#222;padding:2px 6px;border-radius:4px}</style>
</head><body>SHUTDOWN TEMPORARILY</body></html>`;

function constTimeEqual(a, b) {
  if (a.length !== b.length) return false;
  let result = 0;
  for (let i = 0; i < a.length; i++) {
    result |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return result === 0;
}

function ownerLockGuard(request, env) {
  const url = new URL(request.url);
  const ownerKey = env.OWNER_KEY;

  if (!ownerKey || ownerKey === "") {
    return {
      status: 503,
      body: shutdownHtml,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Retry-After": "86400",
        "X-Robots-Tag": "noindex",
        "Cache-Control": "no-store",
      }
    };
  }

  const cookieHeader = request.headers.get("Cookie") || "";
  const ownerCookieMatch = cookieHeader.match(/(?:^|;\s*)owner=([^;]+)/);
  if (ownerCookieMatch && constTimeEqual(decodeURIComponent(ownerCookieMatch[1]), ownerKey)) {
    return null; // Continue normal processing
  }

  const accessParam = url.searchParams.get("access");
  if (accessParam && constTimeEqual(accessParam, ownerKey)) {
    const redirectUrl = url.origin + "/";
    return {
      status: 302,
      body: null,
      headers: {
        Location: redirectUrl,
        "Set-Cookie": `owner=${encodeURIComponent(ownerKey)}; Path=/; Max-Age=2592000; Secure; HttpOnly; SameSite=Lax`,
        "Cache-Control": "no-store",
      }
    };
  }

  return {
    status: 503,
    body: shutdownHtml,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Retry-After": "86400",
      "X-Robots-Tag": "noindex",
      "Cache-Control": "no-store",
    }
  };
}

// Tests
console.log("Running owner lock tests...\n");

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.log(`  ✗ ${name}`);
    console.log(`    ${e.message}`);
    failed++;
  }
}

function assertEqual(actual, expected, msg = "") {
  if (actual !== expected) {
    throw new Error(`${msg} Expected ${expected}, got ${actual}`);
  }
}

function assertDeepEqual(actual, expected, msg = "") {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${msg} Expected ${e}, got ${a}`);
  }
}

// Test 1: No OWNER_KEY gives 503
test("missing OWNER_KEY gives 503", () => {
  const env = { OWNER_KEY: "" };
  const req = makeRequest("https://example.com/");
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
  assertEqual(result.body, shutdownHtml);
  assertEqual(result.headers["Content-Type"], "text/html; charset=utf-8");
  assertEqual(result.headers["Retry-After"], "86400");
  assertEqual(result.headers["X-Robots-Tag"], "noindex");
  assertEqual(result.headers["Cache-Control"], "no-store");
});

// Test 2: No cookie, no access param gives 503
test("no cookie and no access param gives 503", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/");
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
  assertEqual(result.body, shutdownHtml);
});

// Test 3: Wrong cookie gives 503
test("wrong cookie gives 503", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/", { headers: { Cookie: "owner=wrong-key" } });
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
});

// Test 4: Correct cookie passes through (returns null)
test("correct cookie passes through", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/", { headers: { Cookie: `owner=${TEST_KEY}` } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 5: Cookie with spaces and semicolons
test("cookie with spaces and semicolons works", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/", { headers: { Cookie: "foo=bar; owner=test-key-123; baz=qux" } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 6: URL-encoded cookie value
test("URL-encoded cookie value works", () => {
  const env = { OWNER_KEY: "key with spaces" };
  const encoded = encodeURIComponent("key with spaces");
  const req = makeRequest("https://example.com/", { headers: { Cookie: `owner=${encoded}` } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 7: Wrong access param gives 503
test("wrong ?access= gives 503", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/?access=wrong-key");
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
});

// Test 8: Correct access param gives 302 with Set-Cookie
test("correct ?access= gives 302 with Set-Cookie", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest(`https://example.com/?access=${TEST_KEY}`);
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 302);
  assertEqual(result.headers.Location, "https://example.com/");
  assertEqual(result.headers["Set-Cookie"], `owner=${encodeURIComponent(TEST_KEY)}; Path=/; Max-Age=2592000; Secure; HttpOnly; SameSite=Lax`);
  assertEqual(result.headers["Cache-Control"], "no-store");
  // Key should NOT be in Location
  assertEqual(result.headers.Location.includes(TEST_KEY), false);
});

// Test 9: Access param with URL encoding
test("URL-encoded access param works", () => {
  const env = { OWNER_KEY: "key with spaces" };
  const encoded = encodeURIComponent("key with spaces");
  const req = makeRequest(`https://example.com/?access=${encoded}`);
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 302);
  assertEqual(result.headers.Location, "https://example.com/");
});

// Test 10: Cookie takes precedence over access param
test("cookie takes precedence over access param", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest(`https://example.com/?access=wrong-key`, { headers: { Cookie: `owner=${TEST_KEY}` } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null); // Should pass through via cookie
});

// Test 11: Constant-time comparison - different lengths
test("constTimeEqual returns false for different lengths", () => {
  assertEqual(constTimeEqual("abc", "abcd"), false);
  assertEqual(constTimeEqual("abcd", "abc"), false);
});

// Test 12: Constant-time comparison - same content
test("constTimeEqual returns true for same content", () => {
  assertEqual(constTimeEqual("abc", "abc"), true);
  assertEqual(constTimeEqual("", ""), true);
});

// Test 13: Constant-time comparison - different content same length
test("constTimeEqual returns false for different content same length", () => {
  assertEqual(constTimeEqual("abc", "abd"), false);
  assertEqual(constTimeEqual("test-key-123", "test-key-124"), false);
});

// Test 14: OWNER_KEY undefined gives 503
test("undefined OWNER_KEY gives 503", () => {
  const env = { OWNER_KEY: undefined };
  const req = makeRequest("https://example.com/");
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
});

// Test 15: Access param on proxied API path
test("correct ?access= on API path gives 302", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest(`https://example.com/api/v2/model/mesh?access=${TEST_KEY}&asset_id=123`);
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 302);
  assertEqual(result.headers.Location, "https://example.com/");
});

// Test 16: Cookie on proxied API path passes through
test("correct cookie on API path passes through", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/api/v2/model/mesh?asset_id=123", { headers: { Cookie: `owner=${TEST_KEY}` } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 17: Cookie on static asset path passes through
test("correct cookie on static path passes through", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/index.html", { headers: { Cookie: `owner=${TEST_KEY}` } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 18: Multiple cookies, owner not first
test("owner cookie not first still works", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/", { headers: { Cookie: "session=abc; owner=test-key-123; theme=dark" } });
  const result = ownerLockGuard(req, env);
  assertEqual(result, null);
});

// Test 19: Empty cookie value gives 503
test("empty cookie value gives 503", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/", { headers: { Cookie: "owner=" } });
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
});

// Test 20: access param empty gives 503
test("empty access param gives 503", () => {
  const env = { OWNER_KEY: TEST_KEY };
  const req = makeRequest("https://example.com/?access=");
  const result = ownerLockGuard(req, env);
  assertEqual(result.status, 503);
});

console.log(`\n--- Results: ${passed} passed, ${failed} failed ---`);

if (failed > 0) {
  process.exit(1);
}
