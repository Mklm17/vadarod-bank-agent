const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const submit = form.querySelector("button");
const messages = document.querySelector("#messages");
const status = document.querySelector("#chat-status");

function addMessage(author, text, fromUser = false) {
  const item = document.createElement("li");
  item.className = fromUser ? "message message-user" : "message";

  const label = document.createElement("strong");
  label.textContent = author;
  const body = document.createElement("p");
  body.textContent = text;

  item.append(label, body);
  messages.append(item);
  messages.scrollTop = messages.scrollHeight;
  return item;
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
  status.textContent = "Ждём ответ сервера…";

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error("Chat request failed");

    const result = await response.json();
    addMessage("Помощник", result.reply);
    status.textContent = "";
  } catch {
    pendingMessage.remove();
    input.value = message;
    status.textContent = "Не удалось получить ответ. Отправьте сообщение ещё раз.";
  } finally {
    input.readOnly = false;
    submit.disabled = false;
    input.focus();
  }
});
