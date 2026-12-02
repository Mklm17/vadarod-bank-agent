const views = [...document.querySelectorAll(".view")];
const navigation = [...document.querySelectorAll(".navigation a")];
const numberFormat = new Intl.NumberFormat("ru-BY", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dateFormat = new Intl.DateTimeFormat("ru-BY", { day: "numeric", month: "short", timeZone: "UTC" });
const search = document.querySelector("#operation-search");
const direction = document.querySelector("#operation-direction");
const dateFrom = document.querySelector("#operation-from");
const dateTo = document.querySelector("#operation-to");
const exportStatement = document.querySelector("#export-statement");
const statementAccount = document.querySelector("#statement-account");
const accountCurrency = document.querySelector("#account-currency");
const accountsList = document.querySelector("#bank-accounts");
const currencyRates = document.querySelector("#currency-rates");
const rateButtons = [...document.querySelectorAll("#open-rates, [data-open-rates]")];
const paymentFilter = document.querySelector("#payment-filter");
const paymentSearch = document.querySelector("#payment-search");
const operationSummary = document.querySelector("#operation-summary");
const newPaymentButtons = [...document.querySelectorAll("[data-new-payment]")];
const newDocument = document.querySelector("#new-document");
const documentForm = document.querySelector("#document-form");
const documentStatus = document.querySelector("#document-status");
const recipientMode = document.querySelector("#recipient-mode");
const directoryRecipient = document.querySelector("#document-recipient");
const documentType = document.querySelector("#document-type");
documentType.addEventListener("change", () => {
  const type = bankState?.payment_types?.find((item) => item.id === documentType.value);
  if (type) documentForm.elements.purpose.value = type.purpose;
});
const manualFields = document.querySelector("#manual-fields");
const manualInputs = [...manualFields.querySelectorAll("input")];
const closeDocument = document.querySelector("#close-document");
const bankError = document.querySelector("#bank-error");
const retry = document.querySelector("#bank-retry");
const accountDetailButtons = [...document.querySelectorAll("#account-details, [data-account-details]")];
const hideBalances = document.querySelector("#hide-account-balances");
const assistantLauncher = document.querySelector("#assistant-launcher");
const dialog = document.querySelector("#details");
const detailsTitle = document.querySelector("#details-title");
const detailsList = document.querySelector("#details-list");
const detailsStatus = document.querySelector("#details-status");
const paymentAction = document.querySelector("#payment-action");
const cancelPayment = document.querySelector("#cancel-payment");
const closeDetails = document.querySelector("#close-details");
const statusNames = { draft: "Черновик", awaiting: "На подписи", completed: "Проведён", cancelled: "Отменён" };
const smsPanel = document.querySelector("#sms-panel");
const smsInput = document.querySelector("#sms-input");
const smsSend = document.querySelector("#sms-send");
const smsConfirm = document.querySelector("#sms-confirm");
const smsStatus = document.querySelector("#sms-status");
const smsCountdown = document.querySelector("#sms-countdown");
const smsEnter = document.querySelector("#sms-enter");
const smsEntry = document.querySelector("#sms-entry");
const failureMode = document.querySelector("#failure-mode");
const failureStatus = document.querySelector("#failure-status");
const smsNotification = document.querySelector("#sms-notification");
const smsNotificationCode = document.querySelector("#sms-notification-code");
const smsBanner = document.querySelector("#sms-banner");
const smsPhoneTime = document.querySelector("#sms-phone-time");
const actionDialog = document.querySelector("#action-dialog");
const actionForm = document.querySelector("#action-form");
const actionFields = document.querySelector("#action-fields");
const actionTitle = document.querySelector("#action-title");
const actionSubmit = document.querySelector("#action-submit");
const actionStatus = document.querySelector("#action-status");
let actionHandler = null;

function demoSession() {
  try {
    let value = localStorage.getItem("vadarod-demo-session");
    if (!value || !/^[A-Za-z0-9-]{8,64}$/.test(value)) {
      value = crypto.randomUUID();
      localStorage.setItem("vadarod-demo-session", value);
    }
    return value;
  } catch {
    return "anonymous";
  }
}

const sessionId = demoSession();

function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers ?? {});
  headers.set("X-Demo-Session", sessionId);
  return fetch(url, { ...options, headers });
}

async function postJson(url, body, method = "POST") {
  const response = await apiFetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(10000),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Операция не выполнена.");
  return result;
}

function parseAmountMinor(value) {
  const normalized = String(value).trim().replace(/\s/g, "").replace(",", ".");
  if (!/^\d{1,9}(?:\.\d{1,2})?$/.test(normalized) || Number(normalized) <= 0) return null;
  return Math.round(Number(normalized) * 100);
}

function amountInput(name, label, value = "", required = true) {
  const wrapper = element("label", "", label);
  const input = element("input");
  input.name = name;
  input.inputMode = "decimal";
  input.placeholder = "0,00";
  input.required = required;
  input.value = value;
  wrapper.append(input);
  return wrapper;
}

function textInput(name, label, value = "", { required = true, pattern = "", placeholder = "", type = "text" } = {}) {
  const wrapper = element("label", "", label);
  const input = element("input");
  input.type = type;
  input.name = name;
  input.value = value;
  input.required = required;
  input.maxLength = 120;
  if (pattern) input.pattern = pattern;
  if (placeholder) input.placeholder = placeholder;
  wrapper.append(input);
  return wrapper;
}

function selectInput(name, label, choices, value = "") {
  const wrapper = element("label", "", label);
  const select = element("select");
  select.name = name;
  for (const [optionValue, optionLabel] of choices) {
    const option = element("option", "", optionLabel);
    option.value = optionValue;
    select.append(option);
  }
  select.value = value;
  wrapper.append(select);
  return wrapper;
}

function openAction(title, buttonText, fields, handler) {
  actionTitle.textContent = title;
  actionSubmit.textContent = buttonText;
  actionFields.replaceChildren(...fields);
  actionStatus.textContent = "";
  actionHandler = handler;
  actionDialog.showModal();
}

actionForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!actionHandler || actionSubmit.disabled) return;
  actionSubmit.disabled = true;
  actionStatus.textContent = "Обрабатываем запрос…";
  try {
    await actionHandler(new FormData(actionForm));
  } catch (error) {
    actionStatus.textContent = error instanceof Error ? error.message : "Операция не выполнена.";
  } finally {
    actionSubmit.disabled = false;
  }
});
let bankState;
try {
  hideBalances.checked = localStorage.getItem("vadarod-hide-balances") === "yes";
} catch {
  // The setting can still be changed for the current page.
}

