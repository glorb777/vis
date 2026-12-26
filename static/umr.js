const form = document.getElementById("umr");
const jump = document.getElementById("jump");
jump.addEventListener("change", () => document.getElementById(jump.value).scrollIntoView());
for (const list of form.querySelectorAll(".umr-list")) {
  const rows = [...list.querySelectorAll('input[name="include"]')];
  if (!rows.length) continue;
  const count = () => list.querySelector(".umr-total").textContent =
    rows.filter(r => r.checked).length + " из " + rows.length;
  list.addEventListener("change", count);
  for (const button of list.querySelectorAll("[data-check]")) {
    button.onclick = () => {
      rows.forEach(r => r.checked = button.dataset.check === "all");
      count();
    };
  }
}
form.addEventListener("submit", async event => {
  const button = event.submitter;
  if (button?.value !== "download") return;
  event.preventDefault();
  const status = document.getElementById("umr-status");
  const data = new FormData(form);
  data.set("action", "download");
  status.textContent = "Формируем Word…";
  button.disabled = true;
  try {
    const response = await fetch(location.pathname, {method:"POST", body:data});
    if (!response.ok || !response.headers.has("X-UMR-Revision")) {
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      status.textContent = doc.querySelector(".error")?.textContent || "Проверьте данные и вход в приложение.";
      return;
    }
    const url = URL.createObjectURL(await response.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "УМР_" + data.get("start") + "_" + data.get("end") + ".docx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    form.elements.revision.value = response.headers.get("X-UMR-Revision");
    status.textContent = "Отчёт сформирован. Черновик сохранён.";
    if ([...form.querySelectorAll('input[type="file"]')].some(f => f.files.length) ||
        form.querySelector('input[name^="remove_"]:checked')) location.reload();
  } catch {
    status.textContent = "Не удалось скачать отчёт. Проверьте подключение к приложению.";
  } finally {
    button.disabled = false;
    setTimeout(() => status.textContent = "", 6500);
  }
});
