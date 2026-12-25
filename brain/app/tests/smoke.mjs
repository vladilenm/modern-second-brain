// Сквозная проверка панели на тестовой базе: вход, показатели, поиск с фильтром, карточка записи, «Готово» и «Вернуть»,
// «Проекты», «База», «Граф» и первый запуск с экраном «Настройка», затем «Настройки»: выбор модели,
// «Проверить всё», кто подключён по MCP, «Есть обновление».
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
// Тестовый сервер панели в своей папке; mode "setup" — первый запуск с подменёнными связкой ключей и провайдером.
async function start(mode) {
  const dir = await mkdtemp(join(tmpdir(), "brain-app-test-"));
  const proc = spawn(process.env.PYTHON || "/usr/bin/python3", [join(root, "tests/app_fixture.py"), dir, ...mode],
    { cwd: root, stdio: ["ignore", "pipe", "inherit"] });
  const line = await new Promise((ok, fail) => {
    createInterface({ input: proc.stdout }).once("line", ok);
    proc.once("exit", (code) => fail(new Error(`сервер завершился с кодом ${code}`)));
  });
  return { dir, proc, url: JSON.parse(line).url };
}

const main = await start([]);
const firstRun = await start(["setup"]);
const hasty = await start(["setup"]); // человек вставил ключ и сразу нажал «Готово»
const { url } = main;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome", headless: true });
const failures = [];