function showView(focus = false) {
  const hash = location.hash.slice(1);
  if (hash === "content") return;
  const target = views.find((view) => view.id === hash) ?? views[0];
  for (const view of views) view.hidden = view !== target;
  assistantLauncher.hidden = target.id === "assistant";
  for (const link of navigation) {
    if (link.dataset.view === target.id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (focus) {
    target.querySelector("h1").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

showView();
window.addEventListener("hashchange", () => showView(true));

const storiesTrack = document.querySelector("#feature-stories-track");
if (storiesTrack) {
  const storiesProgress = document.querySelector(".stories-progress");
  const storiesPrevious = document.querySelector("[data-stories-prev]");
  const storiesNext = document.querySelector("[data-stories-next]");
  const updateStoriesControls = () => {
    const maxScroll = Math.max(0, storiesTrack.scrollWidth - storiesTrack.clientWidth);
    const progress = maxScroll ? Math.round(storiesTrack.scrollLeft / maxScroll * 100) : 100;
    storiesProgress.style.setProperty("--stories-progress", progress + "%");
    storiesProgress.setAttribute("aria-valuenow", String(progress));
    storiesPrevious.disabled = storiesTrack.scrollLeft <= 1;
    storiesNext.disabled = storiesTrack.scrollLeft >= maxScroll - 1;
  };
  const scrollStories = (direction) => {
    const card = storiesTrack.querySelector(".story-card");
    const distance = card ? card.getBoundingClientRect().width + 9 : storiesTrack.clientWidth * .8;
    storiesTrack.scrollBy({
      left: distance * direction,
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
  };
  storiesPrevious.addEventListener("click", () => scrollStories(-1));
  storiesNext.addEventListener("click", () => scrollStories(1));
  storiesTrack.addEventListener("scroll", updateStoriesControls, { passive: true });
  window.addEventListener("resize", updateStoriesControls);
  requestAnimationFrame(updateStoriesControls);
}

function element(tag, classes, text) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  const use = document.createElementNS(namespace, "use");
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#icon-" + name);
  svg.append(use);
  return svg;
}

function formatAmount(amountMinor) {
  return numberFormat.format(Math.abs(amountMinor) / 100);
}

function formatDate(date) {
  return dateFormat.format(new Date(date));
}

function showDetails(title, fields) {
  detailsTitle.textContent = title;
  detailsList.replaceChildren();
  for (const [label, value] of fields) {
    const definition = element("dd");
    if (value instanceof Node) definition.append(value);
    else definition.textContent = value;
    detailsList.append(element("dt", "", label), definition);
  }
  detailsStatus.textContent = "";
  paymentAction.hidden = true;
  paymentAction.onclick = null;
  cancelPayment.hidden = true;
  cancelPayment.onclick = null;
  if (!dialog.open) dialog.showModal();
}

function operationRow(operation, currency, accountReference) {
  const incoming = operation.amount_minor > 0;
  const row = element("div", "ledger-row");
  const marker = element("span", incoming ? "row-icon incoming" : "row-icon");
  marker.append(icon(incoming ? "in" : "out"));
  const name = element("span", "row-main");
  name.append(element("strong", "", operation.name), element("span", "", operation.purpose));
  const date = element("span", "row-meta", formatDate(operation.date) + " · " + operation.category);
  const sign = incoming ? "+" : "−";
  const amount = element("strong", incoming ? "row-amount incoming" : "row-amount", sign + formatAmount(operation.amount_minor) + " ");
  amount.append(element("small", "", currency));
  row.append(marker, name, date, amount);
  row.tabIndex = 0;
  row.setAttribute("role", "button");
  row.setAttribute("aria-label", `${operation.name}: ${operation.purpose}, ${formatAmount(operation.amount_minor)} ${currency}`);
  row.addEventListener("click", () => showOperation(operation, currency, accountReference));
  row.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      showOperation(operation, currency, accountReference);
    }
  });
  return row;
}

function renderOperations(container, items, currency = bankState.account.currency, accountReference = bankState.account.reference) {
  if (!items.length) {
    container.replaceChildren(element("p", "empty-state", "По этому запросу операций нет."));
    return;
  }
  container.replaceChildren(...items.map((item) => operationRow(item, currency, accountReference)));
}

function showOperation(operation, currency, accountReference) {
  resetSms();
  smsPanel.hidden = true;
  const incoming = operation.amount_minor > 0;
  showDetails("Операция по счёту", [
    ["Дата", formatDate(operation.date)],
    ["Счёт", accountReference],
    ["Контрагент", operation.name],
    ["Назначение", operation.purpose],
    ["Категория", operation.category],
    ["Сумма", (incoming ? "+" : "−") + formatAmount(operation.amount_minor) + " " + currency],
  ]);
  if (!incoming) {
    paymentAction.hidden = false;
    paymentAction.textContent = "Повторить платёж";
    paymentAction.classList.add("secondary");
    paymentAction.classList.remove("primary");
    paymentAction.onclick = () => {
      dialog.close();
      openPaymentForm({ name: operation.name, amountMinor: Math.abs(operation.amount_minor), purpose: operation.purpose });
    };
  }
}

function selectedStatementAccount() {
  return bankState.accounts.find((account) => account.reference === statementAccount.value) ?? bankState.account;
}

function filteredOperations() {
  const query = search.value.trim().toLocaleLowerCase("ru");
  const account = selectedStatementAccount();
  const operations = bankState.other_operations[account.reference] ?? bankState.operations;
  return operations.filter((operation) => {
    const matchesText = [operation.name, operation.category, operation.purpose]
      .some((value) => value.toLocaleLowerCase("ru").includes(query));
    const matchesDirection = direction.value === "all" ||
      direction.value === (operation.amount_minor > 0 ? "incoming" : "outgoing");
    const matchesDate = (!dateFrom.value || operation.date >= dateFrom.value) &&
      (!dateTo.value || operation.date <= dateTo.value);
    return matchesText && matchesDirection && matchesDate;
  });
}

function filterOperations() {
  if (!bankState) return;
  const list = filteredOperations();
  exportStatement.disabled = !list.length;
  const currency = selectedStatementAccount().currency;
  const incoming = list.reduce((sum, item) => sum + Math.max(item.amount_minor, 0), 0);
  const outgoing = list.reduce((sum, item) => sum + Math.max(-item.amount_minor, 0), 0);
  const summary = element("div", "operation-totals");
  summary.append(
    dataRow("Поступило", `${list.filter((item) => item.amount_minor > 0).length} операций`, formatAmount(incoming) + " " + currency),
    dataRow("Списано", `${list.filter((item) => item.amount_minor < 0).length} операций`, formatAmount(outgoing) + " " + currency),
    dataRow("Итог", `Операций: ${list.length}`, (incoming >= outgoing ? "+" : "−") + formatAmount(Math.abs(incoming - outgoing)) + " " + currency),
  );
  operationSummary.replaceChildren(summary);
  renderOperations(document.querySelector("#all-operations"), list, currency, selectedStatementAccount().reference);
}

function csvText(text) {
  const safe = /^[=+@\-\s]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

exportStatement.addEventListener("click", () => {
  const rows = filteredOperations().map((item) => [
    item.date,
    csvText(item.name),
    csvText(item.purpose),
    csvText(item.category),
    (item.amount_minor / 100).toFixed(2).replace(".", ","),
    selectedStatementAccount().currency,
  ].join(";"));
  const csv = ["Дата;Контрагент;Назначение;Категория;Сумма;Валюта", ...rows].join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "statement.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

function renderPayment(payment) {
  const revision = bankState.revision;
  const row = element("div", "payment-row");
  const marker = element("span", "row-icon");
  marker.append(icon("document"));
  const description = element("div");
  const label = element("div", "row-main");
  label.append(element("strong", "", payment.name), element("span", "", "№ " + payment.id + " · " + formatDate(payment.date)));
  description.append(label, element("span", "payment-state " + payment.status, statusNames[payment.status]));
  const amount = formatAmount(payment.amount_minor) + " " + bankState.account.currency;
  const open = element("button", "button secondary", "Детали");
  open.type = "button";
  open.setAttribute("aria-label", "Детали поручения № " + payment.id);
  open.addEventListener("click", () => showPayment(payment, "", revision));
  row.append(marker, description, element("strong", "row-amount", amount), open);
  return row;
}

function showPayment(payment, notice = "", revision = bankState.revision) {
  if (revision !== bankState.revision) {
    showDetails("Поручение из предыдущей сессии", [
      ["Что сделать", "Откройте актуальное поручение в разделе «Расчёты»."],
    ]);
    return;
  }
  const { account } = bankState;
  const paymentStatus = element("span", "payment-status " + payment.status, statusNames[payment.status]);
  showDetails("Платёжное поручение № " + payment.id, [
    ["Статус", paymentStatus],
    ["Счёт списания", account.reference],
    ["Сумма", formatAmount(payment.amount_minor) + " " + account.currency],
    ["Назначение", payment.purpose],
    ["Получатель", payment.name],
    ["Счёт получателя", payment.reference],
    ["УНП", payment.unp],
    ["БИК", payment.bic],
    ...(payment.minimum_remaining ? [["Минимальный остаток", formatAmount(payment.minimum_remaining) + " BYN"]] : []),
  ]);
  const awaiting = payment.status === "awaiting";
  if (payment.similar_payment_date) {
    const warning = "Похожее списание было " + formatDate(payment.similar_payment_date) + ". Проверьте сумму и получателя.";
    notice = notice ? notice + " " + warning : warning;
  }
  const draft = payment.status === "draft";
  const completed = payment.status === "completed";
  detailsStatus.textContent = notice || (awaiting ? "Списание произойдёт только после ввода кода из СМС." : "");
  resetSms();
  smsPanel.hidden = true;
  paymentAction.disabled = false;
  paymentAction.hidden = payment.status === "cancelled";
  if (awaiting) startSms(payment.id, revision);
  paymentAction.textContent = draft ? "На подпись" : awaiting ? "Подтвердить" : "Повторить платёж";
  paymentAction.onclick = () => {
    if (draft) return updatePayment(payment.id, "submit", revision);
    if (awaiting) return sendSms();
    return updatePayment(payment.id, "repeat", revision);
  };
  cancelPayment.hidden = !awaiting && !draft;
  cancelPayment.onclick = () => updatePayment(payment.id, "cancel", revision);
  paymentAction.classList.toggle("primary", !completed);
  paymentAction.classList.toggle("secondary", completed);
  closeDetails.classList.toggle("primary", completed);
  closeDetails.classList.toggle("secondary", !completed);
  paymentAction.style.order = completed ? "2" : "1";
  cancelPayment.style.order = "2";
  closeDetails.style.order = completed ? "1" : "3";
}

let smsTimer = null;
let smsState = { paymentId: null, expiresAt: 0, resendAt: 0, popupTimer: null };
const smsInbox = {};

function resetSms() {
  if (smsTimer) clearInterval(smsTimer);
  if (smsState.popupTimer) clearTimeout(smsState.popupTimer);
  smsTimer = null;
  smsState = { paymentId: null, expiresAt: 0, resendAt: 0, popupTimer: null, receivedCode: "" };
  if (smsNotification.open) smsNotification.close();
  smsEnter.hidden = true;
  smsEntry.hidden = true;
  smsInput.value = "";
  smsStatus.textContent = "";
  smsCountdown.textContent = "";
  smsSend.disabled = true;
  smsSend.textContent = "Отправить код повторно";
  smsConfirm.disabled = true;
}

function startSms(paymentId, revision) {
  smsState.paymentId = paymentId;
  smsState.revision = revision;
  smsTimer = setInterval(tickSms, 1000);
  const message = smsInbox[paymentId];
  if (!message || message.revision !== revision || Date.now() >= message.expiresAt) return;
  smsState.expiresAt = message.expiresAt;
  smsState.resendAt = message.resendAt;
  paymentAction.hidden = true;
  smsPanel.hidden = false;
  smsStatus.textContent = "Код отправлен.";
  tickSms();
  const wait = message.arrivesAt - Date.now();
  if (wait > 0) {
    smsState.popupTimer = setTimeout(() => showSmsNotification(message.code), wait);
  } else {
    smsState.receivedCode = message.code;
    smsEnter.hidden = false;
  }
}

function tickSms() {
  const now = Date.now();
  const resendLeft = Math.max(0, Math.ceil((smsState.resendAt - now) / 1000));
  smsSend.disabled = resendLeft > 0;
  smsSend.textContent = resendLeft > 0 ? "Повторно через " + resendLeft + " с" : "Отправить код повторно";
  if (!smsState.expiresAt) return;
  const expireLeft = Math.max(0, Math.ceil((smsState.expiresAt - now) / 1000));
  if (expireLeft === 0) {
    smsCountdown.textContent = "Срок действия кода истёк";
    smsConfirm.disabled = true;
    return;
  }
  const minutes = Math.floor(expireLeft / 60);
  const seconds = String(expireLeft % 60).padStart(2, "0");
  smsCountdown.textContent = "Код действует " + minutes + ":" + seconds;
  smsConfirm.disabled = !/^\d{4}$/.test(smsInput.value.trim());
}

function paymentFetch(id, action, revision, options = {}) {
  const headers = new Headers(options.headers ?? {});
  if (revision) headers.set("X-Demo-Bank-Revision", revision);
  return apiFetch("/api/payments/" + encodeURIComponent(id) + "/" + action, {
    ...options, headers, method: "POST", signal: AbortSignal.timeout(10000),
  });
}

async function handleStalePayment(response) {
  if (response.status !== 404 && response.status !== 412) return false;
  resetSms();
  smsPanel.hidden = true;
  paymentAction.hidden = true;
  cancelPayment.hidden = true;
  detailsStatus.textContent = "Поручение больше недоступно. Откройте актуальное поручение в разделе «Расчёты».";
  await loadBank();
  return true;
}

async function sendSms() {
  if (!smsState.paymentId) return;
  const requestState = smsState;
  smsSend.disabled = true;
  paymentAction.disabled = true;
  smsStatus.textContent = "Отправляем код...";
  try {
    const response = await paymentFetch(smsState.paymentId, "sms", smsState.revision);
    if (smsState !== requestState) return;
    if (await handleStalePayment(response)) return;
    const result = await response.json();
    if (smsState !== requestState) return;
    if (!response.ok) {
      smsPanel.hidden = false;
      smsStatus.textContent = typeof result.detail === "string" ? result.detail : "Не удалось отправить код.";
      paymentAction.disabled = false;
      return;
    }
    const now = Date.now();
    paymentAction.hidden = true;
    paymentAction.disabled = false;
    smsState.receivedCode = "";
    smsEnter.hidden = true;
    smsInput.value = "";
    smsEntry.hidden = true;
    smsState.expiresAt = now + result.expires_in * 1000;
    smsState.resendAt = now + result.resend_after * 1000;
    smsPanel.hidden = false;
    smsStatus.textContent = "Код отправлен.";
    tickSms();
    const delay = 3000 + Math.random() * 4000;
    smsInbox[smsState.paymentId] = {
      revision: smsState.revision,
      code: result.code,
      arrivesAt: now + delay,
      expiresAt: smsState.expiresAt,
      resendAt: smsState.resendAt,
    };
    if (smsState.popupTimer) clearTimeout(smsState.popupTimer);
    smsState.popupTimer = setTimeout(() => showSmsNotification(result.code), delay);
  } catch {
    if (smsState !== requestState) return;
    smsPanel.hidden = false;
    smsStatus.textContent = "Не удалось получить ответ банка. Повторите попытку.";
    paymentAction.disabled = false;
  }
}

async function confirmWithCode() {
  const code = smsInput.value.trim();
  if (!/^\d{4}$/.test(code)) {
    smsStatus.textContent = "Введите четыре цифры из СМС.";
    smsInput.focus();
    return;
  }
  smsConfirm.disabled = true;
  const requestState = smsState;
  smsStatus.textContent = "Проверяем код...";
  try {
    const response = await paymentFetch(smsState.paymentId, "confirm", smsState.revision, {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    });
    if (smsState !== requestState) return;
    if (await handleStalePayment(response)) return;
    const result = await response.json();
    if (smsState !== requestState) return;
    if (!response.ok) {
      smsStatus.textContent = typeof result.detail === "string" ? result.detail : "Не удалось подтвердить платёж.";
      smsConfirm.disabled = false;
      return;
    }
    delete smsInbox[smsState.paymentId];
    await loadBank();
    if (smsState === requestState) showPayment(result, "Платёж проведён по коду из СМС.", requestState.revision);
  } catch {
    if (smsState !== requestState) return;
    smsStatus.textContent = "Не удалось получить ответ банка. Повторите попытку.";
    smsConfirm.disabled = false;
  }
}

function showSmsNotification(code) {
  smsState.receivedCode = code;
  smsEnter.hidden = false;
  smsNotificationCode.textContent = code;
  smsPhoneTime.textContent = "сейчас";
  if (!smsNotification.open) smsNotification.showModal();
  if (smsState.popupTimer) clearTimeout(smsState.popupTimer);
  smsState.popupTimer = setTimeout(() => smsNotification.close(), 20000);
}

smsBanner.addEventListener("click", () => smsNotification.close());
smsEnter.addEventListener("click", () => {
  if (!smsState.receivedCode) return;
  if (smsNotification.open) smsNotification.close();
  smsEntry.hidden = false;
  smsInput.value = smsState.receivedCode;
  smsInput.dispatchEvent(new Event("input"));
  smsConfirm.focus();
});
smsSend.addEventListener("click", sendSms);
smsConfirm.addEventListener("click", confirmWithCode);
smsInput.addEventListener("input", () => {
  smsInput.value = smsInput.value.replace(/\D/g, "").slice(0, 4);
  smsConfirm.disabled = !/^\d{4}$/.test(smsInput.value) || !smsState.expiresAt || Date.now() >= smsState.expiresAt;
});
smsInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    if (!smsConfirm.disabled) confirmWithCode();
  }
});
dialog.addEventListener("close", resetSms);

dialog.addEventListener("cancel", (event) => {
  if (closeDetails.disabled) event.preventDefault();
});

async function updatePayment(id, action, revision) {
  paymentAction.disabled = true;
  cancelPayment.disabled = true;
  closeDetails.disabled = true;
  detailsStatus.textContent = "Обновляем поручение…";

  try {
    const response = await paymentFetch(id, action, revision);
    if (await handleStalePayment(response)) return;
    const payment = await response.json();
    if (!response.ok) {
      detailsStatus.textContent = payment.detail || "Не удалось обновить поручение.";
      return;
    }

    await loadBank();
    const notices = {
      repeat: "Черновик готов. Проверьте сумму и реквизиты перед подтверждением.",
      submit: "Поручение на подписи. Для проведения введите код из СМС.",
      cancel: "Платёж отменён.",
    };
    showPayment(payment, notices[action]);
  } catch {
    detailsStatus.textContent = "Не удалось получить ответ банка. Повторите попытку.";
  } finally {
    paymentAction.disabled = false;
    cancelPayment.disabled = false;
    closeDetails.disabled = false;
    closeDetails.focus();
  }
}

async function loadBank() {
  retry.disabled = true;
  try {
    const response = await apiFetch("/api/bank", { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw new Error("Bank request failed");
    renderBank(await response.json());
  } catch {
    bankError.hidden = false;
    for (const id of ["recent-operations", "all-operations", "payment-list"]) {
      document.getElementById(id).replaceChildren(element("p", "empty-state", "Данные недоступны."));
    }
  } finally {
    retry.disabled = false;
  }
}

function renderBank(state) {
  bankState = state;
  const { account, operations, payments } = state;
  document.querySelector("#minimum-balance-status").textContent = "Минимальный остаток на расчётном счёте: "
    + formatAmount(state.minimum_balance_minor ?? 0) + " BYN";
  document.querySelector("[data-owner]").textContent = account.owner;
  renderMainBalance();
  document.querySelector("[data-balance] small").textContent = account.currency;
  document.querySelector("#account-ending").textContent = "•• " + account.reference.slice(-4);
  for (const button of accountDetailButtons) button.disabled = false;
  for (const button of newPaymentButtons) button.disabled = false;
  for (const button of rateButtons) button.disabled = false;
  for (const id of ["#overview-transfer", "#payments-transfer", "#rates-transfer", "#employee-add", "#payroll-submit", "#counterparty-add", "#copy-organization"]) {
    const button = document.querySelector(id);
    if (button) button.disabled = false;
  }
  const previous = statementAccount.value;
  statementAccount.replaceChildren(...state.accounts.map((entry) => {
    const option = element("option", "", entry.currency + " · " + entry.reference);
    option.value = entry.reference;
    return option;
  }));
  if (state.accounts.some((entry) => entry.reference === previous)) statementAccount.value = previous;
  renderAccounts();
  renderPayroll();
  renderProducts();
  renderPartners();
  renderOrganization();
  const pending = payments.filter((payment) => payment.status === "awaiting").length;
  document.querySelector("#payment-note").textContent = pending
    ? "Ожидают подтверждения: " + pending
    : "Платёжные поручения";
  renderOperations(document.querySelector("#recent-operations"), operations.slice(0, 3), account.currency, account.reference);
  filterOperations();
  filterPayments();
  bankError.hidden = true;
}

function renderMainBalance() {
  document.querySelector("[data-balance] span").textContent = hideBalances.checked
    ? "••••"
    : formatAmount(bankState.account.balance_minor);
}

hideBalances.addEventListener("change", () => {
  try {
    localStorage.setItem("vadarod-hide-balances", hideBalances.checked ? "yes" : "no");
  } catch {
    // Keep the setting for the current page when storage is not available.
  }
  if (bankState) {
    renderMainBalance();
    renderAccounts();
  }
});

async function loadFailureMode() {
  try {
    const response = await apiFetch("/api/demo/failure", { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw new Error("Failure mode request failed");
    const result = await response.json();
    failureMode.checked = result.enabled;
    failureStatus.textContent = result.enabled
      ? "Режим сбоя включён: API отвечает ошибкой 500."
      : "";
  } catch {
    failureStatus.textContent = "Не удалось получить состояние режима сбоя.";
  }
}

async function setDemoFailureMode(enabled) {
  const response = await apiFetch("/api/demo/failure", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
    signal: AbortSignal.timeout(10000),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : "Не удалось переключить режим сбоя.");
  }
  failureMode.checked = result.enabled;
  failureStatus.textContent = result.enabled
    ? "Режим сбоя включён: API отвечает ошибкой 500."
    : "Режим сбоя выключен.";
  return result.enabled;
}

failureMode.addEventListener("change", async () => {
  failureMode.disabled = true;
  try {
    await setDemoFailureMode(failureMode.checked);
    await loadBank();
  } catch {
    failureMode.checked = !failureMode.checked;
    failureStatus.textContent = "Не удалось переключить режим сбоя.";
  } finally {
    failureMode.disabled = false;
  }
});

loadFailureMode();

function dataRow(title, meta, value, badge, actions) {
  const row = element("div", "data-row");
  const main = element("div", "data-main");
  main.append(element("strong", "", title));
  if (meta) main.append(element("span", "", meta));
  row.append(main);
  if (badge) row.append(element("span", "data-badge", badge));
  if (value) row.append(element("strong", "data-value", value));
  if (actions) row.append(actions);
  return row;
}

function financeRow(row, iconName) {
  row.classList.add("finance-row");
  const visual = element("span", "product-3d-icon");
  visual.append(icon(iconName));
  row.insertBefore(visual, row.firstChild);
  return row;
}

function actionButton(label, handler, variant = "secondary") {
  const button = element("button", "button " + variant, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function actionGroup(...buttons) {
  const group = element("span", "data-actions");
  group.append(...buttons);
  return group;
}

function renderPayroll() {
  const payroll = bankState.payroll;
  if (!payroll) return;
  const employees = payroll.employees ?? [];
  const included = employees.filter((employee) => employee.included);
  const total = included.reduce((sum, employee) => sum + employee.amount_minor, 0);
  const payrollStatus = {
    draft: "Черновик",
    awaiting: "На подписи",
    completed: "Выплачен",
  }[payroll.status] ?? "Не сформирован";
  const submitButton = document.querySelector("#payroll-submit");
  submitButton.disabled = included.length === 0 || payroll.status !== "draft";
  document.querySelector("#payroll-summary").replaceChildren(
    dataRow(payroll.registry, `Включено: ${included.length} из ${employees.length} · выплата 5-го числа`, formatAmount(total) + " BYN", payrollStatus),
  );
  document.querySelector("#payroll-history").replaceChildren(...(payroll.history ?? []).map((payout) =>
    dataRow("Зарплата за " + payout.period, "Сотрудников: " + payout.employee_count + " · " + formatDate(payout.date),
      formatAmount(payout.amount_minor) + " BYN", "Выплачено"),
  ));
  document.querySelector("#employee-list").replaceChildren(...employees.map((employee) =>
    dataRow(
      employee.number + ". " + employee.name,
      `${employee.position} · ${employee.department} · ${employee.pay_type} · с ${formatDate(employee.hire_date)} · оклад ${formatAmount(employee.base_minor)} + премия ${formatAmount(employee.bonus_minor)} − удержания ${formatAmount(employee.deduction_minor)} BYN · ${employee.note} · ${employee.payout_account}`,
      formatAmount(employee.amount_minor) + " BYN",
      employee.included ? "В реестре" : "Исключён",
      actionGroup(actionButton("Изменить", () => editEmployee(employee))),
    )
  ));
  document.querySelector("#certificate-list").replaceChildren(...(payroll.certificates ?? []).map((certificate) =>
    dataRow(certificate.title, certificate.document + " · действительна до " + formatDate(certificate.valid_until), "", certificate.status)
  ));
  const project = payroll.salary_project_info;
  if (!project) return;
  document.querySelector("#salary-project").replaceChildren(
    dataRow(payroll.salary_project, project.bank + " · день выплаты: " + project.payout_day, "", project.status),
    dataRow("Сотрудники в проекте", project.note, String(payroll.employees.length)),
  );
}

function renderProducts() {
  fillActionOptions("card_status", bankState.cards ?? [], (row) => row.number + " · " + row.status);
  fillActionOptions("loan_repayment", (bankState.credits ?? []).filter((row) => row.outstanding_minor > 0),
    (row) => row.id + " · " + row.product);
  const cardRows = (bankState.cards ?? []).map((card) =>
    dataRow(
      card.title + " " + card.number,
      card.holder + " · счёт " + card.reference + " · действует до " + card.expires,
      formatAmount(card.limit_minor) + " " + card.currency,
      card.status,
      actionGroup(
        actionButton(card.status === "Активна" ? "Заблокировать" : "Разблокировать", () => toggleCard(card)),
        actionButton("Лимит", () => editCardLimit(card)),
      ),
    )
  );
  for (const row of cardRows) financeRow(row, "card");
  document.querySelector("#card-list").replaceChildren(...cardRows);
  const creditRows = (bankState.credits ?? []).map((credit) =>
    dataRow(
      credit.product,
      credit.id + " · " + credit.rate + " · до " + formatDate(credit.maturity) + " · " + credit.purpose,
      formatAmount(credit.outstanding_minor) + " из " + formatAmount(credit.amount_minor) + " BYN",
      credit.status,
      credit.status === "Действующий"
        ? actionGroup(actionButton("Внести платёж", () => payCreditDialog(credit)))
        : null,
    )
  );
  for (const row of creditRows) financeRow(row, "credit");
  document.querySelector("#credit-list").replaceChildren(...creditRows);
  const creditOffers = (bankState.credit_offers ?? []).map((offer) =>
    dataRow(offer.title, offer.limit + " · " + offer.rate + " · " + offer.term + " · " + offer.security + ". " + offer.note)
  );
  for (const row of creditOffers) financeRow(row, "invest");
  document.querySelector("#credit-offers").replaceChildren(...creditOffers);
  const depositRows = (bankState.deposits ?? []).map((deposit) =>
    dataRow(
      deposit.product,
      deposit.id + " · " + deposit.rate + " · до " + formatDate(deposit.maturity) + " · автопродление: " + deposit.auto_renewal,
      formatAmount(deposit.amount_minor) + " BYN",
      deposit.status,
    )
  );
  for (const row of depositRows) financeRow(row, "deposit");
  document.querySelector("#deposit-list").replaceChildren(...depositRows);
  const depositOffers = (bankState.deposit_offers ?? []).map((offer) =>
    dataRow(offer.title, offer.min_amount + " · " + offer.rate + " · " + offer.term + " · " + offer.payout + ". " + offer.note)
  );
  for (const row of depositOffers) financeRow(row, "deposit");
  document.querySelector("#deposit-offers").replaceChildren(...depositOffers);
}

function fillActionOptions(type, rows, label) {
  const field = document.querySelector('[data-action-form="' + type + '"] [name="target"]');
  if (!field) return;
  const previous = field.value;
  field.replaceChildren(...rows.map((row) => new Option(label(row), row.id)));
  if (rows.some((row) => row.id === previous)) field.value = previous;
  field.form.querySelector('button[type="submit"]').disabled = rows.length === 0;
}

function renderPartners() {
  document.querySelector("#partner-list").replaceChildren(...bankState.counterparties.map((partner) =>
    dataRow(
      partner.name,
      "УНП " + partner.unp + " · счёт " + partner.reference + " · " + partner.category + " · " + partner.contract,
      partner.contact + " · " + partner.phone,
      partner.status,
      actionGroup(actionButton("Оплатить", () => openPaymentForm({ recipientUnp: partner.unp }))),
    )
  ));
}

function actionFieldset(title, fields) {
  const fieldset = element("fieldset");
  fieldset.append(element("legend", "", title), ...fields);
  return fieldset;
}

function minorValue(form, name, allowZero = false) {
  const value = String(form.get(name) ?? "").trim().replace(/\s/g, "").replace(",", ".");
  const pattern = allowZero ? /^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$/ : /^[1-9]\d{0,8}(?:\.\d{1,2})?$/;
  return pattern.test(value) ? Math.round(Number(value) * 100) : null;
}

function checkboxField(name, label, checked) {
  const wrapper = element("label", "settings-control", label);
  const input = element("input");
  input.type = "checkbox";
  input.name = name;
  input.checked = checked;
  wrapper.prepend(input);
  return wrapper;
}

function employeeFields(employee = {}) {
  const payTypes = ["Оклад", "Оклад + премия", "Аванс + основная часть", "Почасовая", "Сдельная / проектная"];
  return [
    actionFieldset("Данные сотрудника", [
      textInput("name", "ФИО", employee.name ?? ""),
      textInput("position", "Должность", employee.position ?? ""),
      textInput("department", "Подразделение", employee.department ?? ""),
      textInput("hire_date", "Дата приёма", employee.hire_date ?? "", { type: "date" }),
      textInput("payout_account", "Счёт сотрудника", employee.payout_account ?? "", {
        pattern: "DEMO-BYN-[0-9]{4,12}", placeholder: "DEMO-BYN-1234",
      }),
      selectInput("pay_type", "Схема оплаты", payTypes.map((type) => [type, type]), employee.pay_type ?? payTypes[0]),
      textInput("note", "Пояснение к выплате", employee.note ?? "", { required: false }),
    ]),
    actionFieldset("Расчёт выплаты, BYN", [
      amountInput("base", "Оклад / база", employee.base_minor === undefined ? "" : (employee.base_minor / 100).toFixed(2)),
      amountInput("bonus", "Премия / надбавка", employee.bonus_minor === undefined ? "0,00" : (employee.bonus_minor / 100).toFixed(2)),
      amountInput("deduction", "Удержания / налоги", employee.deduction_minor === undefined ? "0,00" : (employee.deduction_minor / 100).toFixed(2)),
      ...(employee.id ? [checkboxField("included", "Включить в текущий реестр", employee.included)] : []),
    ]),
  ];
}

function editEmployee(employee) {
  openAction("Изменить сотрудника · " + employee.name, "Сохранить изменения", employeeFields(employee), async (form) => {
    const base_minor = minorValue(form, "base");
    const bonus_minor = minorValue(form, "bonus", true);
    const deduction_minor = minorValue(form, "deduction", true);
    if (base_minor === null || bonus_minor === null || deduction_minor === null || deduction_minor > base_minor + bonus_minor) {
      throw new Error("Проверьте оклад, премию и удержания.");
    }
    await postJson("/api/payroll/employees/" + encodeURIComponent(employee.id), {
      base_minor, bonus_minor, deduction_minor,
      pay_type: form.get("pay_type"), note: form.get("note"),
      included: actionForm.elements.included.checked,
    }, "PATCH");
    actionDialog.close();
    await loadBank();
  });
}

document.querySelector("#employee-add").addEventListener("click", () => {
  const fields = employeeFields();
  openAction("Добавить сотрудника", "Добавить сотрудника", fields, async (form) => {
    const base_minor = minorValue(form, "base");
    const bonus_minor = minorValue(form, "bonus", true);
    const deduction_minor = minorValue(form, "deduction", true);
    if (base_minor === null || bonus_minor === null || deduction_minor === null || deduction_minor >= base_minor + bonus_minor) {
      throw new Error("Итоговая сумма выплаты должна быть положительной.");
    }
    const hire_date = form.get("hire_date");
    if (!hire_date) throw new Error("Укажите дату приёма.");
    await postJson("/api/payroll/employees", {
      name: form.get("name"), position: form.get("position"), department: form.get("department"),
      hire_date, payout_account: form.get("payout_account"), pay_type: form.get("pay_type"),
      base_minor, bonus_minor, deduction_minor, note: form.get("note"), included: true,
    });
    actionDialog.close();
    await loadBank();
  });
});

document.querySelector("#payroll-submit").addEventListener("click", async () => {
  const button = document.querySelector("#payroll-submit");
  button.disabled = true;
  try {
    const payment = await postJson("/api/payroll/registry/submit", {});
    await loadBank();
    showPayment(payment, "Зарплатный реестр отправлен на подпись. Для выплаты подтвердите поручение по СМС.");
  } catch (error) {
    document.querySelector("#bank-error").hidden = false;
    document.querySelector("#bank-error span").textContent = error.message;
  } finally {
    button.disabled = false;
    if (bankState) renderPayroll();
  }
});

for (const button of document.querySelectorAll("[data-certificate-kind]")) {
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await postJson("/api/payroll/certificates", { kind: button.dataset.certificateKind });
      await loadBank();
    } catch (error) {
      document.querySelector("#bank-error").hidden = false;
      document.querySelector("#bank-error span").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

async function toggleCard(card) {
  try {
    await postJson("/api/cards/" + encodeURIComponent(card.id) + "/toggle", {});
    await loadBank();
  } catch (error) {
    document.querySelector("#bank-error").hidden = false;
    document.querySelector("#bank-error span").textContent = error.message;
  }
}

function editCardLimit(card) {
  openAction("Лимит карты " + card.number, "Сохранить лимит", [
    amountInput("limit", "Лимит, " + card.currency, (card.limit_minor / 100).toFixed(2)),
  ], async (form) => {
    const limit_minor = minorValue(form, "limit", true);
    if (limit_minor === null) throw new Error("Введите лимит от 0 BYN.");
    await postJson("/api/cards/" + encodeURIComponent(card.id) + "/limit", { limit_minor }, "PATCH");
    actionDialog.close();
    await loadBank();
  });
}

function payCreditDialog(credit) {
  const planned = Math.min(credit.next_payment_minor, credit.outstanding_minor);
  openAction("Платёж по кредиту · " + credit.id, "Внести платёж", [
    element("p", "details-status", `Остаток ${formatAmount(credit.outstanding_minor)} BYN. Плановый платёж ${formatAmount(planned)} BYN.`),
    amountInput("amount", "Сумма платежа, BYN", (planned / 100).toFixed(2)),
  ], async (form) => {
    const amount_minor = minorValue(form, "amount");
    if (amount_minor === null) throw new Error("Укажите положительную сумму.");
    await postJson("/api/credits/" + encodeURIComponent(credit.id) + "/pay", { amount_minor });
    actionDialog.close();
    await loadBank();
  });
}

function openDeposit(offer) {
  openAction("Открыть депозит " + offer.title, "Оформить депозит", [
    element("p", "details-status", `${offer.min_amount} · ${offer.rate} · ${offer.term}`),
    amountInput("amount", "Сумма, BYN"),
  ], async (form) => {
    const amount_minor = minorValue(form, "amount");
    if (amount_minor === null) throw new Error("Укажите сумму в BYN.");
    await postJson("/api/deposits", { offer_id: offer.id, amount_minor });
    actionDialog.close();
    await loadBank();
  });
}

document.querySelector("#counterparty-add").addEventListener("click", () => {
  openAction("Добавить контрагента", "Добавить в справочник", [
    actionFieldset("Реквизиты организации", [
      textInput("name", "Наименование", ""),
      textInput("unp", "УНП", "", { pattern: "DEMO-UNP-[0-9]{3,9}", placeholder: "DEMO-UNP-123" }),
      textInput("reference", "Расчётный счёт", "", { pattern: "DEMO-BYN-[0-9]{4,12}", placeholder: "DEMO-BYN-1234" }),
      textInput("bic", "БИК", "DEMO-BIC", { pattern: "DEMO-[A-Z0-9]{3,12}" }),
      textInput("category", "Категория", "Поставщики"),
      textInput("contact", "Контактное лицо", ""),
    ]),
  ], async (form) => {
    await postJson("/api/counterparties", Object.fromEntries(form.entries()));
    actionDialog.close();
    await loadBank();
  });
});

function renderOrganization() {
  const organization = bankState.organization;
  if (!organization) return;
  const rows = [
    ["Полное наименование", organization.name],
    ["УНП", organization.unp],
    ["Регистрация", organization.registration],
    ["Адрес", organization.address],
    ["Руководитель", organization.director],
    ["Главный бухгалтер", organization.accountant],
    ["Телефон", organization.phone],
    ["Электронная почта", organization.email],
    ["Деятельность", organization.activity],
    ["Расчётный счёт", bankState.account.reference + " · " + bankState.account.currency],
  ];
  const list = rows.map(([label, value]) => dataRow(label, value));
  document.querySelector("#organization-details").replaceChildren(...list);
  document.querySelector("#profile-details").replaceChildren(
    dataRow(organization.name, `УНП ${organization.unp} · ${organization.director}`, "", "Синтетические данные"),
  );
}

document.querySelector("#copy-organization").addEventListener("click", async () => {
  if (!bankState) return;
  const organization = bankState.organization;
  const text = [
    organization.name, `УНП: ${organization.unp}`, organization.registration,
    organization.address, `Руководитель: ${organization.director}`,
    `Главный бухгалтер: ${organization.accountant}`, `Телефон: ${organization.phone}`,
    `Электронная почта: ${organization.email}`, `Деятельность: ${organization.activity}`,
    `Расчётный счёт: ${bankState.account.reference} · ${bankState.account.currency}`,
  ].join("\n");
  try {
    await navigator.clipboard.writeText(text);
    document.querySelector("#copy-organization").textContent = "Скопировано";
    setTimeout(() => { document.querySelector("#copy-organization").textContent = "Скопировать реквизиты"; }, 1800);
  } catch {
    document.querySelector("#bank-error").hidden = false;
    document.querySelector("#bank-error span").textContent = "Не удалось скопировать реквизиты. Проверьте разрешение буфера обмена.";
  }
});

function renderAccounts() {
  if (!bankState) return;
  const items = bankState.accounts.filter((account) =>
    accountCurrency.value === "all" || account.currency === accountCurrency.value
  );
  accountsList.replaceChildren(...items.map((account) => {
    const row = element("div", "account-row");
    const summary = element("div", "row-main");
    summary.append(element("strong", "", account.label), element("span", "", account.reference));
    const balance = hideBalances.checked ? "••••" : formatAmount(account.balance_minor);
    const amount = element("strong", "row-amount", balance + " " + account.currency);
    const link = element("a", "text-link", "Выписка");
    link.href = "#operations";
    link.setAttribute("aria-label", "Выписка по счёту " + account.reference);
    link.addEventListener("click", () => {
      statementAccount.value = account.reference;
      filterOperations();
    });
    row.append(summary, amount, link);
    return row;
  }));
}

function showRates() {
  document.querySelector("#rate-rows").replaceChildren(...bankState.currency_rates.map((rate) => {
    const row = element("tr");
    row.append(
      element("td", "", rate.units + " " + rate.currency),
      element("td", "", rate.buy),
      element("td", "", rate.sell),
    );
    return row;
  }));
  currencyRates.showModal();
}

for (const button of rateButtons) button.addEventListener("click", showRates);
document.querySelector("#rates-transfer").addEventListener("click", () => {
  currencyRates.close();
  openTransfer();
});

function transferQuote(amountMinor, fromCurrency, toCurrency) {
  if (fromCurrency === toCurrency) return { received: amountMinor, rate: "1:1" };
  const rateFor = (currency, side) => {
    if (currency === "BYN") return 1;
    const item = bankState.currency_rates.find((rate) => rate.currency === currency);
    if (!item) throw new Error("Для выбранной валюты нет курса.");
    return Number(item[side].replace(",", ".")) / item.units;
  };
  const bynMinor = fromCurrency === "BYN"
    ? amountMinor
    : amountMinor * rateFor(fromCurrency, "buy");
  const received = Math.round(toCurrency === "BYN" ? bynMinor : bynMinor / rateFor(toCurrency, "sell"));
  const rate = new Intl.NumberFormat("ru-BY", { minimumFractionDigits: 2, maximumFractionDigits: 6 });
  return { received, rate: `1 ${fromCurrency} = ${rate.format(received / amountMinor)} ${toCurrency}` };
}

function openTransfer() {
  if (!bankState) return;
  const options = bankState.accounts.map((account) => [
    account.reference, `${account.label} · ${account.reference} · ${account.currency}`,
  ]);
  const from = selectInput("from_reference", "Счёт списания", options, bankState.account.reference);
  const to = selectInput("to_reference", "Счёт зачисления", options, bankState.accounts[1]?.reference ?? "");
  const amount = amountInput("amount", "Сумма списания", "");
  const preview = element("p", "details-status");
  preview.setAttribute("aria-live", "polite");
  const updatePreview = () => {
    const source = bankState.accounts.find((account) => account.reference === from.querySelector("select").value);
    const destination = bankState.accounts.find((account) => account.reference === to.querySelector("select").value);
    const value = parseAmountMinor(amount.querySelector("input").value);
    if (!source || !destination || source.reference === destination.reference) {
      preview.textContent = "Выберите разные счета.";
      actionSubmit.disabled = true;
      return;
    }
    if (value === null) {
      preview.textContent = "Введите сумму для предварительного расчёта.";
      actionSubmit.disabled = false;
      return;
    }
    try {
      const quote = transferQuote(value, source.currency, destination.currency);
      preview.textContent = `К зачислению: ${formatAmount(quote.received)} ${destination.currency} · ${quote.rate}`;
      actionSubmit.disabled = false;
    } catch (error) {
      preview.textContent = error.message;
      actionSubmit.disabled = true;
    }
  };
  openAction("Перевод между своими счетами", "Выполнить перевод", [from, to, amount, preview], async (form) => {
    const amount_minor = parseAmountMinor(form.get("amount"));
    if (amount_minor === null) throw new Error("Укажите положительную сумму.");
    const result = await postJson("/api/transfers", {
      from_reference: form.get("from_reference"),
      to_reference: form.get("to_reference"),
      amount_minor,
    });
    actionDialog.close();
    await loadBank();
    showDetails("Перевод выполнен", [
      ["Списано", formatAmount(result.amount_minor) + " " + bankState.accounts.find((item) => item.reference === result.from_reference).currency],
      ["Зачислено", formatAmount(result.received_minor) + " " + bankState.accounts.find((item) => item.reference === result.to_reference).currency],
      ["Курс", result.rate],
      ["Номер операции", result.transfer_id],
    ]);
  });
  from.querySelector("select").addEventListener("change", updatePreview);
  to.querySelector("select").addEventListener("change", updatePreview);
  amount.querySelector("input").addEventListener("input", updatePreview);
  updatePreview();
}

function filterPayments() {
  if (!bankState) return;
  const query = paymentSearch.value.trim().toLocaleLowerCase("ru");
  const payments = bankState.payments.filter((payment) =>
    (paymentFilter.value === "all" || payment.status === paymentFilter.value) &&
    [payment.name, payment.id, payment.purpose, payment.reference, payment.unp]
      .some((value) => String(value ?? "").toLocaleLowerCase("ru").includes(query))
  );
  document.querySelector("#payment-list").replaceChildren(...(
    payments.length ? payments.map(renderPayment) : [element("p", "empty-state", "Нет поручений с таким статусом.")]
  ));
}

retry.addEventListener("click", loadBank);
search.addEventListener("input", filterOperations);
direction.addEventListener("change", filterOperations);
dateFrom.addEventListener("change", filterOperations);
dateTo.addEventListener("change", filterOperations);
statementAccount.addEventListener("change", filterOperations);
accountCurrency.addEventListener("change", renderAccounts);
paymentFilter.addEventListener("change", filterPayments);
paymentSearch.addEventListener("input", filterPayments);

document.querySelector("#reset-operation-filters").addEventListener("click", () => {
  statementAccount.value = bankState.account.reference;
  search.value = "";
  direction.value = "all";
  dateFrom.value = "";
  dateTo.value = "";
  filterOperations();
});

for (const id of ["#overview-transfer", "#payments-transfer"]) {
  document.querySelector(id).addEventListener("click", openTransfer);
}

function toggleRecipientFields() {
  const manual = recipientMode.value === "manual";
  manualFields.hidden = !manual;
  document.querySelector("#directory-fields").hidden = manual;
  directoryRecipient.disabled = manual;
  for (const field of manualInputs) {
    field.disabled = !manual;
    field.required = manual;
  }
}

recipientMode.addEventListener("change", toggleRecipientFields);
function openPaymentForm(prefill = {}) {
  if (!bankState) return;
  documentForm.reset();
  toggleRecipientFields();
  const typeStart = element("option", "", "Выберите вид платежа");
  typeStart.value = "";
  documentType.replaceChildren(typeStart, ...(bankState.payment_types ?? []).map((type) => {
    const option = element("option", "", type.title);
    option.value = type.id;
    return option;
  }));
  const start = element("option", "", "Выберите контрагента");
  start.value = "";
  directoryRecipient.replaceChildren(start, ...bankState.counterparties.map((recipient) => {
    const option = element("option", "", recipient.name);
    option.value = recipient.unp;
    return option;
  }));
  document.querySelector("#document-account").textContent = bankState.account.reference;
  documentStatus.textContent = "";
  const matched = bankState.counterparties.find((recipient) =>
    recipient.unp === prefill.recipientUnp || recipient.name === prefill.name
  );
  if (matched) {
    recipientMode.value = "directory";
    toggleRecipientFields();
    directoryRecipient.value = matched.unp;
  } else if (prefill.name) {
    recipientMode.value = "manual";
    toggleRecipientFields();
    documentForm.elements.name.value = prefill.name;
    documentForm.elements.unp.value = "DEMO-UNP-999";
    documentForm.elements.reference.value = "DEMO-BYN-9999";
    documentForm.elements.bic.value = "DEMO-BIC";
  }
  if (prefill.amountMinor !== undefined) {
    document.querySelector("#document-amount").value = (prefill.amountMinor / 100).toFixed(2);
  }
  if (prefill.purpose) documentForm.elements.purpose.value = prefill.purpose;
  newDocument.showModal();
}

for (const button of newPaymentButtons) button.addEventListener("click", () => openPaymentForm());

newDocument.addEventListener("cancel", (event) => {
  if (closeDocument.disabled) event.preventDefault();
});

documentForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = new FormData(documentForm);
  const amount = fields.get("amount").trim().replace(",", ".");
  if (!/^\d{1,9}(?:\.\d{1,2})?$/.test(amount) || Number(amount) <= 0) {
    documentStatus.textContent = "Введите положительную сумму в BYN, до двух знаков после запятой.";
    document.querySelector("#document-amount").focus();
    return;
  }
  const reserve = String(fields.get("minimum_remaining") ?? "").trim().replace(",", ".");
  if (reserve && !/^\d{1,9}(?:\.\d{1,2})?$/.test(reserve)) {
    documentStatus.textContent = "Введите минимальный остаток в BYN с точностью до двух знаков после запятой.";
    documentForm.elements.minimum_remaining.focus();
    return;
  }
  const submitters = [...documentForm.querySelectorAll("button[type=submit]")];
  if (closeDocument.disabled) return;
  const action = event.submitter?.value ?? "draft";
  const checking = action === "check";
  const recipient = recipientMode.value === "directory"
    ? fields.get("recipient")
    : Object.fromEntries(manualInputs.map((field) => [field.name, field.value.trim()]));
  for (const button of submitters) button.disabled = true;
  closeDocument.disabled = true;
  documentStatus.textContent = "Проверяем поручение…";

  try {
    const reply = await apiFetch(checking ? "/api/payments/check" : "/api/payments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        recipient,
        amount_minor: Math.round(Number(amount) * 100),
        minimum_remaining: Math.round(Number(reserve) * 100),
        purpose: fields.get("purpose"),
        awaiting: action === "awaiting",
      }),
      signal: AbortSignal.timeout(10000),
    });
    const result = await reply.json();
    if (!reply.ok) {
      documentStatus.textContent = typeof result.detail === "string" ? result.detail : "Проверьте реквизиты и назначение.";
      return;
    }
    if (checking) {
      documentStatus.textContent = "Проверка пройдена. Реквизиты заполнены, средств достаточно.";
      return;
    }
    await loadBank();
    newDocument.close();
    const notice = result.status === "draft" ? "Черновик сохранён." : "Поручение на подписи.";
    showPayment(result, notice);
  } catch {
    documentStatus.textContent = "Не удалось получить ответ банка. Повторите попытку.";
  } finally {
    for (const button of submitters) button.disabled = false;
    closeDocument.disabled = false;
  }
});

function showAccountDetails() {
  const { account } = bankState;
  showDetails("Реквизиты счёта", [
    ["Владелец", account.owner],
    ["Расчётный счёт", account.reference],
    ["Валюта", account.currency],
  ]);
}
for (const button of accountDetailButtons) button.addEventListener("click", showAccountDetails);

document.querySelector("#counterparty-search").addEventListener("submit", (event) => {
  event.preventDefault();
  const label = document.querySelector("#counterparty-result");
  const query = new FormData(event.currentTarget).get("recipient").trim().toLocaleLowerCase("ru");
  if (!query) {
    label.textContent = "Введите наименование или УНП.";
    return;
  }
  if (!bankState) {
    label.textContent = "Справочник пока недоступен. Повторите загрузку данных.";
    return;
  }
  const found = bankState.counterparties.filter((item) =>
    item.name.toLocaleLowerCase("ru").includes(query) || item.unp.toLocaleLowerCase("ru") === query
  );
  label.textContent = found.length ? "Найдено: " + found.length : "Совпадений в справочнике нет.";
  if (found.length) showDetails("Контрагенты", found.map((item) => [item.name, item.unp + " · " + item.reference]));
});

loadBank();

const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const submit = form.querySelector('button[type="submit"]');
const microphone = document.querySelector("#chat-microphone");
const messages = document.querySelector("#messages");
const status = document.querySelector("#chat-status");
const prompts = [...document.querySelectorAll(".prompt:not(.quick-demo)")];
const quickDemos = [...document.querySelectorAll(".quick-demo")];
const chatButtons = [...prompts, ...quickDemos];
let quickDemoQueue = [];
let disableFailureAfterChat = false;
const auditLog = document.querySelector("#audit-log");
const auditStatus = document.querySelector("#audit-status");
let conversationId = crypto.randomUUID();
let activeRecording = null;
let voiceBusy = false;
let documentBusy = false;
const documentButton = document.querySelector("#chat-document");
const documentFile = document.querySelector("#chat-document-file");
const documentReview = document.querySelector("#document-review");
const documentRecipient = document.querySelector("#ocr-recipient");
const documentAmount = document.querySelector("#ocr-amount");
const documentPurpose = document.querySelector("#document-purpose");
const documentText = document.querySelector("#document-text");
const documentUse = document.querySelector("#document-use");
documentReview.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault();
});

const assistantContextNames = {
  overview: "Деньги и события",
  payments: "Расчёты",
  operations: "Выписка",
  payroll: "Зарплата",
  products: "Продукты и услуги",
  services: "Сервисы",
  other: "Прочее",
  settings: "Настройки",
  assistant: "ИИ-помощник",
};
const assistantContextPrompts = {
  overview: ["Какой у меня баланс?", "Хватит ли денег до конца месяца?"],
  payments: ["Повтори последний платёж", "Подготовь оплату счёта"],
  operations: ["Проанализируй расходы", "Сравни два месяца"],
  payroll: ["Проверь зарплатный реестр", "Подготовь выплаты"],
  products: ["Когда следующий платёж по кредиту?", "Покажи мои депозиты"],
  services: ["Проверь контрагента", "Купи 500 EUR"],
  other: ["Покажи реквизиты организации", "Открой платёжные документы"],
  settings: ["Включи демонстрацию сбоя", "Скрыть остатки на главной"],
  assistant: ["Какой остаток на счёте?", "Проанализируй расходы", "Подготовь платеж", "Проверь реестр"],
};

function fillContextPrompts(containerId, prompts, className) {
  const container = document.querySelector(containerId);
  if (!container) return;
  container.replaceChildren(...prompts.map((text) => {
    const button = element("button", className, text);
    button.type = "button";
    button.addEventListener("click", () => {
      if (containerId === "#context-prompts") {
        location.hash = "assistant";
        requestAnimationFrame(() => {
          input.value = text;
          form.requestSubmit();
        });
      } else {
        document.querySelector("#copilot-message").value = text;
        document.querySelector("#copilot-form").requestSubmit();
      }
    });
    return button;
  }));
}

function updateAssistantContext(viewId) {
  const name = assistantContextNames[viewId] ?? "Деньги и события";
  const prompts = assistantContextPrompts[viewId] ?? assistantContextPrompts.overview;
  const isAssistant = viewId === "assistant";
  document.querySelector("#assistant-context-name").textContent = name;
  document.querySelector("#copilot-context").textContent = name;
  document.querySelector("#context-suggestions-title").textContent = isAssistant ? "Функции банка" : "Быстрый старт";
  document.querySelector("#context-suggestions-hint").textContent = isAssistant
    ? "Откройте нужный раздел карточкой с главной страницы"
    : "Нажмите запрос, чтобы отправить его в чат";
  if (isAssistant) {
    const container = document.querySelector("#context-prompts");
    const stories = [...document.querySelectorAll("#feature-stories-track .story-card")];
    container.classList.add("context-feature-grid");
    container.replaceChildren(...stories.map((story) => {
      const card = story.cloneNode(true);
      card.classList.remove("story-card");
      card.classList.add("context-feature-card");
      card.querySelectorAll("[id]").forEach((item) => item.removeAttribute("id"));
      card.addEventListener("click", (event) => {
        if (card.getAttribute("href") !== "#assistant") return;
        event.preventDefault();
        if (card.classList.contains("story-insights")) {
          input.value = "Проанализируй расходы";
        }
        input.focus();
      });
      return card;
    }));
  } else {
    document.querySelector("#context-prompts").classList.remove("context-feature-grid");
    fillContextPrompts("#context-prompts", prompts, "context-prompt");
  }
  fillContextPrompts("#copilot-prompts", prompts.slice(0, 3), "copilot-prompt");
}

updateAssistantContext(location.hash.slice(1) || "overview");
window.addEventListener("hashchange", () => {
  updateAssistantContext(location.hash.slice(1) || "overview");
});

const copilotPanel = document.querySelector("#copilot-panel");
const copilotClose = document.querySelector("#copilot-close");
const copilotFullscreen = document.querySelector("#copilot-fullscreen");
const copilotForm = document.querySelector("#copilot-form");
const copilotInput = document.querySelector("#copilot-message");
const copilotMessages = document.querySelector("#copilot-messages");

function setCopilot(open) {
  copilotPanel.hidden = !open;
  assistantLauncher.setAttribute("aria-expanded", String(open));
  if (open) copilotInput.focus();
}

assistantLauncher.setAttribute("aria-expanded", "false");
assistantLauncher.addEventListener("click", () => setCopilot(copilotPanel.hidden));
copilotClose.addEventListener("click", () => setCopilot(false));
copilotFullscreen.addEventListener("click", () => {
  setCopilot(false);
  location.hash = "assistant";
});

function appendCopilotMessage(text, fromUser = false) {
  const item = element("li", "copilot-message" + (fromUser ? " user" : ""), text);
  copilotMessages.append(item);
  copilotMessages.scrollTop = copilotMessages.scrollHeight;
  return item;
}

copilotForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = copilotInput.value.trim();
  if (!message) return;
  appendCopilotMessage(message, true);
  copilotInput.value = "";
  const submitButton = copilotForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  try {
    const response = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal: AbortSignal.timeout(15000),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Не удалось получить ответ.");
    renderBank(result.bank_state);
    appendCopilotMessage(result.reply);
    if (result.pending_payment) appendCopilotMessage("Поручение подготовлено. Откройте полноэкранный режим для подтверждения.");
    if (result.pending_action) appendCopilotMessage("Действие подготовлено. Откройте полноэкранный режим для подтверждения.");
  } catch (error) {
    appendCopilotMessage(error.message || "Не удалось получить ответ.");
  } finally {
    submitButton.disabled = false;
  }
});

