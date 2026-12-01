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
const newPaymentButtons = [...document.querySelectorAll("[data-new-payment]")];
const newDocument = document.querySelector("#new-document");
const documentForm = document.querySelector("#document-form");
const documentStatus = document.querySelector("#document-status");
const recipientMode = document.querySelector("#recipient-mode");
const directoryRecipient = document.querySelector("#document-recipient");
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
    detailsList.append(element("dt", "", label), element("dd", "", value));
  }
  detailsStatus.textContent = "";
  paymentAction.hidden = true;
  paymentAction.onclick = null;
  cancelPayment.hidden = true;
  cancelPayment.onclick = null;
  if (!dialog.open) dialog.showModal();
}

function operationRow(operation, currency) {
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
  return row;
}

function renderOperations(container, items, currency = bankState.account.currency) {
  if (!items.length) {
    container.replaceChildren(element("p", "empty-state", "По этому запросу операций нет."));
    return;
  }
  container.replaceChildren(...items.map((item) => operationRow(item, currency)));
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
  renderOperations(document.querySelector("#all-operations"), list, selectedStatementAccount().currency);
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
  open.addEventListener("click", () => showPayment(payment));
  row.append(marker, description, element("strong", "row-amount", amount), open);
  return row;
}

function showPayment(payment, notice = "") {
  const { account } = bankState;
  showDetails("Платёжное поручение № " + payment.id, [
    ["Статус", statusNames[payment.status]],
    ["Счёт списания", account.reference],
    ["Получатель", payment.name],
    ["Счёт получателя", payment.reference],
    ["УНП", payment.unp],
    ["БИК", payment.bic],
    ["Сумма", formatAmount(payment.amount_minor) + " " + account.currency],
    ["Назначение", payment.purpose],
  ]);
  const awaiting = payment.status === "awaiting";
  const draft = payment.status === "draft";
  detailsStatus.textContent = notice || (awaiting ? "Операция изменит только демобаланс." : "");
  paymentAction.hidden = payment.status === "cancelled";
  paymentAction.textContent = draft ? "На подпись" : awaiting ? "Подтвердить демоплатёж" : "Повторить платёж";
  paymentAction.onclick = () => updatePayment(payment.id, draft ? "submit" : awaiting ? "confirm" : "repeat");
  cancelPayment.hidden = !awaiting && !draft;
  cancelPayment.onclick = () => updatePayment(payment.id, "cancel");
}

dialog.addEventListener("cancel", (event) => {
  if (closeDetails.disabled) event.preventDefault();
});

