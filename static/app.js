"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const page = document.body.dataset;
const number = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 3});
const money = value => number.format(value) + " ₽";
const toast = $("#toast");
const refresh = $("#refresh");
let toastTimer;
let sending = false;
let offset = Number(page.now) * 1000 - Date.now();

function notify(message, error = false) {
  clearTimeout(toastTimer);
  const target = $("dialog[open]") || document.body;
  target.append(toast);
  toast.textContent = message;
  toast.classList.toggle("error", error);
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 6000 : 3600);
}

const lastMessage = sessionStorage.getItem("receipt");
if (lastMessage) {
  sessionStorage.removeItem("receipt");
  notify(lastMessage);
}

function showDialog(id) {
  const dialog = document.getElementById(id);
  dialog.showModal();
  dialog.scrollTop = 0;
}

$$("[data-open]").forEach(button => button.onclick = () => showDialog(button.dataset.open));
$$("[data-close]").forEach(button => button.onclick = () => button.closest("dialog").close());
$$("[data-print]").forEach(button => button.onclick = () => window.print());
$$("dialog").forEach(dialog => {
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) {
      dialog.close();
    }
  });
  dialog.addEventListener("close", () => {
    if (dialog.contains(toast)) toast.hidden = true;
    if (!refresh.hidden && !$("dialog[open]")) location.reload();
  });
});

$$("[data-tab]").forEach(button => button.onclick = () => {
  const key = button.dataset.tab;
  const panel = $('[data-panel="' + key + '"]');
  const group = panel.closest("[data-tabs]");
  $$("[data-panel]", group).forEach(item => { item.hidden = item !== panel; });
  $$("[data-tab]", group).forEach(item => {
    item.classList.toggle("selected", item.dataset.tab === key);
    item.setAttribute("aria-pressed", String(item.dataset.tab === key));
  });
  if (button.dataset.scroll) group.scrollIntoView({behavior: "smooth", block: "nearest"});
});

const thumbnails = $$("[data-photo]");
let photoIndex = 0;
function selectPhoto(index) {
  photoIndex = (index + thumbnails.length) % thumbnails.length;
  const image = $("img", thumbnails[photoIndex]);
  for (const main of [$("#photo"), $("#big-photo")]) {
    main.src = image.src;
    main.alt = "Bugatti Chiron, " + image.alt;
  }
  $$("[data-counter]").forEach(el => { el.textContent = photoIndex + 1; });
  thumbnails.forEach((el, i) => el.setAttribute("aria-pressed", String(photoIndex === i)));
}
thumbnails.forEach((el, index) => el.onclick = () => selectPhoto(index));
$$("[data-move]").forEach(el => el.onclick = () => selectPhoto(photoIndex + Number(el.dataset.move)));
document.addEventListener("keydown", event => {
  if (!$("#lightbox[open]") && !event.target.closest(".gallery")) return;
  if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
    selectPhoto(photoIndex + (event.key === "ArrowRight" ? 1 : -1));
  }
});

$$("[data-share],[data-copy]").forEach(button => button.onclick = async () => {
  const value = button.dataset.copy || new URL(button.dataset.share, location.origin).href;
  try {
    await navigator.clipboard.writeText(value);
    notify(button.dataset.share ? "Ссылка на лот скопирована" : "Скопировано");
  } catch {
    window.prompt("Скопируйте значение", value);
  }
});

const favoriteKey = id => "lotchain.favorite." + page.user + "." + id;
const liked = id => localStorage.getItem(favoriteKey(id)) === "1";
function filterLots(filter) {
  $$("[data-filter]").forEach(b => b.classList.toggle("selected", b.dataset.filter === filter));
  $$("[data-kind]").forEach(item => {
    item.hidden = filter === "liked" ? !liked(item.dataset.id) : filter !== "all" && item.dataset.kind !== filter;
  });
  $("#no-lots").hidden = !!$("[data-kind]:not([hidden])");
}
$$("[data-filter]").forEach(el => el.onclick = () => filterLots(el.dataset.filter));
$$("[data-like]").forEach(button => {
  const id = button.dataset.like;
  function paint() {
    button.classList.toggle("liked", liked(id));
    button.setAttribute("aria-pressed", String(liked(id)));
    button.title = liked(id) ? "Убрать из избранного" : "В избранное";
    button.setAttribute("aria-label", button.title);
  }
  paint();
  button.onclick = () => {
    localStorage.setItem(favoriteKey(id), liked(id) ? "0" : "1");
    paint();
    if ($("[data-filters]")) filterLots($(".filters .selected").dataset.filter);
    notify(liked(id) ? "Лот добавлен в избранное" : "Лот удалён из избранного");
  };
});