async function loadAudit() {
  try {
    const response = await apiFetch("/api/audit?limit=20", { signal: AbortSignal.timeout(3000) });
    if (!response.ok) throw new Error("Audit request failed");
    const { entries } = await response.json();
    const visibleEntries = entries.slice(0, 5);
    auditLog.replaceChildren(...visibleEntries.map((entry) => {
      const item = element("li", "audit-entry");
      const time = new Date(entry.timestamp).toLocaleTimeString("ru-BY", {
        hour: "2-digit", minute: "2-digit", second: "2-digit",
      });
      const eventLabel = entry.type === "agent.response" ? "Ответ агента"
        : entry.type === "payment.confirm" ? "Платёж подтверждён"
        : entry.type === "action.prepared" ? "Действие подготовлено"
        : "Проверка демобанка";
      item.append(
        element("strong", "", time + " · " + eventLabel),
        element("span", "", entry.status === "completed" ? "Выполнено" : "В процессе"),
      );
      const details = [];
      if (entry.parameters?.payment_id) details.push("Поручение № " + entry.parameters.payment_id);
      if (details.length) item.append(element("small", "", details.join(" · ")));
      return item;
    }));
    auditStatus.textContent = entries.length ? "Проверенные события этой демосессии." : "Событий пока нет.";
  } catch {
    auditStatus.textContent = "Журнал действий обновится после запроса.";
    auditLog.replaceChildren();
  }
}