async function updatePayment(id, action) {
  paymentAction.disabled = true;
  cancelPayment.disabled = true;
  closeDetails.disabled = true;
  detailsStatus.textContent = "Обновляем поручение…";

  try {
    const response = await fetch("/api/payments/" + encodeURIComponent(id) + "/" + action, {
      method: "POST",
      signal: AbortSignal.timeout(10000),
    });
    const payment = await response.json();
    if (!response.ok) {
      detailsStatus.textContent = payment.detail || "Не удалось обновить поручение.";
      return;
    }

    await loadBank();
    const notices = {
      repeat: "Черновик готов. Проверьте сумму и реквизиты перед подтверждением.",
      submit: "Поручение на подписи. Для проведения подтвердите демоплатёж.",
      confirm: "Демоплатёж проведён.",
      cancel: "Демоплатёж отменён.",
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
    const response = await fetch("/api/bank", { signal: AbortSignal.timeout(10000) });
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
  document.querySelector("[data-owner]").textContent = account.owner;
  renderMainBalance();
  document.querySelector("[data-balance] small").textContent = account.currency;
  document.querySelector("#account-ending").textContent = "•• " + account.reference.slice(-4);
  for (const button of accountDetailButtons) button.disabled = false;
  for (const button of newPaymentButtons) button.disabled = false;
  for (const button of rateButtons) button.disabled = false;
  const previous = statementAccount.value;
  statementAccount.replaceChildren(...state.accounts.map((entry) => {
    const option = element("option", "", entry.currency + " · " + entry.reference);
    option.value = entry.reference;
    return option;
  }));
  if (state.accounts.some((entry) => entry.reference === previous)) statementAccount.value = previous;
  renderAccounts();
  const pending = payments.filter((payment) => payment.status === "awaiting").length;
  document.querySelector("#payment-note").textContent = pending
    ? "Ожидают подтверждения: " + pending
    : "Платёжные поручения";
  renderOperations(document.querySelector("#recent-operations"), operations.slice(0, 3));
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

function filterPayments() {
  if (!bankState) return;
  const payments = bankState.payments.filter((payment) =>
    paymentFilter.value === "all" || payment.status === paymentFilter.value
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
for (const button of newPaymentButtons) {
  button.addEventListener("click", () => {
    documentForm.reset();
    toggleRecipientFields();
    const start = element("option", "", "Выберите контрагента");
    start.value = "";
    directoryRecipient.replaceChildren(start, ...bankState.counterparties.map((recipient) => {
      const option = element("option", "", recipient.name);
      option.value = recipient.unp;
      return option;
    }));
    document.querySelector("#document-account").textContent = bankState.account.reference;
    documentStatus.textContent = "";
    newDocument.showModal();
  });
}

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
    const reply = await fetch(checking ? "/api/payments/check" : "/api/payments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        recipient,
        amount_minor: Math.round(Number(amount) * 100),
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
    ["Демо-счёт", account.reference],
    ["Валюта", account.currency],
  ]);
}
for (const button of accountDetailButtons) button.addEventListener("click", showAccountDetails);

const demoEmployees = [
  { name: "Сотрудник DEMO-01", amount: 92000 },
  { name: "Сотрудник DEMO-02", amount: 78000 },
];
const moduleDetails = {
  "payroll-payments": ["Зарплата и прочие выплаты", [
    ["Реестр", "Демо № 01"], ["Статус", "Черновик"],
    ["Сотрудников", String(demoEmployees.length)],
    ["Итого", formatAmount(demoEmployees.reduce((sum, employee) => sum + employee.amount, 0)) + " BYN"],
  ]],
  employees: ["Список сотрудников на выплату",
    demoEmployees.map((employee) => [employee.name, formatAmount(employee.amount) + " BYN"])],
  "tax-certificate": ["Об исполнении налоговых обязательств", [
    ["Документ", "Образец DEMO-01"], ["Статус", "Демонстрационная справка"],
  ]],
  "fund-certificate": ["Об отсутствии обязательств перед Фондом", [
    ["Документ", "Образец DEMO-02"], ["Статус", "Демонстрационная справка"],
  ]],
  "salary-project": ["Зарплатный проект", [
    ["Сотрудники", "Демореестр"], ["Доступные данные", "Список сотрудников и суммы выплат"],
  ]],
  cards: ["Корпоративные карты", [
    ["Карта", "Демокарта •• 4815"], ["Счёт", "DEMO-BYN-4815"], ["Валюта", "BYN"],
  ]],
  credit: ["Кредиты", [["Демокаталог", "Оборотное и инвестиционное финансирование"]]],
  deposit: ["Депозиты", [["Демокаталог", "Срочный депозит для бизнеса"]]],
};

for (const button of document.querySelectorAll("[data-module]")) {
  button.addEventListener("click", () => showDetails(...moduleDetails[button.dataset.module]));
}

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
  label.textContent = found.length ? "Найдено: " + found.length : "В демосправочнике совпадений нет.";
  if (found.length) showDetails("Контрагенты", found.map((item) => [item.name, item.unp + " · " + item.reference]));
});

loadBank();

const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const submit = form.querySelector("button");
const messages = document.querySelector("#messages");
const status = document.querySelector("#chat-status");
const prompts = [...document.querySelectorAll(".prompt")];
const conversationId = crypto.randomUUID();

function addMessage(author, text, fromUser = false, steps = []) {
  const item = element("li", fromUser ? "message message-user" : "message");
  item.append(element("strong", "", author), element("p", "", text));
  if (steps.length) {
    const explanation = element("details");
    const list = element("ol");
    list.append(...steps.map((step) => element("li", "", step)));
    explanation.append(element("summary", "", "Как получен ответ"), list);
    item.append(explanation);
  }
  messages.append(item);
  messages.scrollTop = messages.scrollHeight;
  return item;
}

function appendDraft(message, payment) {
  const card = element("div", "draft-preview");
  const open = element("button", "button secondary", "Открыть поручение № " + payment.id);
  open.type = "button";
  open.addEventListener("click", () => {
    showPayment(bankState.payments.find((current) => current.id === payment.id) ?? payment);
  });
  card.append(
    element("strong", "", payment.name),
    element("p", "", formatAmount(payment.amount_minor) + " " + bankState.account.currency + " · " + payment.purpose),
    open,
  );
  message.append(card);
  messages.scrollTop = messages.scrollHeight;
}

function appendSources(message, sources) {
  const labels = new Map([
    ["overview", "Счета"], ["operations", "Выписка"],
    ["payments", "Расчёты"], ["services", "Сервисы"],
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

for (const prompt of prompts) {
  prompt.addEventListener("click", () => {
    input.value = prompt.textContent.trim();
    form.requestSubmit();
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  const message = input.value.trim();
  if (!message) {
    status.textContent = "Введите сообщение.";
    input.focus();
    return;
  }

  const pendingMessage = addMessage("Вы", message, true);
  input.value = "";
  input.readOnly = true;
  submit.disabled = true;
  for (const prompt of prompts) prompt.disabled = true;
  status.textContent = "Ждём ответ…";

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) throw new Error("Chat request failed");
    const result = await response.json();
    renderBank(result.bank_state);
    const reply = addMessage("Помощник", result.reply, false, result.steps);
    if (result.pending_payment) appendDraft(reply, result.pending_payment);
    appendSources(reply, result.sources ?? []);
    status.textContent = "";
  } catch {
    pendingMessage.remove();
    input.value = message;
    status.textContent = "Не удалось получить данные банка. Повторите запрос или откройте выписку в меню.";
  } finally {
    input.readOnly = false;
    submit.disabled = false;
    for (const prompt of prompts) prompt.disabled = false;
    if (!document.querySelector("#assistant").hidden) input.focus();
  }
});
