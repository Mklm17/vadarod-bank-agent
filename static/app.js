const views = [...document.querySelectorAll(".view")];
const navigation = [...document.querySelectorAll(".navigation a")];
const numberFormat = new Intl.NumberFormat("ru-BY", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dateFormat = new Intl.DateTimeFormat("ru-BY", { day: "numeric", month: "short", timeZone: "UTC" });
const search = document.querySelector("#operation-search");
const direction = document.querySelector("#operation-direction");
const bankError = document.querySelector("#bank-error");
const retry = document.querySelector("#bank-retry");
const accountDetails = document.querySelector("#account-details");
const dialog = document.querySelector("#details");
const detailsTitle = document.querySelector("#details-title");
const detailsList = document.querySelector("#details-list");
const detailsStatus = document.querySelector("#details-status");
const paymentAction = document.querySelector("#payment-action");
const cancelPayment = document.querySelector("#cancel-payment");
const closeDetails = document.querySelector("#close-details");
const statusNames = { awaiting: "Ожидает подтверждения", completed: "Проведён", cancelled: "Отменён" };
let bankState;

function showView(focus = false) {
  const hash = location.hash.slice(1);
  if (hash === "content") return;
  const target = views.find((view) => view.id === hash) ?? views[0];
  for (const view of views) view.hidden = view !== target;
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

function operationRow(operation) {
  const incoming = operation.amount_minor > 0;
  const row = element("div", "ledger-row");
  const marker = element("span", incoming ? "row-icon incoming" : "row-icon");
  marker.append(icon(incoming ? "in" : "out"));
  const name = element("span", "row-main");
  name.append(element("strong", "", operation.name), element("span", "", operation.purpose));
  const date = element("span", "row-meta", formatDate(operation.date) + " · " + operation.category);
  const sign = incoming ? "+" : "−";
  const amount = element("strong", incoming ? "row-amount incoming" : "row-amount", sign + formatAmount(operation.amount_minor) + " ");
  amount.append(element("small", "", bankState.account.currency));
  row.append(marker, name, date, amount);
  return row;
}

function renderOperations(container, items) {
  if (!items.length) {
    container.replaceChildren(element("p", "empty-state", "По этому запросу операций нет."));
    return;
  }
  container.replaceChildren(...items.map(operationRow));
}

function filterOperations() {
  if (!bankState) return;
  const query = search.value.trim().toLocaleLowerCase("ru");
  const list = bankState.operations.filter((operation) => {
    const matchesText = [operation.name, operation.category, operation.purpose]
      .some((value) => value.toLocaleLowerCase("ru").includes(query));
    const matchesDirection = direction.value === "all" ||
      direction.value === (operation.amount_minor > 0 ? "incoming" : "outgoing");
    return matchesText && matchesDirection;
  });
  renderOperations(document.querySelector("#all-operations"), list);
}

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
  detailsStatus.textContent = notice || (awaiting ? "Операция изменит только демобаланс." : "");
  paymentAction.hidden = payment.status === "cancelled";
  paymentAction.textContent = awaiting ? "Подтвердить демоплатёж" : "Повторить платёж";
  paymentAction.onclick = () => updatePayment(payment.id, awaiting ? "confirm" : "repeat");
  cancelPayment.hidden = !awaiting;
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
  document.querySelector("[data-balance] span").textContent = formatAmount(account.balance_minor);
  document.querySelector("[data-balance] small").textContent = account.currency;
  document.querySelector("#account-ending").textContent = "•• " + account.reference.slice(-4);
  accountDetails.disabled = false;
  const pending = payments.filter((payment) => payment.status === "awaiting").length;
  document.querySelector("#payment-note").textContent = pending
    ? "Ожидают подтверждения: " + pending
    : "Платёжные поручения";
  renderOperations(document.querySelector("#recent-operations"), operations.slice(0, 3));
  filterOperations();
  document.querySelector("#payment-list").replaceChildren(...(
    payments.length ? payments.map(renderPayment) : [element("p", "empty-state", "Поручений пока нет.")]
  ));
  bankError.hidden = true;
}

retry.addEventListener("click", loadBank);
search.addEventListener("input", filterOperations);
direction.addEventListener("change", filterOperations);
accountDetails.addEventListener("click", () => {
  const { account } = bankState;
  showDetails("Реквизиты счёта", [
    ["Владелец", account.owner],
    ["Демо-счёт", account.reference],
    ["Валюта", account.currency],
  ]);
});
loadBank();

const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const submit = form.querySelector("button");
const messages = document.querySelector("#messages");
const status = document.querySelector("#chat-status");
const prompts = [...document.querySelectorAll(".prompt")];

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
      body: JSON.stringify({ message }),
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error("Chat request failed");
    const result = await response.json();
    renderBank(result.bank_state);
    const reply = addMessage("Помощник", result.reply, false, result.steps);
    if (result.pending_payment) appendDraft(reply, result.pending_payment);
    status.textContent = "";
  } catch {
    pendingMessage.remove();
    input.value = message;
    status.textContent = "Не удалось получить ответ. Отправьте сообщение ещё раз.";
  } finally {
    input.readOnly = false;
    submit.disabled = false;
    for (const prompt of prompts) prompt.disabled = false;
    if (!document.querySelector("#assistant").hidden) input.focus();
  }
});