void loadAudit();
window.setInterval(() => {
  if (document.visibilityState === "visible") void loadAudit();
}, 5000);

async function enableDocuments() {
  try {
    const response = await apiFetch("/api/document", { signal: AbortSignal.timeout(3000) });
    documentButton.hidden = !response.ok || !(await response.json()).available;
  } catch {
    documentButton.hidden = true;
  }
}

documentButton.addEventListener("click", () => {
  if (!documentBusy && !voiceBusy && !submit.disabled) documentFile.click();
});
documentFile.addEventListener("change", async () => {
  const file = documentFile.files[0];
  documentFile.value = "";
  if (!file || documentBusy || voiceBusy || submit.disabled) return;
  if (file.size > 8 * 1024 * 1024) {
    status.textContent = "Размер фотографии превышает 8 МБ.";
    return;
  }
  documentBusy = true;
  documentButton.disabled = true;
  documentReview.hidden = true;
  status.textContent = "Распознаём документ…";
  try {
    const response = await apiFetch("/api/document", {
      method: "POST",
      headers: {"Content-Type": file.type || "application/octet-stream"},
      body: file,
      signal: AbortSignal.timeout(45000),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || !result.fields) {
      throw new Error(typeof result.detail === "string" ? result.detail : "Документ не распознан.");
    }
    const { recipient, amount, purpose, currency } = result.fields;
    documentRecipient.value = recipient;
    documentAmount.value = currency === "BYN" ? amount : "";
    documentPurpose.value = purpose;
    documentText.textContent = result.text;
    documentUse.disabled = Boolean(currency && currency !== "BYN");
    documentReview.hidden = false;
    status.textContent = documentUse.disabled
      ? "Счёт в " + currency + ". Платёжные поручения оформляются в BYN."
      : "Сверьте поля с фотографией и заполните пропуски.";
    documentRecipient.focus();
  } catch (error) {
    status.textContent = error?.name === "TimeoutError" ? "Распознавание заняло слишком много времени." :
      error?.message || "Документ не распознан.";
  } finally {
    documentBusy = false;
    documentButton.disabled = false;
  }
});
documentUse.addEventListener("click", () => {
  if (submit.disabled || voiceBusy || documentBusy) return;
  const recipient = documentRecipient.value.trim();
  const amount = documentAmount.value.trim().replace(/\s/g, "");
  const purpose = documentPurpose.value.trim();
  if (!recipient || !purpose || !/^\d{1,9}(?:[,.]\d{1,2})?$/.test(amount)
      || Number(amount.replace(",", ".")) <= 0) {
    status.textContent = "Укажите получателя, положительную сумму в BYN и назначение.";
    return;
  }
  input.value = "Подготовь платёж " + recipient + " на " + amount + " BYN назначение: " + purpose;
  documentReview.hidden = true;
  status.textContent = "Проверьте запрос и нажмите «Отправить».";
  input.focus();
});
document.querySelector("#document-close").addEventListener("click", () => {
  documentReview.hidden = true;
  documentRecipient.value = documentAmount.value = documentPurpose.value = "";
  documentText.textContent = "";
  status.textContent = "";
  documentButton.focus();
});
void enableDocuments();

async function enableVoice() {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) return;
  try {
    const response = await apiFetch("/api/voice", { signal: AbortSignal.timeout(3000) });
    if (response.ok && (await response.json()).available) {
      microphone.hidden = false;
      microphone.parentElement.classList.add("voice-ready");
    }
  } catch {
    // Text input remains available when the voice service is unreachable.
  }
}