async function sendForm(form, submitter) {
  if (sending) return;
  sending = true;
  const data = new FormData(form, submitter || undefined);
  for (const key of ["user", "csrf", "tip"]) data.set(key, page[key]);
  if (form.id === "bid-form") data.set("amount", String(readAmount()));
  if (submitter) submitter.disabled = true;
  try {
    const response = await fetch(form.action, {method: "POST", body: new URLSearchParams(data)});
    const result = await response.json();
    if (!response.ok) {
      if (result.stale) {
        sessionStorage.setItem("receipt", result.error);
        location.reload();
        return;
      }
      notify(result.error || "Операция отклонена", true);
      return;
    }
    sessionStorage.setItem("receipt", result.message);
    if (result.target) location.assign(result.target);
    else location.reload();
  } catch {
    notify("Нет ответа от узла. Проверьте историю операций перед повтором.", true);
  } finally {
    sending = false;
    if (submitter) submitter.disabled = false;
  }
}

const amount = $("#amount");
const readAmount = () => Number(amount.value.replace(/\D/g, ""));
if (amount) {
  const min = Number(amount.dataset.min);
  const step = Number(amount.dataset.step);
  const funds = Number(amount.dataset.funds);
  const adjust = () => {
    const value = readAmount();
    $('[data-delta="-1"]').disabled = value <= min;
    $('[data-delta="1"]').disabled = value + step > funds;
  };
  amount.onfocus = () => { amount.value = String(readAmount()); amount.select(); };
  amount.oninput = () => {
    amount.value = amount.value.replace(/[^0-9]/g, "").slice(0, 13);
    adjust();
  };
  amount.onblur = () => { amount.value = money(readAmount()); };
  $$("[data-delta]").forEach(button => button.onclick = () => {
    const newValue = readAmount() + Number(button.dataset.delta) * step;
    amount.value = money(Math.max(min, newValue));
    adjust();
  });
  adjust();
  $("#bid-form").onsubmit = event => {
    event.preventDefault();
    const value = readAmount();
    if (value < min || (value - min) % step !== 0) {
      notify("Минимум " + money(min) + ", шаг " + money(step) + ".", true);
      return;
    }
    if (value > funds) {
      notify("Недостаточно средств. Доступно " + money(funds) + ".", true);
      return;
    }
    $("#bid-total").textContent = money(value);
    $("#remaining").textContent = money(funds - value);
    showDialog("confirm-bid");
  };
  $("#sign-bid").onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    await sendForm($("#bid-form"));
    button.disabled = false;
  };
}

$$('form[method="post"]:not(#bid-form)').forEach(form => form.onsubmit = event => {
  event.preventDefault();
  sendForm(form, event.submitter);
});
$$("[data-calculate]").forEach(form => {
  const calculate = () => {
    const quantity = form.elements.quantity.value;
    const price = form.elements.price.value;
    $("[data-total]", form).textContent = /^\d+$/.test(quantity) && /^\d+$/.test(price)
      ? money(BigInt(quantity) * BigInt(price)) : "Проверьте сумму";
  };
  form.addEventListener("input", calculate);
  calculate();
});

if ($("#verify")) {
  const output = $("#verification");
  $("#verify").onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    output.hidden = false;
    output.className = "notice";
    output.textContent = "Проверка подписей и повторное исполнение контрактов…";
    try {
      const response = await fetch("/api/verify");
      const data = await response.json();
      output.classList.add(response.ok ? "success" : "error");
      output.textContent = data.message || data.error;
    } catch {
      output.classList.add("error");
      output.textContent = "Узел недоступен. Повторите проверку позже.";
    } finally { button.disabled = false; }
  };
  $("#search").oninput = event => {
    const query = event.target.value.toLowerCase().trim().replace(/^#/, "");
    $$("[data-search]").forEach(el => {
      el.hidden = !el.dataset.search.toLowerCase().includes(query);
    });
    $("#no-blocks").hidden = !!$("[data-search]:not([hidden])");
  };
  const model = $("#model");
  const calculate = () => {
    const [sales, bids, other] = $$("input", model).map(input => Number(input.value));
    const total = sales * (2 + bids) + other;
    const valid = !$("input:invalid", model);
    $("#daily").textContent = valid ? number.format(total) : "Нет данных";
    $("#tps").textContent = valid ? number.format(total / 86400) + " оп/с" : "Нет данных";
    $("#storage").textContent = valid ? number.format(total * 30 * Number(model.dataset.bytes) / 1048576) + " МиБ" : "Нет данных";
  };
  model.oninput = calculate;
  calculate();
}

refresh.onclick = () => location.reload();
function tick() {
  const now = Math.floor((Date.now() + offset) / 1000);
  $$("[data-end]").forEach(el => {
    const seconds = Math.max(0, Number(el.dataset.end) - now);
    el.textContent = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
      .map(value => String(value).padStart(2, "0")).join(":");
  });
}
async function sync() {
  if (document.hidden || sending) return;
  try {
    const response = await fetch("/api/status");
    if (!response.ok) throw new Error();
    const status = await response.json();
    offset = status.time * 1000 - Date.now();
    if (status.tip !== page.tip || status.user !== page.user) {
      if ($("dialog[open],input:focus,details[open]")) refresh.hidden = false;
      else location.reload();
    }
    if ($(".network").classList.contains("offline")) location.reload();
  } catch {
    $(".network").classList.add("offline");
    $(".network").textContent = "Нет связи с локальной сетью";
  }
}
tick();
setInterval(tick, 500);
setInterval(sync, 3000);
document.addEventListener("visibilitychange", sync);
window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
