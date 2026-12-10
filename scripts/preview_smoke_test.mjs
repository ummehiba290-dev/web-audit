import { chromium } from "playwright";

const url = process.env.PREVIEW_URL;
if (!url || !/^https:\/\//i.test(url)) throw new Error("PREVIEW_URL must be HTTPS.");

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
const errors = [];
page.on("pageerror", error => errors.push(error.message));
page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });

try {
  const response = await page.goto(url, { waitUntil: "domcontentloaded", timeout: 30000 });
  if (!response || response.status() >= 400) throw new Error("Preview returned an unsuccessful HTTP status.");
  const facts = await page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const viewport = document.querySelector('meta[name="viewport"]');
    const bodyText = (document.body?.innerText || "").replace(/\\s+/g, " ").trim();
    const title = (document.title || "").trim();
    const h1Text = (document.querySelector("h1")?.textContent || "").replace(/\\s+/g, " ").trim();
    return {
      title,
      h1Text,
      bodyTextLength: bodyText.length,
      bodyTextSample: bodyText.slice(0, 240),
      hasMain: Boolean(document.querySelector("main")),
      hasH1: Boolean(h1Text),
      hasViewport: Boolean(viewport),
      hasHorizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      ttfbMs: nav ? nav.responseStart - nav.requestStart : null
    };
  });

  const visibleText = (facts.title + " " + facts.h1Text + " " + facts.bodyTextSample).toLowerCase();
  const protectedPageMarkers = [
    "login – vercel", "login - vercel", "vercel authentication",
    "protected by vercel", "sign in to vercel", "continue with vercel"
  ];
  if (protectedPageMarkers.some(marker => visibleText.includes(marker))) {
    throw new Error("Preview is showing a Vercel login/protection page, not the generated client website.");
  }
  if (!facts.title || !facts.hasMain || !facts.hasH1 || !facts.hasViewport || facts.h1Text.length < 7 || facts.bodyTextLength < 250) {
    throw new Error("Preview failed real-site content checks (title, meaningful H1, main, viewport and body content are required).");
  }
  if (/your business|welcome \\| your business|login|sign in/i.test(facts.title) || /your business|a better way to move your business forward|login|sign in/i.test(facts.h1Text)) {
    throw new Error("Preview appears to contain a generic fallback or login page, not a client-specific website.");
  }
  if (facts.hasHorizontalOverflow) throw new Error("Preview has horizontal overflow at 390px mobile width.");
  if (facts.ttfbMs === null || facts.ttfbMs >= 200) throw new Error(`Preview TTFB gate failed: ${facts.ttfbMs}ms (target <200ms).`);
  if (errors.length) throw new Error("Browser errors: " + errors.slice(0, 5).join(" | "));
  console.log(JSON.stringify({ status: "PASS", ...facts, browserErrors: 0 }));
} finally {
  await browser.close();
}