async function transcribeRecording(blob) {
  if (!blob.size) {
    status.textContent = "Аудиозапись пуста. Произнесите вопрос и повторите.";
    return;
  }
  status.textContent = "Распознаём речь…";
  const response = await apiFetch("/api/voice", {
    method: "POST",
    headers: { "Content-Type": blob.type },
    body: blob,
    signal: AbortSignal.timeout(45000),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || typeof result.text !== "string" || !result.text.trim()) {
    throw new Error(typeof result.detail === "string" ? result.detail : "Речь не распознана.");
  }
  input.value = [input.value.trim(), result.text].filter(Boolean).join(" ").slice(0, input.maxLength);
  status.textContent = "Проверьте текст и нажмите «Отправить».";
  input.focus();
}

microphone.addEventListener("click", async () => {
  if (activeRecording) {
    if (activeRecording.state === "recording") activeRecording.stop();
    return;
  }
  if (voiceBusy || documentBusy || submit.disabled) return;
  voiceBusy = true;
  microphone.disabled = true;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"]
      .find((type) => MediaRecorder.isTypeSupported(type));
    if (!mimeType) throw new Error("Браузер не поддерживает запись в доступных форматах.");
    const recorder = new MediaRecorder(stream, { mimeType });
    const chunks = [];
    let timer;
    let failed = false;
    recorder.addEventListener("dataavailable", (event) => {
      if (event.data.size) chunks.push(event.data);
    });
    recorder.addEventListener("error", () => { failed = true; });
    recorder.addEventListener("stop", async () => {
      clearTimeout(timer);
      stream.getTracks().forEach((track) => track.stop());
      activeRecording = null;
      microphone.disabled = true;
      microphone.textContent = "Записать голос";
      microphone.setAttribute("aria-pressed", "false");
      try {
        if (failed) throw new Error("Не удалось записать звук. Попробуйте ещё раз.");
        await transcribeRecording(new Blob(chunks, { type: recorder.mimeType }));
      } catch (error) {
        status.textContent = error?.name === "TimeoutError" ? "Распознавание заняло слишком много времени." :
          error?.message || "Не удалось распознать речь.";
      } finally {
        voiceBusy = false;
        microphone.disabled = false;
      }
    }, { once: true });
    recorder.start();
    activeRecording = recorder;
    timer = setTimeout(() => {
      if (recorder.state === "recording") recorder.stop();
    }, 30000);
    microphone.disabled = false;
    microphone.textContent = "Остановить запись";
    microphone.setAttribute("aria-pressed", "true");
    status.textContent = "Запись идёт, до 30 секунд.";
  } catch (error) {
    stream?.getTracks().forEach((track) => track.stop());
    voiceBusy = false;
    microphone.disabled = false;
    status.textContent = error?.name === "NotAllowedError" ? "Разрешите доступ к микрофону в браузере." :
      error?.message || "Не удалось подключить микрофон.";
  }
});