try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  // Шрифты с Google Fonts не нужны: проверка не должна ходить в сеть.
  await ctx.route(/^https:\/\/fonts\./, (route) => route.fulfill({ contentType: "text/css", body: "" }));
  const page = await ctx.newPage();
  page.on("pageerror", (error) => failures.push(error.stack));
  // 409 сценарий вызывает сам (фоновая синхронизация выключена): браузер пишет такой ответ в консоль как ошибку.
  page.on("console", (message) => {
    if (message.type() === "error" && !/status of 409/.test(message.text())) failures.push(message.text());
  });

  await page.goto(url);
  await page.locator("#stats").waitFor({ timeout: 5000 });
  assert.equal(new URL(page.url()).search, "", "токен убран из адреса после входа");
  assert.match(await page.locator("#stats").innerText(), /1\s+задача просрочена/);
  assert.match(await page.locator("#att-list").innerText(), /Выложить пост/);

  // Поиск: запись находится по названию, фильтр «Задачи» показывает задачу из карточки.
  await page.locator("#q").fill("субтитры");
  await page.locator("#res [data-id]").first().waitFor();
  assert.match(await page.locator("#res").innerText(), /Субтитры для рилса/);
  await page.locator('[data-f="type"][data-v="todo"]').click();
  await page.locator("#res .ty", { hasText: "задача" }).waitFor();
  assert.match(await page.locator("#res").innerText(), /Проверить шрифт на телефоне/);

  // Карточка записи открывается по Enter и закрывается по Esc.
  await page.locator("#q").press("Enter");
  await page.locator(".rp h2", { hasText: "Субтитры для рилса" }).waitFor();
  assert.match(page.url(), /#\?record=\d+$/);
  await page.keyboard.press("Escape");
  await page.locator(".rp").waitFor({ state: "detached" });

  // «Готово» убирает задачу, «Вернуть» возвращает.
  await page.locator("#att-list [data-done]").first().click();
  await page.locator(".toast", { hasText: "Задача закрыта" }).waitFor();
  assert.doesNotMatch(await page.locator("#att-list").innerText(), /Выложить пост/);
  await page.locator(".toast button").click();
  await page.locator("#att-list", { hasText: "Выложить пост" }).waitFor();

  // «Проекты»: тема, «Готово» и «Вернуть», переименование и «Вернуть», отвязка папки и «Вернуть», запись и «Назад».
  const club = () => page.locator("h1").filter({ hasText: /^Клуб$/ });
  await page.locator(".lg-sidebar-menu-button", { hasText: "Проекты" }).click();
  await page.locator(".pcard", { hasText: "Клуб" }).click();
  await club().waitFor();
  assert.match(decodeURIComponent(page.url()), /#topic\/Клуб$/);
  await page.locator("#t-task [data-done]").first().click();
  await page.locator(".toast", { hasText: "Задача закрыта" }).waitFor();
  assert.doesNotMatch(await page.locator("#t-task").innerText(), /Выложить пост/);
  await page.locator(".toast button").click();
  await page.locator("#t-task", { hasText: "Выложить пост" }).waitFor();

  await page.locator(".thead .menu > button").click();
  await page.locator(".menu-pop button", { hasText: "Переименовать" }).click();
  await page.locator("#dname").fill("Клуб 2");
  await page.locator("#dname").press("Enter");
  await page.locator("h1", { hasText: "Клуб 2" }).waitFor();
  await page.locator(".toast", { hasText: "переименована" }).locator("button").click();
  await club().waitFor();

  await page.locator('[data-unlink="club-landing"]').click();
  await page.locator(".toast", { hasText: "отвязана" }).waitFor();
  assert.equal(await page.locator(".folder").count(), 0);
  await page.locator(".toast button").click();
  await page.locator(".folder", { hasText: "club-landing" }).waitFor();

  await page.locator(".rec").first().click();
  await page.locator(".rp h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.goBack();
  await page.locator(".rp").waitFor({ state: "detached" });
  await club().waitFor();

  // «Спросить»: вопрос, ответ с источниками, запись из ответа, продолжение, «Стоп», ошибка, модель, удаление.
  await page.goto(new URL(url).origin + "/#topic/%D0%9A%D0%BB%D1%83%D0%B1");
  await page.locator("#ask-topic").click();
  await page.locator("#ask-examples").waitFor();
  await page.locator("#ask-text").fill("Что с субтитрами?");
  await page.locator("#ask-text").press("Enter");
  await page.locator(".ask-src li").first().waitFor();
  await page.waitForURL(/#ask\/\d+$/);
  assert.equal(await page.locator(".ask-src li").count(), 2, "выдуманный номер в источники не попал");
  assert.equal(await page.locator(".answer img").count(), 0, "ответ показан текстом, без разметки");
  assert.match(await page.locator(".ask-main .crumbs").innerText(), /Клуб/i);
  await page.locator(".answer button.cite").first().click();
  await page.locator(".rp h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await page.locator(".ask-q").count(), 1, "карточка записи разговор не сбрасывает");
  await page.locator("#ask-text").fill("медленно");
  await page.locator("#ask-send").click();
  await page.locator(".answer", { hasText: "слово3" }).waitFor();
  await page.locator("#ask-stop").click();
  await page.locator(".ask-a", { hasText: "Ответ остановлен" }).waitFor();
  // «Стоп», пока модель молчит: вопрос возвращается в поле, второй раз не уходит; набранное следующее не теряется.
  const asked = [];
  page.on("request", (r) => { if (r.method() === "POST" && new URL(r.url()).pathname === "/api/ask") asked.push(r.url()); });
  await page.locator("#ask-text").fill("молчи");
  await page.locator("#ask-send").click();
  await page.locator(".ask-step", { hasText: "Думаю" }).waitFor();
  await page.locator("#ask-stop").click();
  await page.locator("#ask-send").waitFor({ timeout: 2000 });
  assert.equal(await page.locator("#ask-text").inputValue(), "молчи");
  await page.locator("#ask-send").click();
  await page.locator(".ask-step", { hasText: "Думаю" }).waitFor();
  await page.locator("#ask-text").fill("следующий вопрос");
  await page.locator("#ask-stop").click();
  await page.locator("#ask-send").waitFor({ timeout: 2000 });
  assert.equal(await page.locator("#ask-text").inputValue(), "следующий вопрос");
  assert.equal(asked.length, 2, "«Стоп» не отправляет вопрос");
  await page.locator("#ask-text").fill("ошибка");
  await page.locator("#ask-send").click();
  await page.locator(".banner", { hasText: "баланс закончился" }).waitFor();
  assert.equal(await page.locator("#ask-text").inputValue(), "ошибка", "вопрос остаётся в поле");
  await page.waitForTimeout(400);
  await page.reload();
  await page.locator(".ask-a", { hasText: "Ответ остановлен" }).waitFor();
  assert.equal(await page.locator(".ask-q").count(), 2, "остановленный ответ сохранён, неудачный — нет");
  await page.locator("#ask-model").selectOption("gpt-6-nova");
  await page.locator(".toast", { hasText: "gpt-6-nova" }).waitFor();
  await page.locator("#ask-new").click();
  await page.locator("#ask-examples").waitFor();
  await page.locator(".ask-chat button").click();
  await page.locator(".dialog .danger").click();
  await page.locator(".ask-chat").waitFor({ state: "detached" });

  // «Сводка»: плашка на «Сегодня», вчерашний день, «раньше» и «позже», неделя.
  await page.goto(new URL(url).origin + "/#");
  await page.locator("#dg-teaser").click();
  await page.locator("#dg-title", { hasText: "Вчера" }).waitFor();
  assert.match(await page.locator('#dg-topics [data-topic="Клуб"]').innerText(), /Пишем без ё\s+решено/);
  assert.match(await page.locator("#dg-soon").innerText(), /Выложить пост\s+просрочено/);
  await page.locator("#dg-prev").click();
  await page.waitForURL(/#digest\?date=/);
  await page.locator("#dg-title", { hasNotText: "Вчера" }).waitFor();
  assert.equal(await page.locator("#dg-soon").count() , 0, "в сводке за прошлые дни «Скоро» нет");
  await page.locator("#dg-next").click();
  await page.locator("#dg-title", { hasText: "Вчера" }).waitFor();
  await page.locator(".ptools [role=radio]", { hasText: "Неделя" }).click();
  await page.locator("#dg-title", { hasText: "Неделя" }).waitFor();

  // «Разобрать старое»: пункт, вся тема разом и «Вернуть»; мелкая тема вливается в родителя и возвращается.
  await page.goto(new URL(url).origin + "/#");
  await page.locator("#attention [role=radio]", { hasText: "Без движения" }).click();
  await page.locator("#toreview").click();
  await page.locator("h1", { hasText: "Разобрать старое" }).waitFor();
  const promo = page.locator('[data-topic="Осенняя акция"]');
  assert.equal(await page.locator("#rv-facts .rv-row").count(), 3);
  await page.locator('[data-topic="Клуб"] [data-act="keep"]').click();
  await page.locator(".toast", { hasText: "1 пункт: осталось в работе" }).waitFor();
  assert.equal(await page.locator('[data-topic="Клуб"]').count(), 0);
  await promo.locator('.card-head [data-act="outdated"]').click();
  await page.locator(".toast", { hasText: "2 пункта: ушло в устаревшее" }).waitFor();
  await page.locator("#rv-facts .empty").waitFor();
  await page.locator(".toast").waitFor({ state: "detached" });
  await page.locator("#rv-last button").click(); // уведомление погасло, а вернуть всё ещё можно
  await promo.waitFor();
  assert.equal(await promo.locator(".rv-row").count(), 2);
  await promo.locator('.rv-row [data-act="outdated"]').first().click();
  await page.locator(".toast", { hasText: "1 пункт: ушло в устаревшее" }).waitFor();
  await page.route("**/api/review/facts", async (route) => { await new Promise((ok) => setTimeout(ok, 700)); await route.continue(); });
  await promo.locator('.rv-row [data-act="keep"]').first().click();
  await page.locator(".toast button").click();
  await page.locator(".toast", { hasText: "Вернул как было" }).waitFor();
  assert.match(await page.locator("#rv-last").innerText(), /осталось в работе/);
  await page.unroute("**/api/review/facts");
  await page.locator("#rv-last button").click();
  await page.locator("#rv-last").waitFor({ state: "detached" });
  assert.equal(await promo.locator(".rv-row").count(), 2);
  await page.locator('[data-merge="Осенняя акция"] [data-act="merge"]').click();
  await page.locator(".toast", { hasText: "«Осенняя акция» влита в «Клуб»" }).waitFor();
  assert.match(await page.locator('[data-topic="Клуб"]').innerText(), /Осенняя акция: Собрать отзывы/);
  await page.locator(".toast button").click();
  await promo.waitFor();
  assert.doesNotMatch(await promo.innerText(), /Осенняя акция: Собрать/);
  await page.locator('[data-merge="Осенняя акция"] [data-act="skip"]').click();
  await page.locator("#rv-topics .empty").waitFor();

  // «База»: тип знания и слово в адресе, карточка записи и «Назад», синхронизация (ответ сервера подменён).
  await page.locator(".lg-sidebar-menu-button", { hasText: "База" }).click();
  await page.locator("#feed .rcard").first().waitFor();
  await page.locator('[data-type="todo"]').click();
  await page.locator(".bcount", { hasText: "1 запись" }).waitFor();
  assert.match(await page.locator("#feed").innerText(), /Проверить шрифт на телефоне/);
  await page.locator("#bq").fill("субтитры");
  await page.waitForURL(/q=/);
  await page.locator(".bcount", { hasText: "1 запись" }).waitFor();
  await page.locator("#feed .rhead").first().click();
  await page.locator(".rp h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.goBack();
  await page.locator(".rp").waitFor({ state: "detached" });
  assert.match(decodeURIComponent(page.url()), /#base\?q=субтитры&type=todo$/);
  await page.route("**/api/sync", (route) => route.fulfill({
    status: 409, contentType: "application/json",
    body: JSON.stringify({ error: "Фоновая синхронизация выключена. Включи её в Настройках или запусти в терминале: brain sync" }),
  }));
  await page.locator("#syncbtn").click();
  await page.locator(".toast", { hasText: "Фоновая синхронизация выключена" }).waitFor();
  assert.equal(await page.locator("#syncbtn").isEnabled(), true);

  // «Граф»: карта, тема из поиска раскрывает записи, запись и «Назад», карточка, «Все записи», фильтр источника.
  // Узлы выбираются поиском: клик по точке холста в браузере без экрана ненадёжен.
  await page.locator(".lg-sidebar-menu-button", { hasText: "Граф" }).click();
  await page.locator(".gcanvas canvas").waitFor();
  await page.locator("#gstat", { hasText: "1 тема" }).waitFor();
  assert.match(await page.locator("#gstat").innerText(), /1 группа без темы/);
  await page.locator("#gq").fill("клуб");
  await page.locator("#gq").press("Enter");
  await page.locator(".gpanel h2", { hasText: /^Клуб$/ }).waitFor();
  assert.match(decodeURIComponent(page.url()), /#graph\?node=t:Клуб$/);
  await page.locator("#gstat", { hasText: "раскрыто 2 записи" }).waitFor();
  await page.locator(".gpanel .glist button", { hasText: "Субтитры для рилса" }).click();
  await page.locator(".gpanel h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.locator(".gpanel .gsum", { hasText: "Собрали рилс" }).waitFor();
  await page.goBack();
  await page.locator(".gpanel h2", { hasText: /^Клуб$/ }).waitFor();
  await page.goForward();
  await page.locator(".gpanel button", { hasText: "Открыть карточку" }).click();
  await page.locator(".rp h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.keyboard.press("Escape");
  await page.locator(".rp").waitFor({ state: "detached" });
  await page.locator(".gpanel h2", { hasText: "Субтитры для рилса" }).waitFor();
  await page.locator(".gbar .gseg [role=radio]", { hasText: "Все записи" }).click();
  await page.locator("#gstat", { hasText: "3 записи" }).waitFor();
  await page.locator("#gfbtn").click();
  await page.locator(".gpop label", { hasText: "Gmail" }).click();
  await page.locator("#gstat", { hasText: "2 записи" }).waitFor();
  assert.match(page.url(), /mode=all/);
  assert.match(page.url(), /off=gmail/);

  // Без WebGL граф не рисуется: вместо него — объяснение.
  const nogl = await ctx.newPage();
  await nogl.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (kind, ...args) {
      return String(kind).startsWith("webgl") ? null : original.call(this, kind, ...args);
    };
  });
  await nogl.goto(new URL(url).origin + "/#graph");
  await nogl.locator(".gmsg h2", { hasText: "3D недоступен в этом браузере" }).waitFor();
  await nogl.close();

  // Телефон: без горизонтальной прокрутки — на «Графе» и в «Базе».
  await page.setViewportSize({ width: 375, height: 812 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375);
  // На узком экране сайдбар спрятан: сначала открыть его кнопкой.
  await page.locator(".lg-sidebar-trigger").first().click();
  await page.locator(".lg-sidebar-menu-button", { hasText: "База" }).click();
  await page.locator("#feed .rcard").first().waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375);

  // Первый запуск: вместо разделов — «Настройка», ключ модели уходит в связку ключей, Claude Code найден,
  // Telegram с каналом проверяется, «Готово» ведёт в «Базу», дальше экран открывается как «Настройки».
  const setupCtx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await setupCtx.route(/^https:\/\/fonts\./, (route) => route.fulfill({ contentType: "text/css", body: "" }));
  const sp = await setupCtx.newPage();
  sp.on("pageerror", (error) => failures.push(error.stack));
  await sp.goto(firstRun.url);
  await sp.locator("h1", { hasText: "Настроим второй мозг" }).waitFor();
  assert.match(sp.url(), /#setup$/);
  assert.match(await sp.locator("#sbstep").innerText(), /шаг 1 из 5/);
  assert.equal(await sp.locator(".lg-sidebar-menu-button").count(), 0, "разделы спрятаны до конца настройки");
  await sp.goto(new URL(firstRun.url).origin + "/#base");
  await sp.waitForURL(/#setup$/);

  // «Готово» с непроверенным плохим ключом: остаёмся в настройке и показываем причину.
  await sp.locator("#mkey").fill("sk-wrong");
  await sp.locator("#finish").click();
  await sp.locator("#s-model .su-res.bad", { hasText: "HTTP 401" }).waitFor();
  await sp.locator("#s-model .su-saved button", { hasText: "Заменить" }).click();
  await sp.locator("#mkey").fill("sk-test");
  await sp.locator("#mcheck").click();
  await sp.locator("#s-model .su-res.ok", { hasText: "ключ работает" }).waitFor();
  await sp.locator("#s-model .pill.ok", { hasText: "готово" }).waitFor();
  // Ключ принят — появляется выбор модели; смена сохраняется сразу, без повторного ввода ключа.
  assert.match(await sp.locator("#mpick option").first().innerText(), /gpt-6-luna — рекомендуем/);
  await sp.locator("#mpick").selectOption("gpt-6-nova");
  await sp.locator("#s-model .su-res.ok", { hasText: "модель gpt-6-nova есть у провайдера" }).waitFor();
  assert.equal(JSON.parse(await readFile(join(firstRun.dir, "config.json"), "utf8")).llm.model, "gpt-6-nova");
  // Чужой список моделей не показывается: ни в подсказках другого провайдера, ни в выборе SimpleClaw.
  assert.equal(await sp.locator("#mmodels option").count(), 2);
  await sp.locator("#s-model .su-more summary").click();
  await sp.locator("#s-model .su-seg button", { hasText: "OpenAI" }).click();
  assert.equal(await sp.locator("#mmodels option").count(), 0, "у другого провайдера нет подсказок от SimpleClaw");
  await sp.locator("#s-model .su-seg button", { hasText: "SimpleClaw" }).click();
  await sp.locator("#s-model .su-more summary").click(); // при возврате к SimpleClaw раздел сворачивается
  await sp.locator("#mname").fill("foo-bar");
  assert.equal(await sp.locator("#mpick").inputValue(), "gpt-6-nova", "список показывает сохранённую модель");
  assert.match(await sp.locator("#mcpclients").innerText(), /Пока никто не подключался/);
  assert.equal(await sp.locator("#s-check").count(), 0, "на первом запуске карточки проверки нет");

  await sp.locator('[data-src="claude_code"] .d.found', { hasText: "1 разговор" }).waitFor();
  assert.equal(await sp.locator('[data-src="claude_code"] [role=switch]').getAttribute("aria-checked"), "true");
  await sp.locator('[data-src="telegram"] [role=switch]').click();
  await sp.locator("#f-telegram-channels").fill("@mychannel");
  await sp.locator('[data-src="telegram"] button', { hasText: "Проверить" }).click();
  await sp.locator('[data-src="telegram"] .su-res.ok', { hasText: "Мой канал" }).waitFor();
  assert.match(await sp.locator("#sbstep").innerText(), /всё готово/);
  assert.match(await sp.locator(".su-finish .sum").innerText(), /2 источника · модель готова/);
  const saved = await readFile(join(firstRun.dir, "config.json"), "utf8");
  assert.doesNotMatch(saved, /sk-test|sk-wrong/, "ключ не попал в config.json");

  await sp.setViewportSize({ width: 375, height: 812 });
  // Боковое меню прячется на следующем кадре после смены ширины: ждём его, а не меряем сразу.
  await sp.waitForFunction(() => document.documentElement.scrollWidth === 375, null, { timeout: 3000 });
  await sp.setViewportSize({ width: 1280, height: 900 });

  await sp.locator("#finish").click();
  await sp.waitForURL(/#base$/);
  await sp.locator(".toast", { hasText: "Синхронизация запущена" }).waitFor();
  const done = JSON.parse(await readFile(join(firstRun.dir, "config.json"), "utf8"));
  assert.deepEqual(done.setup, { done: true });
  assert.equal(done.sources.telegram.enabled, true);
  assert.equal(done.sources.codex.enabled, false);
  await sp.locator(".lg-sidebar-menu-button", { hasText: "Настройки" }).click();
  await sp.locator("h1", { hasText: /^Настройки$/ }).waitFor();
  assert.equal(await sp.locator('[data-src="telegram"] [role=switch]').getAttribute("aria-checked"), "true");
  assert.equal(await sp.locator(".su-finish").count(), 0, "в «Настройках» плашки «Готово» нет");

  // «Проверить всё»: пункты с состоянием; у неподключённой нейронки — «К шагу» и команда, у версии — brain update.
  await sp.locator("#checkall").click();
  await sp.locator("#checklist li").first().waitFor();
  const checks = await sp.locator("#checklist").innerText();
  for (const title of ["Настройка", "Модель для пересказов", "Claude Code", "Telegram", "Синхронизация", "Записи", "Версия"]) {
    assert.match(checks, new RegExp(title), `в проверке есть пункт «${title}»`);
  }
  assert.match(checks, /gpt-6-nova через SimpleClaw: ключ работает/);
  assert.match(await sp.locator('#checklist li[data-state="warn"]', { hasText: "Версия" }).innerText(), /brain update/);
  const mcpItem = sp.locator('#checklist li[data-state="warn"]', { hasText: "Подключение к нейронкам" });
  assert.match(await mcpItem.innerText(), /mcp add/);
  await mcpItem.locator("button", { hasText: "К шагу" }).click();

  // Нейронка подключилась (отметку ставит MCP-сервер): после перезагрузки шаг 3 показывает её и помечен «готово».
  const marked = spawnSync(process.env.PYTHON || "/usr/bin/python3", ["-c",
    "import sys; from brain import clients; clients.connected(sys.argv[1], 'claude-code', '2.1.0')",
    join(firstRun.dir, "brain.db")], { cwd: root });
  assert.equal(marked.status, 0, String(marked.stderr));
  await sp.reload();
  await sp.locator("#mcpclients li", { hasText: "Claude Code подключён" }).waitFor();
  await sp.locator("#s-mcp .pill.ok", { hasText: "готово" }).waitFor();

  // «Есть обновление» в сайдбаре: окно с командой.
  await sp.locator("#sbupdate").click();
  await sp.locator(".dialog code", { hasText: "brain update" }).waitFor();
  await sp.locator(".dialog button", { hasText: "Понятно" }).click();
  assert.equal(await sp.locator(".dialog").count(), 0);

  // Ключ вставлен, «Проверить» не нажато: «Готово» само сохраняет ключ и заканчивает настройку.
  const hp = await setupCtx.newPage();
  hp.on("pageerror", (error) => failures.push(error.stack));
  await hp.goto(hasty.url);
  await hp.locator("#mkey").fill("sk-test");
  await hp.locator("#finish").click();
  await hp.waitForURL(/#base$/);
  const quick = JSON.parse(await readFile(join(hasty.dir, "config.json"), "utf8"));
  assert.deepEqual(quick.setup, { done: true });
  assert.equal(quick.llm.model, "gpt-6-luna", "модель сохранена вместе с ключом");

  assert.deepEqual(failures, []);
  console.log("ok");
} finally {
  await browser.close();
  for (const run of [main, firstRun, hasty]) {
    run.proc.kill();
    await rm(run.dir, { recursive: true, force: true });
  }
}
