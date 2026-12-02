// Run with Node.js 22+ against an isolated local demo.
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { mkdtemp, readFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");

const demoUrl = process.env.VADAROD_BROWSER_URL || "http://127.0.0.1:8010";
const chromePath = process.env.VADAROD_CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";

async function until(check, label, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await delay(100);
  }
  throw new Error("Timed out: " + label);
}

async function connectBrowser(port) {
  const tabs = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
  const socket = new WebSocket(tabs.find((tab) => tab.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  let nextId = 0;
  const requests = new Map();
  const exceptions = [];
  socket.addEventListener("message", ({ data }) => {
    const entry = JSON.parse(data);
    if (entry.method === "Runtime.exceptionThrown") {
      exceptions.push(entry.params.exceptionDetails.exception?.description ?? entry.params.exceptionDetails.text);
    }
    if (!requests.has(entry.id)) return;
    const { resolve, reject, timer } = requests.get(entry.id);
    clearTimeout(timer);
    requests.delete(entry.id);
    if (entry.error) reject(new Error(entry.error.message));
    else resolve(entry.result);
  });
  function command(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => {
        requests.delete(id);
        reject(new Error("Browser did not respond: " + method));
      }, 10000);
      requests.set(id, { resolve, reject, timer });
      socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async function run(expression) {
    const result = await command("Runtime.evaluate", { expression, returnByValue: true });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    }
    return result.result.value;
  }
  return { command, run, exceptions, close: () => socket.close() };
}

async function smoke(browser) {
  const { command, run, exceptions } = browser;
  const select = (selector) => "document.querySelector(" + JSON.stringify(selector) + ")";
  const click = (selector) => run(select(selector) + ".click()");
  const hasText = (selector, text) => until(() => run(
    select(selector) + "?.textContent.replace(/\\s/g,' ').includes(" + JSON.stringify(text) + ")",
  ), selector + " contains " + text);
  async function go(hash) {
    await run("location.hash = " + JSON.stringify(hash));
    await until(() => run("!" + select("#" + hash) + ".hidden"), hash);
  }
  async function submit(selector, values, button) {
    await run(`(() => {
      const form = ${select(selector)};
      for (const [name, value] of Object.entries(${JSON.stringify(values)})) form.elements.namedItem(name).value = value;
      form.requestSubmit(${button ? "form.querySelector(" + JSON.stringify(button) + ")" : ""});
    })()`);
  }
  async function ask(message) {
    const input = select("#assistant textarea");
    await until(() => run("!" + input + ".readOnly"), "chat ready");
    await run(`(() => { const input = ${input}; input.value = ${JSON.stringify(message)}; input.form.requestSubmit(); })()`);
  }
  async function confirmAction(selector) {
    const status = selector + " [role=status]";
    await click(selector + " button");
    await hasText(status, "Демокод");
    const code = await run(select(status) + ".textContent.match(/\\d{4}/)[0]");
    await run(`(() => { const form = ${select(selector + " form")}; form.querySelector('input').value = ${JSON.stringify(code)}; form.requestSubmit(); })()`);
  }

  await command("Runtime.enable");
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await command("Page.navigate", { url: demoUrl + "/#assistant" });
  await until(() => run(select("#bank-accounts .account-row") + " !== null"), "bank data");
  await ask("Нужно выплатить зарплату всем сотрудникам");
  await hasText("#assistant", "За какой месяц");
  await ask("За ноябрь 2026");
  await hasText("#assistant .draft-preview", "6 390,00");
  await ask("Нет");
  await hasText("#assistant .draft-preview", "Действие отменено");

  await go("payroll");
  await submit("#payroll-form", { period: "2026-11" });
  const payroll = "#payroll [data-action-preview] .draft-preview";
  await hasText(payroll, "6 390,00");
  await confirmAction(payroll);
  await hasText("#payroll-history", "Выплачено");
  console.log("Payroll: clarification, refusal, manual approval and history.");

  await go("overview");
  await click("#overview [data-new-payment]");
  await until(() => run(select("#new-document") + ".open"), "payment form");
  const recipient = await run(select("#document-recipient") + ".options[1].value");
  assert(recipient);
  await submit("#document-form", {
    recipient, amount: "120", purpose: "Упаковка для браузерной проверки", minimum_remaining: "100",
  }, 'button[value="awaiting"]');
  await until(() => run(select("#details") + ".open"), "payment details");
  await hasText("#details-list", "Минимальный остаток");
  await click("#payment-action");
  await until(() => run(select("#sms-notification") + ".open"), "payment SMS");
  await click("#sms-banner");
  await click("#sms-enter");
  await click("#sms-confirm");
  await hasText("#details-status", "Демоплатёж проведён");
  await run(select("#details") + ".close()");
  console.log("Payment: manual form, session-bound SMS, confirmed debit.");

  await go("services");
  await submit('[data-action-form="exchange"]', { direction: "buy", target: "EUR", amount: "100" });
  const exchange = "#services [data-action-preview] .draft-preview";
  await hasText(exchange, "Демокурс");
  await confirmAction(exchange);
  await hasText(exchange, "выполнено в демобанке");
  await go("products");
  await submit('[data-action-form="card_status"]', { target: "card-4815", direction: "block" });
  const card = "#products [data-action-preview] .draft-preview";
  await hasText(card, "Блокировка карты");
  await click(card + " .action-controls button:last-child");
  await hasText(card, "Действие отменено");
  assert.equal(await run(select('[data-action-form="card_status"] [name="target"]') + ".value"), "card-4815");
  console.log("Products: confirmed currency exchange, edited and invalidated card preview.");

  await go("assistant");
  await until(() => run("!" + select("#chat-document") + ".hidden"), "OCR available");
  await command("DOM.enable");
  const { root } = await command("DOM.getDocument");
  const { nodeId } = await command("DOM.querySelector", { nodeId: root.nodeId, selector: "#chat-document-file" });
  await command("DOM.setFileInputFiles", { nodeId, files: [resolve("static/demo-invoice.png")] });
  await until(() => run("!" + select("#document-review") + ".hidden"), "OCR review", 45000);
  assert(await run(select("#document-text") + ".textContent.length > 10 && Boolean(" + select("#ocr-amount") + ".value)"));
  console.log("OCR: local image, reviewed text and amount.");

  for (const size of [{ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
    { width: 390, height: 844, deviceScaleFactor: 2, mobile: true }]) {
    await command("Emulation.setDeviceMetricsOverride", size);
    for (const hash of ["overview", "payments", "operations", "payroll", "products", "services", "other", "settings", "assistant"]) {
      await go(hash);
      assert(await run("document.documentElement.scrollWidth <= innerWidth + 1"), "Horizontal overflow: " + hash);
    }
  }
  assert.deepEqual(exceptions, []);
  console.log("No JavaScript exceptions or horizontal overflow in nine routes at 1440 and 390 px.");
}

async function main() {
  const profile = await mkdtemp(join(tmpdir(), "vadarod-browser-"));
  const chrome = spawn(chromePath, ["--headless=new", "--remote-debugging-port=0", "--no-first-run",
    "--disable-background-networking", "--user-data-dir=" + profile, "about:blank"],
  { windowsHide: true, stdio: "ignore" });
  let launchError;
  chrome.on("error", (error) => { launchError = error; });
  let browser;
  try {
    const active = await until(() => {
      if (launchError) throw launchError;
      return readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => null);
    }, "Chrome startup");
    browser = await connectBrowser(parseInt(active, 10));
    await smoke(browser);
  } finally {
    browser?.close();
    chrome.kill();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