void enableVoice();

function traceValue(value) {
  if (Array.isArray(value)) return value.join(", ");
  if (value && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function renderTrace(trace) {
  const details = element("details", "trace-details");
  details.append(element("summary", "", "Как агент принял решение (Рентген шагов)"));
  const intent = trace.recognized_intent ?? {};
  details.append(element("p", "trace-intent", "Намерение: " + (intent.intent ?? "банковский запрос")));
  if (intent.context_used) details.append(element("p", "trace-context", "Учтён контекст предыдущего сообщения."));
  const parameters = Object.entries(intent.parameters ?? {}).map(
    ([key, value]) => `${key}: ${traceValue(value)}`,
  );
  const steps = (trace.steps ?? []).map((step) => {
    if (typeof step === "string") return step;
    const label = step.tool
      ? `Инструмент: ${step.tool}${step.arguments ? " · аргументы: " + traceValue(step.arguments) : ""}`
      : step.action ?? "Шаг обработки";
    return [label, step.source && "Источник: " + step.source, step.status && "Статус: " + step.status]
      .filter(Boolean).join(" · ");
  });
  for (const [title, rows] of [
    ["Распознанные параметры", parameters],
    ["Шаги и источники", steps],
    ["Проверки", trace.checks ?? []],
    ["Допущения", trace.assumptions ?? []],
  ]) {
    if (!rows.length) continue;
    const section = element("section", "trace-group");
    section.append(element("strong", "", title));
    const list = element("ul");
    list.append(...rows.map((row) => element("li", "", row)));
    section.append(list);
    details.append(section);
  }
  return details;
}

const CHAT_HISTORY_KEY = "vadarod-chat-history";
let chatHistory = [];
try {
  chatHistory = JSON.parse(localStorage.getItem(CHAT_HISTORY_KEY) ?? "[]");
  if (!Array.isArray(chatHistory)) chatHistory = [];
} catch {
  chatHistory = [];
}

function persistChatHistory(author, text, fromUser) {
  chatHistory.push({ author, text, fromUser, timestamp: Date.now() });
  chatHistory = chatHistory.slice(-40);
  try {
    localStorage.setItem(CHAT_HISTORY_KEY, JSON.stringify(chatHistory));
  } catch {
    // The current session remains usable when local storage is unavailable.
  }
  renderChatHistory();
}

function renderChatHistory() {
  const container = document.querySelector("#chat-history-list");
  if (!container) return;
  const recent = chatHistory.filter((entry) => entry.author === "Вы").slice(-8).reverse();
  container.replaceChildren(...recent.map((entry) => {
    const button = element("button", "history-item");
    button.type = "button";
    button.append(
      element("strong", "", entry.text.slice(0, 80)),
      element("span", "", new Date(entry.timestamp).toLocaleString("ru-BY")),
    );
    button.addEventListener("click", () => {
      input.value = entry.text;
      document.querySelector(".chat-history").open = false;
      input.focus();
    });
    return button;
  }));
  if (!recent.length) container.append(element("p", "empty-state", "История появится после первого запроса."));
}

function addMessage(author, text, fromUser = false, steps = [], trace = null) {
  const item = element("li", fromUser ? "message message-user" : "message");
  item.append(element("strong", "", author), element("p", "", text));
  if (!fromUser && trace) {
    item.append(renderTrace(trace));
  } else if (steps.length) {
    const explanation = element("details");
    const list = element("ol");
    list.append(...steps.map((step) => element("li", "", step)));
    explanation.append(element("summary", "", "Как получен ответ"), list);
    item.append(explanation);
  }
  messages.append(item);
  messages.scrollTop = messages.scrollHeight;
  document.querySelector(".chat")?.classList.add("is-active");
  persistChatHistory(author, text, fromUser);
  return item;
}

async function postBankAction(path, body) {
  const response = await apiFetch("/api/actions/" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(10000),
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : "Проверьте параметры операции.");
  }
  return result;
}

function appendUniversalAction(container, action) {
  const card = element("div", "draft-preview");
  card.dataset.bankActionId = action.id;
  const list = element("ul", "");
  for (const parameter of action.parameters) {
    list.append(element("li", "", parameter.label + ": " + parameter.value));
  }
  card.append(element("strong", "", action.title), list);
  for (const warning of action.warnings ?? []) {
    card.append(element("p", "draft-warning", warning));
  }
  const notice = element("p", "chat-engine");
  notice.setAttribute("role", "status");
  const controls = element("div", "action-controls");
  const send = element("button", "button secondary", "Получить код из СМС");
  const confirm = element("button", "button primary", action.requires_sms ? "Подтвердить по СМС" : "Подтвердить");
  const cancel = element("button", "button secondary", "Отменить");
  send.type = confirm.type = cancel.type = "button";
  send.hidden = !action.requires_sms;
  controls.append(send, confirm, cancel);
  const form = element("form", "action-controls");
  const label = element("label", "", "Код из СМС ");
  const code = element("input", "");
  code.inputMode = "numeric";
  code.pattern = "[0-9]{4}";
  code.maxLength = 4;
  code.required = true;
  label.append(code);
  form.append(label);
  form.hidden = true;
  card.append(controls, form, notice);

  const buttons = [send, confirm, cancel];
  const run = async (operation, body) => {
    buttons.forEach((button) => { button.disabled = true; });
    notice.textContent = "Проверяем…";
    try {
      return await postBankAction(encodeURIComponent(action.id) + "/" + operation, body);
    } catch (error) {
      notice.textContent = error.name === "TimeoutError"
        ? "Сервер не ответил. Проверьте состояние операции."
        : error.message;
      return null;
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  };
  send.addEventListener("click", async () => {
    const result = await run("sms");
    if (!result) return;
    notice.textContent = "Код подтверждения " + result.code + ". Он действует " + result.expires_in + " с.";
    form.hidden = false;
    code.focus();
  });
  cancel.addEventListener("click", async () => {
    const result = await run("cancel");
    if (!result) return;
    notice.textContent = "Действие отменено. Состояние банка не изменилось.";
    form.hidden = controls.hidden = true;
  });
  const confirmAction = async () => {
    if (action.requires_sms && !code.value) {
      notice.textContent = "Сначала получите код из СМС.";
      return;
    }
    const result = await run("confirm", action.requires_sms ? { code: code.value } : undefined);
    if (!result) return;
    notice.textContent = "Действие выполнено: " + action.title + ".";
    form.hidden = controls.hidden = true;
    if (result.bank_state) renderBank(result.bank_state);
    else await loadBank();
  };
  confirm.addEventListener("click", confirmAction);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void confirmAction();
  });
  card.addEventListener("bank-action-cancelled", () => {
    notice.textContent = "Действие отменено. Состояние банка не изменилось.";
    form.hidden = controls.hidden = true;
  });
  container.append(card);
}

function appendForecastObligations(container, forecast) {
  const card = element("div", "draft-preview");
  const title = element("strong", "", "Обязательные платежи · " + forecast.month);
  const list = element("ul", "");
  const renderObligations = (items) => {
    const rows = (items ?? []).map((item) => element(
      "li", "",
      item.date + " · " + item.name + " · " + formatAmount(item.amount_minor) + " " + item.currency,
    ));
    list.replaceChildren(...(rows.length ? rows : [element("li", "", "Платежи на этот месяц пока не добавлены.")]));
  };
  renderObligations(forecast.obligations);
  const button = element("button", "button secondary", "Дополнить список обязательных платежей на этот месяц");
  button.type = "button";
  const form = element("form", "action-controls");
  const name = element("input", "");
  name.name = "name";
  name.placeholder = "Название платежа";
  name.maxLength = 100;
  name.required = true;
  const amount = element("input", "");
  amount.name = "amount";
  amount.type = "number";
  amount.min = "0.01";
  amount.step = "0.01";
  amount.placeholder = "Сумма, BYN";
  amount.required = true;
  const dueDay = element("input", "");
  dueDay.name = "due_day";
  dueDay.type = "number";
  dueDay.min = "1";
  dueDay.max = "31";
  dueDay.step = "1";
  dueDay.placeholder = "День месяца";
  dueDay.required = true;
  const save = element("button", "button primary", "Добавить и пересчитать");
  save.type = "submit";
  const status = element("p", "chat-engine");
  status.setAttribute("role", "status");
  form.append(name, amount, dueDay, save);
  form.hidden = true;
  button.addEventListener("click", () => {
    form.hidden = false;
    name.focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    status.textContent = "Сохраняем и пересчитываем…";
    try {
      const response = await apiFetch("/api/forecast/obligations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.value.trim(),
          amount_minor: Math.round(Number(amount.value) * 100),
          due_day: Number(dueDay.value),
        }),
      });
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(typeof detail.detail === "string" ? detail.detail : "Не удалось добавить платёж.");
      }
      const result = await response.json();
      renderBank(result.bank_state);
      renderObligations(result.forecast.scheduled);
      title.textContent = "Обязательные платежи · " + result.forecast.obligations_month;
      status.textContent = "Добавлено. Прогноз пересчитан: остаток после обязательных платежей "
        + formatAmount(result.forecast.projected_balance_minor) + " " + result.forecast.account.currency + ".";
      form.hidden = true;
      form.reset();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });
  card.append(title, list, button, form, status);
  container.append(card);
}

function appendAction(container, action) {
  if (Array.isArray(action.parameters)) {
    appendUniversalAction(container, action);
    return;
  }
  const card = element("div", "draft-preview action-workspace-card");
  card.dataset.bankActionId = action.id;
  const list = element("ul", "");
  const payroll = action.type === "payroll";
  const currency = " " + (action.currency ?? "BYN");
  const actionStatus = element("span", "action-status prepared", "Подготовлено");
  card.append(
    element("strong", "", payroll ? action.registry + " · " + action.period : action.title),
    actionStatus,
  );
  if (payroll) {
    card.append(element("p", "", "Счёт списания " + action.account));
    for (const row of action.lines) {
      list.append(element("li", "", row.name + " · " + row.payout_account + " · " + formatAmount(row.amount_minor) + currency));
    }
    list.append(element("li", "", "К выплате " + formatAmount(action.amount_minor) + currency
      + " · остаток после " + formatAmount(action.balance_after_minor) + currency));
  } else {
    for (const detail of action.details) list.append(element("li", "", detail));
    for (const movement of action.movements) {
      const unit = " " + movement.currency;
      const sign = movement.change_minor < 0 ? "−" : "+";
      list.append(element("li", "", movement.account + " · " + sign + formatAmount(movement.change_minor) + unit
        + " · остаток после " + formatAmount(movement.balance_before_minor + movement.change_minor) + unit));
    }
  }
  const notice = element("p", "chat-engine");
  notice.setAttribute("role", "status");
  const form = element("form", "action-controls");
  const label = element("label", "", "Код подтверждения из СМС ");
  const code = element("input", "");
  code.inputMode = "numeric";
  code.pattern = "[0-9]{4}";
  code.maxLength = 4;
  code.required = true;
  label.append(code);
  const send = element("button", "button secondary", "Получить код из СМС");
  const confirm = element("button", "button primary", payroll ? "Подтвердить выплату" : "Подтвердить действие");
  const cancel = element("button", "button secondary", "Отменить");
  const edit = element("button", "button secondary", "Изменить");
  send.type = cancel.type = edit.type = "button";
  confirm.type = "submit";
  form.hidden = true;
  form.append(label, confirm);
  const controls = element("div", "action-controls");
  controls.append(send, cancel, edit);
  card.append(
    list,
  );
  if (payroll || action.reserve_minor > 0) {
    card.append(element("p", "", "Резерв " + formatAmount(action.reserve_minor) + " BYN"));
  }
  card.append(element("p", "chat-engine", "Предпросмотр действует до " + new Date(action.expires_at).toLocaleTimeString()),
    controls, form, notice);
  const buttons = [send, confirm, cancel, edit];
  const run = async (operation, onSuccess, body) => {
    buttons.forEach((button) => { button.disabled = true; });
    notice.textContent = "Проверяем…";
    try {
      const result = await postBankAction(encodeURIComponent(action.id) + "/" + operation, body);
      onSuccess(result);
    } catch (error) {
      notice.textContent = error.name === "TimeoutError" ? "Сервер не ответил. Проверьте историю выплат." : error.message;
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  };
  send.addEventListener("click", () => run("sms", (result) => {
    notice.textContent = "Код подтверждения " + result.code + ". Он действует " + result.expires_in + " с.";
    form.hidden = false;
    code.focus();
  }));
  const closeAction = () => {
    actionStatus.className = "action-status cancelled";
    actionStatus.textContent = "Отменено";
    notice.textContent = "Действие отменено. Состояние банка не изменилось.";
    form.hidden = controls.hidden = true;
    notice.tabIndex = -1;
    notice.focus();
  };
  card.addEventListener("bank-action-cancelled", closeAction);
  cancel.addEventListener("click", () => run("cancel", closeAction));
  edit.addEventListener("click", () => run("cancel", () => {
    closeAction();
    const sourceForm = document.querySelector('[data-action-form="' + action.type + '"]');
    if (!sourceForm) return;
    if (payroll) sourceForm.elements.period.value = action.period;
    else {
      if (sourceForm.elements.target) sourceForm.elements.target.value = action.input.target;
      if (sourceForm.elements.direction) sourceForm.elements.direction.value = action.input.direction;
      if (sourceForm.elements.amount) sourceForm.elements.amount.value = (action.input.amount_minor / 100).toFixed(2);
    }
    const view = sourceForm.closest(".view");
    const focusForm = () => requestAnimationFrame(() => sourceForm.querySelector("input, select").focus());
    if (view.hidden) {
      window.addEventListener("hashchange", focusForm, { once: true });
      location.hash = view.id;
    } else {
      focusForm();
    }
  }));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run("confirm", (result) => {
      actionStatus.className = "action-status completed";
      actionStatus.textContent = "Исполнено";
      notice.textContent = payroll ? "Зарплата перечислена в демобанке. Сотрудников: " + result.employee_count
        + ". Сумма " + formatAmount(result.amount_minor) + currency + "." : "Готово. " + result.title + " выполнено в демобанке.";
      form.hidden = controls.hidden = true;
      notice.tabIndex = -1;
      notice.focus();
      loadBank();
    }, { code: code.value });
  });
  container.append(card);
}

for (const form of document.querySelectorAll("[data-action-form]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const feedback = form.parentElement.querySelector("[data-action-feedback]");
    const preview = form.parentElement.querySelector("[data-action-preview]");
    const submitAction = form.querySelector('button[type="submit"]');
    const data = new FormData(form);
    const type = form.dataset.actionForm;
    submitAction.disabled = true;
    feedback.textContent = "Проверяем…";
    try {
      let action;
      if (type === "payroll") {
        action = await postBankAction("payroll", { period: data.get("period") });
      } else {
        const amount = String(data.get("amount") ?? "0").replace(/\s/g, "").replace(",", ".");
        if (!/^\d{1,9}(?:\.\d{1,2})?$/.test(amount)) throw new Error("Введите сумму с точностью до двух знаков после запятой.");
        action = await postBankAction("product", {
          type, target: data.get("target") ?? "BYN", direction: data.get("direction") ?? "",
          amount_minor: Math.round(Number(amount) * 100),
        });
      }
      appendAction(preview, action);
      feedback.textContent = "Предпросмотр готов.";
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      submitAction.disabled = false;
    }
  });
}

function appendDraft(message, payment) {
  const revision = bankState.revision;
  const card = element("div", "draft-preview");
  card.classList.add("action-workspace-card");
  const statusText = element("span", "action-status " + (payment.status === "cancelled" ? "cancelled" : payment.status === "completed" ? "completed" : "prepared"),
    payment.status === "completed" ? "Исполнено" : payment.status === "cancelled" ? "Отменено" : "Ожидает подтверждения");
  card.append(statusText);
  const open = element("button", "button secondary", "Открыть поручение № " + payment.id);
  const approve = element("button", "button primary", "Подписать и отправить");
  const cancel = element("button", "button secondary", "Отменить");
  const notice = element("p", "chat-engine");
  open.type = "button";
  approve.type = "button";
  cancel.type = "button";
  open.addEventListener("click", () => {
    const current = revision === bankState.revision && bankState.payments.find((item) => item.id === payment.id);
    if (current) showPayment(current, "", revision);
    else showDetails("Поручение больше недоступно", [["Что сделать", "Откройте актуальное поручение в «Расчётах»."]]);
  });
  approve.addEventListener("click", () => {
    const current = revision === bankState.revision && bankState.payments.find((item) => item.id === payment.id);
    if (!current) return open.click();
    showPayment(current, "", revision);
    if (current.status === "awaiting" && !paymentAction.hidden) sendSms();
  });
  cancel.addEventListener("click", async () => {
    cancel.disabled = true;
    notice.textContent = "Отменяем поручение…";
    try {
      const response = await paymentFetch(payment.id, "cancel", revision);
      if (await handleStalePayment(response)) return;
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Не удалось отменить поручение.");
      await loadBank();
      statusText.className = "action-status cancelled";
      statusText.textContent = "Отменено";
      notice.textContent = "Поручение отклонено. Списание не выполнялось.";
      approve.hidden = true;
      cancel.hidden = true;
    } catch (error) {
      notice.textContent = error.message || "Не удалось отменить поручение.";
      cancel.disabled = false;
    }
  });
  card.append(
    element("strong", "", payment.name),
    element("p", "", formatAmount(payment.amount_minor) + " " + bankState.account.currency + " · " + payment.purpose),
    element("p", "chat-engine", "Счёт списания " + bankState.account.reference),
    element("p", "chat-engine", "Счёт получателя " + payment.reference + " · УНП " + payment.unp),
  );
  for (const warning of payment.risk_warnings ?? []) {
    card.append(element("p", "draft-warning", warning));
  }
  if (payment.similar_payment_date) {
    card.append(element("p", "draft-warning", "Похожее списание было " + formatDate(payment.similar_payment_date) + "."));
  }
  if (payment.minimum_remaining) {
    card.append(element("p", "", "Условие платежа: остаток не ниже " + formatAmount(payment.minimum_remaining) + " BYN"));
  }
  if (payment.status === "awaiting") card.append(approve, cancel);
  card.append(open, notice);
  message.append(card);
  messages.scrollTop = messages.scrollHeight;
}

function appendSources(message, sources) {
  const labels = new Map([
    ["overview", "Счета"], ["operations", "Выписка"],
    ["payments", "Расчёты"], ["services", "Сервисы"],
    ["payroll", "Зарплата"], ["products", "Продукты"],
    ["settings", "Настройки"], ["other", "Прочее"],
  ]);
  const links = element("div", "message-sources");
  for (const route of sources) {
    if (!labels.has(route)) continue;
    const link = element("a", "text-link", labels.get(route));
    link.href = "#" + route;
    links.append(link);
  }
  if (links.childElementCount) message.append(links);
  messages.scrollTop = messages.scrollHeight;
}

function formatSignedMinor(amountMinor, currency = "BYN") {
  const sign = amountMinor < 0 ? "−" : "+";
  return sign + formatAmount(amountMinor) + " " + currency;
}

function appendMetricCard(container, title, items) {
  const card = element("section", "generative-card");
  card.append(element("h3", "", title));
  for (const [label, value, emphasis] of items) {
    const row = element("div", "generative-row");
    row.append(element("span", "", label), element(emphasis ? "strong" : "span", emphasis ? "generative-value emphasis" : "generative-value", value));
    card.append(row);
  }
  container.append(card);
  return card;
}

function appendGenerativeUI(message, result, userMessage) {
  if (!result?.bank_state) return;
  const state = result.bank_state;
  const query = userMessage.toLocaleLowerCase("ru");
  const account = state.account;

  if (/остат|баланс|сколько денег|хватит ли/.test(query)) {
    appendMetricCard(message, "Доступный остаток", [
      ["Расчётный счёт", account.reference],
      ["Валюта", account.currency],
      ["Доступно", formatAmount(account.balance_minor) + " " + account.currency, true],
      ["Минимальный остаток", formatAmount(state.minimum_balance_minor ?? 0) + " " + account.currency],
    ]);
  }

  if (/расход|траты|потрат/.test(query)) {
    const breakdown = result.expense_breakdown;
    if (breakdown?.currencies?.length) {
      const card = element("section", "generative-card");
      card.append(element("h3", "", "Расходы по категориям"));
      for (const group of breakdown.currencies) {
        const totalRow = element("div", "generative-row");
        totalRow.append(
          element("span", "", `Всего расходов (${group.currency})`),
          element("strong", "generative-value emphasis", formatAmount(group.total_minor) + " " + group.currency),
        );
        card.append(totalRow);
        for (const category of group.categories) {
          const share = Math.max(0, Math.min(100, Number(category.share_percent) || 0));
          const row = element("div", "expense-row");
          row.append(
            element("div", "expense-label", category.name),
            element("strong", "expense-value", formatAmount(category.amount_minor) + " " + group.currency),
          );
          const track = element("div", "expense-track");
          const fill = element("span", "");
          fill.style.width = share + "%";
          track.append(fill);
          row.append(track, element("span", "expense-share", category.share_label));
          card.append(row);
        }
      }
      message.append(card);
    } else if (result.expense_breakdown_error) {
      const card = element("section", "generative-card");
      card.append(
        element("h3", "", "Расходы по категориям"),
        element("p", "expense-breakdown-error", "Не удалось сверить суммы с выпиской: " + result.expense_breakdown_error),
      );
      message.append(card);
    } else if (breakdown) {
      const card = element("section", "generative-card");
      card.append(
        element("h3", "", "Расходы по категориям"),
        element("p", "expense-breakdown-empty", "В выбранном периоде списаний нет."),
      );
      message.append(card);
    }
  }

  if (/выписк|операци|последн/.test(query) && (state.operations ?? []).length) {
    const card = element("section", "generative-card generative-table");
    card.append(element("h3", "", "Последние операции"));
    const table = element("div", "generative-table-grid");
    for (const operation of state.operations.slice(0, 5)) {
      table.append(
        element("strong", "", operation.name),
        element("span", "", operation.purpose),
        element("strong", "generative-value", formatSignedMinor(operation.amount_minor)),
      );
    }
    card.append(table);
    message.append(card);
  }

  if (/зарплат|реестр|сотрудник/.test(query) && state.payroll) {
    const employees = state.payroll.employees ?? [];
    const included = employees.filter((employee) => employee.included);
    const total = included.reduce((sum, employee) => sum + employee.amount_minor, 0);
    appendMetricCard(message, "Зарплатный реестр", [
      ["Период", state.payroll.period ?? "Текущий реестр"],
      ["Сотрудников", String(included.length)],
      ["К выплате", formatAmount(total) + " BYN", true],
      ["Статус", state.payroll.status === "awaiting" ? "На подписи" : state.payroll.status === "completed" ? "Выплачено" : "Черновик"],
    ]);
  }

  if (/кредит/.test(query) && (state.credits ?? []).length) {
    const credit = state.credits.find((item) => item.status === "Действующий") ?? state.credits[0];
    appendMetricCard(message, "Кредит", [
      ["Продукт", credit.product],
      ["Остаток", formatAmount(credit.outstanding_minor) + " BYN", true],
      ["Ставка", credit.rate],
      ["Срок до", credit.maturity ? formatDate(credit.maturity) : "Не указан"],
    ]);
  }

  if (/депозит|вклад/.test(query) && (state.deposits ?? []).length) {
    appendMetricCard(message, "Депозиты", state.deposits.slice(0, 3).map((deposit) => [
      deposit.product,
      formatAmount(deposit.amount_minor) + " BYN · " + deposit.rate,
    ]));
  }
}

for (const prompt of prompts) {
  prompt.addEventListener("click", () => {
    input.value = prompt.textContent.trim();
    form.requestSubmit();
  });
}

for (const demo of quickDemos) {
  demo.addEventListener("click", async () => {
    const scripts = {
      "analytics-context": ["Какие траты за декабрь 2026?", "А теперь за ноябрь 2026"],
      "payment-shield": ["Повтори последний платёж Кварталу"],
      cashflow: ["Что будет, если я сегодня оплачу счёт на 25000 BYN и ещё 800 BYN за аренду?"],
    };
    if (demo.dataset.demo === "api-failure") {
      demo.disabled = true;
      try {
        await setDemoFailureMode(true);
        disableFailureAfterChat = true;
        input.value = "Какой остаток на счёте?";
        form.requestSubmit();
      } catch (error) {
        status.textContent = error.message || "Не удалось запустить стресс-тест.";
        demo.disabled = false;
      }
      return;
    }
    quickDemoQueue = [...(scripts[demo.dataset.demo] ?? [])];
    if (quickDemoQueue.length) {
      input.value = quickDemoQueue.shift();
      form.requestSubmit();
    }
  });
}

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});

for (const starter of document.querySelectorAll(".starter-card")) {
  starter.addEventListener("click", () => {
    input.value = starter.dataset.prompt;
    form.requestSubmit();
  });
}

document.querySelector("#new-chat").addEventListener("click", () => {
  conversationId = crypto.randomUUID();
  messages.replaceChildren();
  document.querySelector(".chat")?.classList.remove("is-active");
  document.querySelector("#workspace-start")?.removeAttribute("hidden");
  status.textContent = "";
  input.value = "";
  input.focus();
});

renderChatHistory();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  if (documentBusy) {
    status.textContent = "Дождитесь распознавания документа.";
    return;
  }
  if (voiceBusy) {
    status.textContent = "Завершите запись и дождитесь распознавания.";
    return;
  }
  const message = input.value.trim();
  if (!message) {
    status.textContent = "Введите сообщение.";
    input.focus();
    return;
  }

  const pendingMessage = addMessage("Вы", message, true);
  const processingMessage = element("li", "message processing-message");
  processingMessage.append(
    element("strong", "", "Помощник"),
    element("p", "", "Проверяю данные банка…"),
  );
  messages.append(processingMessage);
  messages.scrollTop = messages.scrollHeight;
  input.value = "";
  input.readOnly = true;
  submit.disabled = true;
  for (const prompt of chatButtons) prompt.disabled = true;
  status.textContent = "Ждём ответ…";

  try {
    const response = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      const error = new Error(typeof detail.detail === "string" ? detail.detail : "Сервис ответил ошибкой " + response.status + ".");
      error.status = response.status;
      throw error;
    }
    const result = await response.json();
    processingMessage.remove();
    try {
      renderBank(result.bank_state);
    } catch {
      bankError.hidden = false;
    }
    const reply = addMessage("Помощник", result.reply, false, result.steps, result.trace);
    const traceStatus = document.querySelector("#assistant-trace-status");
    if (traceStatus) {
      const checkCount = (result.trace?.checks ?? []).length;
      traceStatus.textContent = checkCount
        ? "Получены данные и выполнены " + checkCount + " проверок."
        : "Ответ сформирован по проверенным банковским данным.";
    }
    appendGenerativeUI(reply, result, message);
    if (result.pending_payment) appendDraft(reply, result.pending_payment);
    if (result.pending_action) appendAction(reply, result.pending_action);
    if (result.forecast) appendForecastObligations(reply, result.forecast);
    if (result.cancelled_action_id) {
      for (const card of messages.querySelectorAll("[data-bank-action-id]")) {
        if (card.dataset.bankActionId === result.cancelled_action_id) card.dispatchEvent(new Event("bank-action-cancelled"));
      }
    }
    appendSources(reply, result.sources ?? []);
    void loadAudit();
    const modelLabels = {
      responded: "OpenRouter ответил",
      local: "Обработано локально",
      unavailable: "OpenRouter недоступен · локальный ответ",
      not_configured: "OpenRouter не настроен · локальный ответ",
    };
    if (modelLabels[result.openrouter_status]) {
      reply.append(element("p", "chat-engine", modelLabels[result.openrouter_status]));
      messages.scrollTop = messages.scrollHeight;
    }
    status.textContent = "";
  } catch (error) {
    processingMessage.remove();
    pendingMessage.remove();
    input.value = message;
    quickDemoQueue = [];
    status.textContent = error?.status === 500
      ? "Банковский сервис временно недоступен. Операция не выполнена; запрос оставлен в поле ввода. Повторите позже."
      : (error?.name === "TimeoutError"
        ? "Банк не ответил вовремя."
        : error instanceof Error && error.message !== "Failed to fetch"
          ? error.message
          : "Не удалось получить данные банка.") + " Повторите запрос или откройте выписку в меню.";
  } finally {
    input.readOnly = false;
    submit.disabled = false;
    for (const prompt of chatButtons) prompt.disabled = false;
    if (disableFailureAfterChat) {
      disableFailureAfterChat = false;
      try {
        await setDemoFailureMode(false);
      } catch {
        failureStatus.textContent = "Не удалось автоматически выключить режим сбоя. Отключите его в настройках.";
      }
    }
    if (quickDemoQueue.length) {
      input.value = quickDemoQueue.shift();
      setTimeout(() => form.requestSubmit(), 0);
    }
    if (!document.querySelector("#assistant").hidden) input.focus();
  }
});
