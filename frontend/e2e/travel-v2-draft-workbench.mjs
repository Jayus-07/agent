import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

const fixtureUrl = new URL('./travel-v2-draft-workbench.fixture.json', import.meta.url);
const fixture = JSON.parse(await readFile(fixtureUrl, 'utf8'));
const env = process.env;

function required(name) {
  const value = env[name]?.trim();
  if (!value) throw new Error('缺少运行参数 ' + name + '；不启动服务、不猜默认值。');
  return value;
}

function assertLoopbackBase(value) {
  const url = new URL(value);
  const host = url.hostname.toLowerCase().replace(/^\[|\]$/g, '');
  const loopback = host === 'localhost' || host === '::1' || /^127(?:\.\d{1,3}){3}$/.test(host);
  assert.equal(url.protocol, 'http:', 'QA 前端必须是 HTTP loopback 地址。');
  assert.ok(loopback, '只允许 127/8、::1 或 localhost；禁止连接外部站点。');
  assert.ok(!url.username && !url.password, 'URL 中不允许携带凭据。');
  assert.equal(url.pathname, '/', 'Base URL 只写 origin，不附带业务路径。');
  return url;
}

const baseUrl = assertLoopbackBase(required('TRAVEL_QA_BASE_URL'));
const qaSession = required('TRAVEL_QA_SESSION');
assert.match(qaSession, /^tv2qa-[0-9]{8}-[A-Za-z0-9-]{6,36}$/, 'QA 会话标签格式不正确。');
const tripId = required('TRAVEL_QA_TRIP_ID');
assert.match(tripId, /^[A-Za-z0-9_-]{1,128}$/, 'Trip ID 只允许合成标识字符。');
const webBuildId = required('TRAVEL_QA_WEB_BUILD_ID');
assert.match(webBuildId, /^[A-Za-z0-9_-]{1,128}$/, 'Next BUILD_ID 格式不正确。');
const apiImageDigest = required('TRAVEL_QA_API_IMAGE_DIGEST');
assert.match(apiImageDigest, /^sha256:[a-f0-9]{64}$/, '必须提供外部核实的 API 镜像 sha256 digest。');
const username = required('TRAVEL_QA_OWNER_USERNAME');
const password = required('TRAVEL_QA_OWNER_PASSWORD');
assert.equal(required('TRAVEL_QA_SYNTHETIC_DATA_ACK'), 'YES', '必须确认 Trip 与 owner 都是隔离合成 QA 数据。');
assert.equal(required('TRAVEL_QA_NO_BILLING_MODEL_ACK'), 'YES', '必须确认候选 API 使用无账单模型配置。');
assert.equal(fixture.trip_id_env, 'TRAVEL_QA_TRIP_ID');
assert.equal(fixture.synthetic_profile.days, 2);

const outputDir = path.resolve(required('TRAVEL_QA_OUTPUT_DIR'));
const tempRoot = path.resolve('D:/tmp');
const outputRelative = path.relative(tempRoot, outputDir);
assert.ok(
  outputRelative === '' || (!outputRelative.startsWith('..') && !path.isAbsolute(outputRelative)),
  '证据目录必须放在 D:/tmp 下。',
);

const evidence = {
  run_started_at: new Date().toISOString(),
  qa_session: qaSession,
  route: '/travel/itineraries/' + tripId,
  role: 'normal owner login through /login form; successful same-Trip access is recorded',
  frontend_build_id: webBuildId,
  api_image_digest_operator_attested: apiImageDigest,
  browser: 'Chromium via existing local Playwright package; headless',
  external_browser_requests: 'blocked; only same-origin loopback/data/blob requests are allowed',
  overall_acceptance: 'UNVERIFIED until read-only DB and applicable business Trace evidence is attached',
  browser_assertions: 'NOT_STARTED',
  fixture_contract: fixture.fixture_id,
  database_evidence: {
    status: 'UNVERIFIED',
    instructions: fixture.evidence_policy.database,
  },
  fixture_document_restored: false,
  fixture_record_retention: fixture.evidence_policy.cleanup,
  business_trace_evidence: {
    status: 'UNVERIFIED',
    instructions: fixture.evidence_policy.trace,
  },
  screenshots: [],
  network: [],
  cases: [],
  limitations: [
    '同源 window.open opener 继承 sessionStorage 不等于浏览器菜单原生“复制标签”。',
    '本脚本不连接 PostgreSQL、不验证 Trace、不启动服务、不证明 API 容器 digest。',
    '三次 AI 草案生成必须由外部确认的无账单确定性 QA 模型处理。',
  ],
};

let chromium;
try {
  ({ chromium } = await import('playwright'));
} catch {
  throw new Error('当前候选 frontend 未解析到本地 playwright 包；按限制不安装依赖，真实浏览器批次未启动。');
}

await mkdir(outputDir, { recursive: true });
const evidencePath = path.join(outputDir, 'travel-v2-draft-workbench-evidence.json');
const screenshotsDir = path.join(outputDir, 'screenshots');
await mkdir(screenshotsDir, { recursive: true });

const tripPath = '/travel/itineraries/' + encodeURIComponent(tripId);
const tripUrl = new URL(tripPath, baseUrl).href;
const apiTripPath = '/api/travel/v2/trips/' + encodeURIComponent(tripId);
const target = fixture.synthetic_profile;
const collector = { requests: [], responses: [], pending: [] };
const pageLabels = new WeakMap();
const requestLabels = new WeakMap();

function isRelevantApi(url) {
  try {
    return new URL(url).pathname.startsWith(apiTripPath);
  } catch {
    return false;
  }
}

function summarizeBody(body) {
  if (!body || typeof body !== 'object') return {};
  const pending = body.pending_confirmation || {};
  return {
    operation_key: body.operation_key || undefined,
    pending_id: body.pending_id || pending.pending_id || undefined,
    status: body.status || undefined,
    saved: typeof body.saved === 'boolean' ? body.saved : undefined,
    replayed: typeof body.replayed === 'boolean' ? body.replayed : undefined,
    code: body.code || undefined,
    base_revision: body.base_revision ?? pending.base_revision ?? undefined,
    revision: body.revision ?? body.new_revision ?? undefined,
    trace_id: body.trace_id || body.metadata?.trace_id || undefined,
  };
}

function attachNetwork(page, pageName) {
  pageLabels.set(page, pageName);
  page.on('request', (request) => {
    if (!isRelevantApi(request.url())) return;
    const url = new URL(request.url());
    const pageName = pageLabels.get(page);
    requestLabels.set(request, pageName);
    collector.requests.push({
      page: pageName,
      method: request.method(),
      path: url.pathname,
    });
  });
  page.on('response', (response) => {
    if (!isRelevantApi(response.url())) return;
    const request = response.request();
    const url = new URL(response.url());
    const pending = response.json().then(summarizeBody).catch(() => ({})).then((body) => {
      collector.responses.push({
        page: requestLabels.get(request) || pageLabels.get(page),
        method: request.method(),
        path: url.pathname,
        http_status: response.status(),
        ...body,
      });
    });
    collector.pending.push(pending);
  });
}

function renamePage(page, pageName) {
  pageLabels.set(page, pageName);
}

async function applyLocalOnlyBrowserPolicy(context) {
  await context.route('**/*', async (route) => {
    const raw = route.request().url();
    if (raw.startsWith('data:') || raw.startsWith('blob:')) {
      await route.continue();
      return;
    }
    let url;
    try {
      url = new URL(raw);
    } catch {
      await route.abort();
      return;
    }
    if (url.origin === baseUrl.origin) await route.continue();
    else await route.abort();
  });
}

function storageKeyValues(values) {
  return Object.fromEntries(Object.entries(values).sort(([left], [right]) => left.localeCompare(right)));
}

async function getTravelStorage(page) {
  return page.evaluate(() => {
    const prefix = 'travel:conversation:v1';
    const values = {};
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index);
      if (key && key.startsWith(prefix)) values[key] = sessionStorage.getItem(key);
    }
    return values;
  });
}

function digestStorage(storage) {
  return createHash('sha256').update(JSON.stringify(storageKeyValues(storage))).digest('hex');
}

async function recordScreenshot(page, caseId, label) {
  const filename = caseId + '-' + label + '.png';
  const fullPath = path.join(screenshotsDir, filename);
  const chatMessages = page.locator(
    'section[aria-label="旅行对话"] [aria-live="polite"] > div.flex.items-start.gap-2',
  );
  await page.screenshot({
    path: fullPath,
    fullPage: true,
    animations: 'disabled',
    mask: [chatMessages],
    maskColor: '#ffffff',
  });
  evidence.screenshots.push({
    case_id: caseId,
    file: path.relative(outputDir, fullPath).replaceAll('\\', '/'),
    viewport: await page.evaluate(() => ({
      width: window.innerWidth,
      height: window.innerHeight,
    })),
  });
  await writeEvidence();
}

async function writeEvidence() {
  await Promise.allSettled(collector.pending);
  evidence.network = [...collector.responses];
  await writeFile(evidencePath, JSON.stringify(evidence, null, 2) + '\n', 'utf8');
}

function createCase(caseId, details = {}) {
  const expectations = fixture.cases[caseId];
  assert.ok(expectations, 'fixture 缺少用例 ' + caseId);
  const entry = {
    id: caseId,
    status: 'IN_PROGRESS',
    should_appear: expectations.should_appear,
    should_not_appear: expectations.should_not_appear,
    business_trace: expectations.business_trace,
    database_evidence_status: 'UNVERIFIED_READ_ONLY_SQL_REQUIRED',
    trace_evidence_status: 'UNVERIFIED_DRAFT_GENERATION_TRACE_REQUIRED',
    actions: [],
    ...details,
  };
  evidence.cases.push(entry);
  return entry;
}

function eventCount(predicate) {
  return collector.requests.filter(predicate).length;
}

function aiDraftPosts(pageName) {
  return eventCount((event) => event.page === pageName
    && event.method === 'POST'
    && /\/ai-edits$/.test(event.path));
}

function confirmPosts(pageName, pendingId) {
  const marker = '/ai-edits/drafts/' + encodeURIComponent(pendingId) + '/confirm';
  return eventCount((event) => event.page === pageName
    && event.method === 'POST'
    && event.path.endsWith(marker));
}

function waitFor(predicate, message, timeoutMs = 20000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const poll = async () => {
      try {
        if (await predicate()) {
          resolve();
          return;
        }
      } catch (error) {
        reject(error);
        return;
      }
      if (Date.now() - started >= timeoutMs) {
        reject(new Error('等待超时：' + message));
        return;
      }
      setTimeout(poll, 100);
    };
    poll();
  });
}

async function openTripWorkspace(page, pageName) {
  await page.goto(tripUrl, { waitUntil: 'domcontentloaded' });
  await page.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  await waitFor(async () => (await visibleRevision(page).catch(() => null)) !== null, pageName + ' Trip 版本号');
}

async function normalOwnerLogin(page, pageName, openTrip = true) {
  attachNetwork(page, pageName);
  const loginUrl = new URL(
    '/login?redirect=' + encodeURIComponent(tripPath),
    baseUrl,
  ).href;
  await page.goto(loginUrl, { waitUntil: 'domcontentloaded' });
  const remember = page.locator('input[type="checkbox"]').first();
  if (await remember.count()) {
    if (await remember.isChecked().catch(() => false)) await remember.uncheck();
  }
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('form button[type="submit"]').click();
  await page.waitForFunction(() => !window.location.pathname.startsWith('/login'), null, { timeout: 30000 });
  if (openTrip) await openTripWorkspace(page, pageName);
}

async function visibleRevision(page) {
  const text = await page.locator('#travel-trip-conversation').innerText();
  const matches = [...text.matchAll(/Trip v(\d+)/g)];
  return matches.length ? Number(matches[matches.length - 1][1]) : null;
}

async function readTrip(page) {
  const result = await page.evaluate(async (trip) => {
    const response = await fetch('/api/travel/v2/trips/' + encodeURIComponent(trip), {
      cache: 'no-store',
      credentials: 'same-origin',
    });
    if (!response.ok) return { __http_status: response.status };
    return response.json();
  }, tripId);
  assert.ok(result && !result.__http_status,
    'owner 读取同 Trip 失败；HTTP=' + (result?.__http_status || 'unknown'));
  assert.equal(result.trip_id, tripId, '服务端返回了不同 Trip。');
  return result;
}

function findTargetItem(trip) {
  const day = trip.document?.days?.[target.target_day_index_zero_based];
  assert.ok(day, '目标行程缺少第二天。');
  const matches = day.items.filter((item) => item.title === target.target_item_title);
  assert.equal(matches.length, 1, '第二天必须恰有一个目标地点。');
  return matches[0];
}

function assertFixtureTrip(trip) {
  assert.equal(trip.status, target.status, '合成 Trip 必须为 active。');
  assert.equal(trip.document.days.length, target.days, '合成 Trip 必须恰有两天。');
  const item = findTargetItem(trip);
  assert.equal(item.start_time, target.initial_start_time, '初始目标时间不符；停止，避免误改数据。');
  assert.ok(!item.locked && !item.fixed_start, '目标行程项必须未锁定。');
  return item;
}

function expectedDocumentWithTime(document, startTime) {
  const next = structuredClone(document);
  const item = next.days[target.target_day_index_zero_based].items.find(
    (entry) => entry.title === target.target_item_title,
  );
  assert.ok(item, '预期文档缺少目标地点。');
  item.start_time = startTime;
  return next;
}

function shortOperation(responseBody) {
  assert.equal(responseBody?.status, 'pending_confirmation', '候选没有返回普通待确认草案。');
  assert.equal(responseBody.saved, false, '草案响应不得报告正式行程已保存。');
  assert.equal(responseBody.trip_id, tripId, '草案必须属于当前 Trip。');
  const pending = responseBody.pending_confirmation;
  assert.ok(pending?.pending_id, '草案响应缺少 pending_id。');
  assert.equal(responseBody.pending_id, pending.pending_id);
  assert.equal(pending.base_revision, responseBody.base_revision);
  const changes = pending.diff?.changes || [];
  assert.equal(changes.length, 1, 'QA 模型必须只建议一个字段变化。');
  const change = changes[0];
  assert.equal(change.item_title, target.target_item_title);
  assert.equal(change.field, 'start_time');
  assert.match(String(change.before), /^14:00(?::00)?$/);
  assert.match(String(change.after), /^18:00(?::00)?$/);
  assert.ok(responseBody.operation_key, '草案响应缺少 operation_key。');
  return {
    operationKey: responseBody.operation_key,
    pendingId: pending.pending_id,
    baseRevision: responseBody.base_revision,
  };
}

let baselineDocument;

async function createDraft(page, pageName, expectedRevision) {
  const input = page.getByLabel('与 AI 讨论或修改当前行程');
  await input.fill(fixture.prompts.single_field_change);
  const responsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return request.method() === 'POST'
      && new URL(response.url()).pathname === apiTripPath + '/ai-edits';
  }, { timeout: 120000 });
  await page.getByRole('button', { name: '发送消息' }).click();
  const response = await responsePromise;
  const body = await response.json().catch(() => null);
  assert.equal(response.status(), 200, pageName + ' 草案请求 HTTP 必须为 200。');
  const operation = shortOperation(body);
  assert.equal(operation.baseRevision, expectedRevision, '草案 base_revision 与当前 Trip 不一致。');
  await page.getByRole('button', { name: '应用这项修改' }).waitFor({ state: 'visible', timeout: 90000 });
  await page.getByText(/原内容：14:00/).waitFor({ state: 'visible', timeout: 10000 });
  await page.getByText(/建议改为：18:00/).waitFor({ state: 'visible', timeout: 10000 });
  const currentTrip = await readTrip(page);
  assert.equal(currentTrip.revision, expectedRevision, '草案生成不得写入正式 Revision。');
  assert.deepEqual(currentTrip.document, baselineDocument, '草案生成不得改动正式行程文档。');
  return operation;
}

async function selectTargetDay(page) {
  const tab = page.getByRole('button', { name: /^第 2 天(?:\s|·|$)/ }).first();
  await tab.waitFor({ state: 'visible', timeout: 10000 });
  await tab.click();
}

async function assertTargetTimeOnPage(page, expectedTime, expectedRevision) {
  await selectTargetDay(page);
  const row = page.locator('article').filter({
    has: page.getByText(target.target_item_title, { exact: true }),
  }).first();
  await row.waitFor({ state: 'visible', timeout: 15000 });
  await row.getByText(expectedTime, { exact: true }).waitFor({ state: 'visible', timeout: 10000 });
  const revision = await visibleRevision(page);
  assert.equal(revision, expectedRevision, '工作台显示的 Trip 版本号不一致。');
  return row;
}

async function createSameOriginOpenerPage(page, context) {
  const popupListener = (childPage) => {
    if (childPage !== page) attachNetwork(childPage, '09b-copy-390');
  };
  context.on('page', popupListener);
  const popupPromise = page.waitForEvent('popup', { timeout: 15000 });
  await page.evaluate(() => {
    const link = document.createElement('a');
    link.href = window.location.href;
    link.target = '_blank';
    link.rel = 'opener';
    link.textContent = 'QA opener clone';
    link.style.position = 'fixed';
    link.style.left = '-10000px';
    document.body.appendChild(link);
    link.click();
    link.remove();
  });
  const popup = await popupPromise;
  context.off('page', popupListener);
  await popup.setViewportSize({ width: 390, height: 844 });
  await popup.waitForLoadState('domcontentloaded');
  await popup.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  return popup;
}

async function getTargetActionDialog(page) {
  await selectTargetDay(page);
  const edit = page.getByRole('button', {
    name: '打开「' + target.target_item_title + '」的编辑与候选',
  });
  await edit.scrollIntoViewIfNeeded();
  await edit.click();
  await page.getByRole('button', { name: '修改时间', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '调整时间与停留' });
  await dialog.waitFor({ state: 'visible', timeout: 10000 });
  return dialog;
}

async function manualSaveTime(page, pageName, newTime, expectedRevision) {
  const dialog = await getTargetActionDialog(page);
  await dialog.getByLabel('开始时间').fill(newTime);
  const responsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return request.method() === 'POST'
      && new URL(response.url()).pathname === apiTripPath + '/edits';
  }, { timeout: 30000 });
  await dialog.getByRole('button', { name: '应用并保存' }).click();
  const response = await responsePromise;
  const body = await response.json().catch(() => null);
  assert.equal(response.status(), 200, pageName + ' 正式手工 edits 必须返回 200。');
  assert.equal(body?.saved, true, pageName + ' 正式 edits 回执必须明确 saved=true。');
  assert.equal(body?.revision, expectedRevision + 1, pageName + ' 手工编辑必须只增加一个 Revision。');
  const updatedTrip = await readTrip(page);
  assert.equal(updatedTrip.revision, expectedRevision + 1);
  assert.deepEqual(
    updatedTrip.document,
    expectedDocumentWithTime(baselineDocument, newTime),
    '正式手工写入必须只改目标时间。',
  );
  await assertTargetTimeOnPage(page, newTime, expectedRevision + 1);
  return { trip: updatedTrip, response: body };
}

async function clickUndo(page, pageName, expectedRevision, expectedTime) {
  const undoButton = page.getByRole('button', { name: '撤销', exact: true }).or(
    page.getByRole('button', { name: '撤销最近一次正式变更', exact: true }),
  ).first();
  await undoButton.waitFor({ state: 'visible', timeout: 15000 });
  const responsePromise = page.waitForResponse((response) => {
    const request = response.request();
    return request.method() === 'POST'
      && new URL(response.url()).pathname === apiTripPath + '/restore';
  }, { timeout: 30000 });
  await undoButton.click();
  const response = await responsePromise;
  const body = await response.json().catch(() => null);
  assert.equal(response.status(), 200, pageName + ' 撤销必须返回 HTTP 200。');
  assert.equal(body?.saved, true, pageName + ' 撤销回执必须明确 saved=true。');
  assert.equal(body?.revision, expectedRevision + 1, pageName + ' 撤销必须只增加一个 Revision。');
  const restored = await readTrip(page);
  assert.equal(restored.revision, expectedRevision + 1);
  assert.deepEqual(
    restored.document,
    expectedDocumentWithTime(baselineDocument, expectedTime),
    '撤销结果必须恢复预期行程内容。',
  );
  await assertTargetTimeOnPage(page, expectedTime, expectedRevision + 1);
  return restored;
}

async function pendingStatusReadCount(pageName, operationKey) {
  const marker = '/ai-edits/' + encodeURIComponent(operationKey);
  return eventCount((event) => event.page === pageName
    && event.method === 'GET'
    && event.path.endsWith(marker));
}

let browser;
let ownerContext;
let ownerPage;
let copiedPage;
let independentContext;
let independentPage;

try {
  const playwrightModule = await import('playwright');
  const chromium = playwrightModule.chromium;
  browser = await chromium.launch({ headless: true });
  ownerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await applyLocalOnlyBrowserPolicy(ownerContext);
  ownerPage = await ownerContext.newPage();
  await normalOwnerLogin(ownerPage, '09b-owner-1280');
  const initialTrip = await readTrip(ownerPage);
  assertFixtureTrip(initialTrip);
  baselineDocument = structuredClone(initialTrip.document);
  const baselineRevision = initialTrip.revision;
  evidence.initial_revision = baselineRevision;
  evidence.initial_document_sha256 = createHash('sha256').update(JSON.stringify(baselineDocument)).digest('hex');

  const manifestUrl = new URL('/_next/static/' + webBuildId + '/_buildManifest.js', baseUrl);
  const manifestResponse = await ownerContext.request.get(manifestUrl.href);
  assert.equal(manifestResponse.status(), 200, '指定 Next BUILD_ID 的静态 manifest 不可访问。');
  evidence.next_build_manifest = { path: manifestUrl.pathname, http_status: manifestResponse.status() };
  await assertTargetTimeOnPage(ownerPage, target.initial_start_time, baselineRevision);

  const case09b = createCase('TRV-09b', {
    base_revision: baselineRevision,
    storage_copy_method: 'Chromium 同源 window.open + opener；不是浏览器菜单 Duplicate Tab。',
  });
  const operation09b = await createDraft(ownerPage, '09b-owner-1280', baselineRevision);
  case09b.actions.push({
    action: 'owner 登录后生成 AI 草案',
    operation_key: operation09b.operationKey,
    pending_id: operation09b.pendingId,
    base_revision: operation09b.baseRevision,
    formal_revision_after_draft: (await readTrip(ownerPage)).revision,
    formal_time_after_draft: findTargetItem(await readTrip(ownerPage)).start_time,
  });
  await recordScreenshot(ownerPage, 'TRV-09b', 'desktop-pending');

  await waitFor(async () => Object.keys(await getTravelStorage(ownerPage)).length > 0,
    '原标签保存 conversation sessionStorage 快照');
  const beforeCopyStorage = storageKeyValues(await getTravelStorage(ownerPage));
  copiedPage = await createSameOriginOpenerPage(ownerPage, ownerContext);
  const copiedStorage = storageKeyValues(await getTravelStorage(copiedPage));
  const storageInherited = JSON.stringify(copiedStorage) === JSON.stringify(beforeCopyStorage);
  case09b.storage_copy = {
    method: 'same-origin opener window.open',
    inherited: storageInherited,
    source_key_count: Object.keys(beforeCopyStorage).length,
    child_key_count: Object.keys(copiedStorage).length,
    source_digest: digestStorage(beforeCopyStorage),
    child_digest: digestStorage(copiedStorage),
    interpretation: '实际浏览器 opener sessionStorage 克隆语义；不是浏览器 chrome 原生复制标签操作。',
  };
  assert.ok(storageInherited, '同源 opener 页面未继承原标签 sessionStorage 快照。');
  await copiedPage.getByRole('button', { name: '应用这项修改' }).waitFor({ state: 'visible', timeout: 30000 });
  await waitFor(
    async () => (await pendingStatusReadCount('09b-copy-390', operation09b.operationKey)) > 0,
    '复制页面只读查询同一 operation_key 状态',
  );
  assert.equal(await pendingStatusReadCount('09b-copy-390', operation09b.operationKey) > 0, true);
  await assertTargetTimeOnPage(copiedPage, target.initial_start_time, baselineRevision);
  await recordScreenshot(copiedPage, 'TRV-09b', '390-copy-pending');
  assert.equal(aiDraftPosts('09b-copy-390'), 0, '复制页面不得重新提交 AI 草案。');

  independentContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await applyLocalOnlyBrowserPolicy(independentContext);
  independentPage = await independentContext.newPage();
  await normalOwnerLogin(independentPage, '09c-independent-390', false);
  assert.equal(Object.keys(await getTravelStorage(independentPage)).length, 0,
    '新 BrowserContext 登录后不应继承原标签 travel sessionStorage。');
  await openTripWorkspace(independentPage, '09c-independent-390');
  await waitFor(
    async () => (await pendingStatusReadCount('09c-independent-390', operation09b.operationKey)) > 0,
    '独立上下文从服务端会话历史读回同一 operation_key',
  );
  const restoredInIndependentContext = await readTrip(independentPage);
  assert.equal(restoredInIndependentContext.revision, baselineRevision);
  assert.equal(findTargetItem(restoredInIndependentContext).start_time, target.initial_start_time);
  await independentPage.getByRole('button', { name: '应用这项修改' }).waitFor({ state: 'visible', timeout: 30000 });
  assert.equal(aiDraftPosts('09c-independent-390'), 0, '09c 恢复不得重新生成草案。');
  const case09c = createCase('TRV-09c', {
    operation_key: operation09b.operationKey,
    pending_id: operation09b.pendingId,
    base_revision: baselineRevision,
    context_type: '独立 Playwright BrowserContext；无共享 sessionStorage；正常 owner UI 登录。',
    operation_status_gets: await pendingStatusReadCount('09c-independent-390', operation09b.operationKey),
    ai_edit_post_count_after_login: aiDraftPosts('09c-independent-390'),
    formal_revision_before_confirm: restoredInIndependentContext.revision,
    formal_time_before_confirm: findTargetItem(restoredInIndependentContext).start_time,
  });
  case09c.actions.push('服务端会话历史恢复同一 operation_key；只读 GET，不重新 POST /ai-edits。');
  case09c.status = 'BROWSER_UI_API_ASSERTIONS_PASSED_DB_TRACE_PENDING';
  await assertTargetTimeOnPage(independentPage, target.initial_start_time, baselineRevision);
  await recordScreenshot(independentPage, 'TRV-09c', '390-independent-restored');

  const confirmationUrl = apiTripPath + '/ai-edits/drafts/' + encodeURIComponent(operation09b.pendingId) + '/confirm';
  const confirmResponseA = ownerPage.waitForResponse((response) =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === confirmationUrl,
  { timeout: 30000 });
  const confirmResponseCopy = copiedPage.waitForResponse((response) =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === confirmationUrl,
  { timeout: 30000 });
  await Promise.all([
    ownerPage.getByRole('button', { name: '应用这项修改' }).click(),
    copiedPage.getByRole('button', { name: '应用这项修改' }).click(),
  ]);
  const confirmResponses = await Promise.all([confirmResponseA, confirmResponseCopy]);
  const confirmBodies = await Promise.all(confirmResponses.map((response) => response.json().catch(() => null)));
  for (const response of confirmResponses) assert.equal(response.status(), 200, '重复确认应收敛到成功账本响应。');
  for (const body of confirmBodies) {
    assert.ok(['saved', 'succeeded'].includes(body?.status), '重复确认必须返回成功终态。');
    assert.equal(body?.saved, true);
    assert.ok([baselineRevision + 1, undefined].includes(body?.revision ?? body?.new_revision));
  }
  assert.equal(confirmPosts('09b-owner-1280', operation09b.pendingId), 1);
  assert.equal(confirmPosts('09b-copy-390', operation09b.pendingId), 1);
  const afterConfirm = await readTrip(ownerPage);
  assert.equal(afterConfirm.revision, baselineRevision + 1, '两个确认最多只能产生一个正式 Revision。');
  assert.deepEqual(afterConfirm.document, expectedDocumentWithTime(baselineDocument, target.ai_proposed_start_time));
  assert.equal(aiDraftPosts('09b-owner-1280'), 1);
  assert.equal(aiDraftPosts('09b-copy-390'), 0);
  await ownerPage.reload({ waitUntil: 'domcontentloaded' });
  await ownerPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  await copiedPage.reload({ waitUntil: 'domcontentloaded' });
  await copiedPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  await assertTargetTimeOnPage(ownerPage, target.ai_proposed_start_time, baselineRevision + 1);
  await assertTargetTimeOnPage(copiedPage, target.ai_proposed_start_time, baselineRevision + 1);
  case09b.actions.push({
    action: '两个 opener 页面并发应用，然后原标签和复制页面刷新',
    operation_key: operation09b.operationKey,
    pending_id: operation09b.pendingId,
    confirm_http_statuses: confirmResponses.map((response) => response.status()),
    confirm_response_replayed: confirmBodies.map((body) => body?.replayed ?? null),
    final_revision: afterConfirm.revision,
    final_time: findTargetItem(afterConfirm).start_time,
    ai_edit_post_count: aiDraftPosts('09b-owner-1280') + aiDraftPosts('09b-copy-390'),
    hard_refresh_checked: true,
  });
  case09b.status = 'BROWSER_UI_API_ASSERTIONS_PASSED_DB_TRACE_PENDING';
  await recordScreenshot(ownerPage, 'TRV-09b', 'desktop-after-confirm-refresh');
  await recordScreenshot(copiedPage, 'TRV-09b', '390-after-confirm-refresh');

  await clickUndo(ownerPage, '09b-owner-1280', baselineRevision + 1, target.initial_start_time);
  await copiedPage.reload({ waitUntil: 'domcontentloaded' });
  await copiedPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  await assertTargetTimeOnPage(copiedPage, target.initial_start_time, baselineRevision + 2);

  await independentPage.reload({ waitUntil: 'domcontentloaded' });
  await independentPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  const freshBefore11a = await readTrip(independentPage);
  assert.equal(freshBefore11a.revision, baselineRevision + 2);
  assert.equal(findTargetItem(freshBefore11a).start_time, target.initial_start_time);
  const case11a = createCase('TRV-11a', {
    base_revision: freshBefore11a.revision,
    viewport: '390x844',
  });
  renamePage(independentPage, '11a-owner-390');
  const operation11a = await createDraft(independentPage, '11a-owner-390', freshBefore11a.revision);
  case11a.operation_key = operation11a.operationKey;
  case11a.pending_id = operation11a.pendingId;
  case11a.actions.push({
    action: '同一页面从 r 生成草案；正式行程仍未变化',
    operation_key: operation11a.operationKey,
    pending_id: operation11a.pendingId,
    base_revision: operation11a.baseRevision,
  });
  assert.equal(aiDraftPosts('11a-owner-390'), 1, '11a 只应提交一次 AI 草案生成。');
  await recordScreenshot(independentPage, 'TRV-11a', '390-before-manual-edit');
  const confirmsBeforeManual = confirmPosts('11a-owner-390', operation11a.pendingId);
  const manual11a = await manualSaveTime(
    independentPage,
    '11a-owner-390',
    target.manual_conflict_start_time,
    freshBefore11a.revision,
  );
  await waitFor(async () => {
    const apply = independentPage.getByRole('button', { name: '应用这项修改' });
    const count = await apply.count();
    return count === 0 || !(await apply.first().isEnabled());
  }, '11a 同页获知 r+1 后移除或禁用旧草案确认动作');
  assert.equal(confirmPosts('11a-owner-390', operation11a.pendingId), confirmsBeforeManual,
    '11a 前端收口旧草案不得提交确认请求。');
  const staleApply = independentPage.getByRole('button', { name: '应用这项修改' });
  const staleApplyCount = await staleApply.count();
  const staleApplyEnabled = staleApplyCount > 0 && await staleApply.first().isEnabled();
  assert.equal(staleApplyEnabled, false, '11a 旧草案确认按钮必须已移除或禁用。');
  const staleCancel = independentPage.getByRole('button', { name: '取消草案', exact: true });
  case11a.actions.push({
    action: '同页 V2 手工保存后检查旧草案收口',
    manual_edit_http_status: 200,
    formal_revision: manual11a.trip.revision,
    formal_time: findTargetItem(manual11a.trip).start_time,
    old_draft_apply_button_count: staleApplyCount,
    old_draft_apply_button_enabled: staleApplyEnabled,
    old_draft_cancel_button_count: await staleCancel.count(),
    old_draft_cancel_button_enabled: (await staleCancel.count()) > 0 && await staleCancel.first().isEnabled(),
    old_draft_confirm_post_count: confirmPosts('11a-owner-390', operation11a.pendingId) - confirmsBeforeManual,
  });
  case11a.status = 'BROWSER_UI_API_ASSERTIONS_PASSED_DB_TRACE_PENDING';
  await recordScreenshot(independentPage, 'TRV-11a', '390-after-manual-edit-stale-draft-closed');

  await clickUndo(
    independentPage,
    '11a-owner-390',
    freshBefore11a.revision + 1,
    target.initial_start_time,
  );
  const before11b = await readTrip(independentPage);
  assert.equal(before11b.revision, baselineRevision + 4);
  assert.equal(findTargetItem(before11b).start_time, target.initial_start_time);

  await ownerPage.reload({ waitUntil: 'domcontentloaded' });
  await ownerPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  const before11bA = await readTrip(ownerPage);
  assert.equal(before11bA.revision, before11b.revision);
  await copiedPage.reload({ waitUntil: 'domcontentloaded' });
  await copiedPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
  const before11bB = await readTrip(copiedPage);
  assert.equal(before11bB.revision, before11b.revision);
  renamePage(ownerPage, '11b-A-1280');
  renamePage(copiedPage, '11b-B-390');
  const case11b = createCase('TRV-11b', {
    base_revision: before11b.revision,
    A_viewport: '1280x900',
    B_viewport: '390x844',
    service_conflict: 'NOT_TRIGGERED',
  });
  const operation11b = await createDraft(ownerPage, '11b-A-1280', before11b.revision);
  case11b.operation_key = operation11b.operationKey;
  case11b.pending_id = operation11b.pendingId;
  case11b.actions.push({
    action: 'A 在 r 打开并保留一份待确认 AI 草案',
    operation_key: operation11b.operationKey,
    pending_id: operation11b.pendingId,
    base_revision: operation11b.baseRevision,
  });
  await recordScreenshot(ownerPage, 'TRV-11b', 'desktop-A-old-view-draft');
  const conflictManual = await manualSaveTime(
    copiedPage,
    '11b-B-390',
    target.manual_conflict_start_time,
    before11b.revision,
  );
  await assertTargetTimeOnPage(ownerPage, target.initial_start_time, before11b.revision);
  await recordScreenshot(copiedPage, 'TRV-11b', '390-B-saved-new-version');
  await recordScreenshot(ownerPage, 'TRV-11b', 'desktop-A-still-old-before-confirm');

  const applyA = ownerPage.getByRole('button', { name: '应用这项修改' });
  const applyAVisible = await applyA.isVisible().catch(() => false);
  const applyAEnabled = applyAVisible && await applyA.isEnabled().catch(() => false);
  case11b.actions.push({
    action: 'B 手工保存后判断 A 的旧草案按钮',
    B_revision: conflictManual.trip.revision,
    B_time: findTargetItem(conflictManual.trip).start_time,
    A_visible_revision_before_conflict: await visibleRevision(ownerPage),
    A_apply_button_visible: applyAVisible,
    A_apply_button_enabled: applyAEnabled,
  });

  if (!applyAVisible || !applyAEnabled) {
    assert.equal(confirmPosts('11b-A-1280', operation11b.pendingId), 0,
      '11b 前端阻断分支不得发送服务端 confirm。');
    case11b.service_conflict = 'NOT_TRIGGERED_FRONTEND_BLOCKED';
    case11b.status = 'FRONTEND_BLOCKED_SERVER_CONFLICT_UNVERIFIED';
    case11b.actions.push({
      action: 'A 前端已隐藏或禁用旧草案操作',
      server_confirm_http_status: null,
      interpretation: '记录前端保护；没有声称服务端 VERSION_CONFLICT 已验。',
    });
    await recordScreenshot(ownerPage, 'TRV-11b', 'desktop-A-frontend-blocked');
  } else {
    const conflictUrl = apiTripPath + '/ai-edits/drafts/' + encodeURIComponent(operation11b.pendingId) + '/confirm';
    const conflictResponsePromise = ownerPage.waitForResponse((response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === conflictUrl,
    { timeout: 30000 });
    await applyA.click();
    const conflictResponse = await conflictResponsePromise;
    const conflictBody = await conflictResponse.json().catch(() => null);
    assert.equal(conflictResponse.status(), 409, '旧版本草案确认必须由服务端返回真实 HTTP 409。');
    assert.equal(conflictBody?.code, 'VERSION_CONFLICT', '冲突回执必须明确 VERSION_CONFLICT。');
    assert.equal(confirmPosts('11b-A-1280', operation11b.pendingId), 1);
    await ownerPage.getByText(/行程版本已变化|版本冲突/).waitFor({ state: 'visible', timeout: 15000 });
    const beforeManualRefreshRevision = await visibleRevision(ownerPage);
    await ownerPage.reload({ waitUntil: 'domcontentloaded' });
    await ownerPage.locator('#travel-trip-conversation').waitFor({ state: 'visible', timeout: 30000 });
    const afterConflictRefresh = await readTrip(ownerPage);
    assert.equal(afterConflictRefresh.revision, before11b.revision + 1,
      '冲突后正式 Revision 应只包含 B 的手工写入。');
    assert.equal(findTargetItem(afterConflictRefresh).start_time, target.manual_conflict_start_time);
    case11b.service_conflict = 'HTTP_409_VERSION_CONFLICT';
    case11b.status = 'BROWSER_UI_API_ASSERTIONS_PASSED_DB_TRACE_PENDING';
    case11b.actions.push({
      action: 'A 旧按钮仍可用，触发真实服务端冲突后硬刷新',
      confirm_http_status: conflictResponse.status(),
      response_code: conflictBody?.code,
      operation_key: operation11b.operationKey,
      pending_id: operation11b.pendingId,
      A_revision_before_manual_refresh: beforeManualRefreshRevision,
      latest_revision_after_refresh: afterConflictRefresh.revision,
      latest_time_after_refresh: findTargetItem(afterConflictRefresh).start_time,
      no_success_claimed: true,
    });
    await recordScreenshot(ownerPage, 'TRV-11b', 'desktop-A-after-server-conflict-refresh');
  }

  await clickUndo(copiedPage, '11b-B-390', before11b.revision + 1, target.initial_start_time);
  const finalTrip = await readTrip(copiedPage);
  assert.equal(finalTrip.revision, baselineRevision + 6);
  assert.deepEqual(finalTrip.document, baselineDocument, '验收结束时合成 Trip 内容必须恢复到基线。');
  evidence.fixture_document_restored = true;
  evidence.fixture_cleanup = {
    formal_document_restored_to_baseline: true,
    revision_count_increment: finalTrip.revision - baselineRevision,
    database_history_and_ai_edit_rows_retained: true,
    disposable_database_or_trip_required: true,
  };
  assert.equal(
    eventCount((event) => event.method === 'POST' && event.path === apiTripPath + '/ai-edits'),
    3,
    '整批应恰有三次新草案生成；标签复制/独立恢复/冲突不得重放模型请求。',
  );
  assert.equal(aiDraftPosts('11b-A-1280'), 1, '11b 只应提交一次 AI 草案生成。');
  case11b.final_revision_after_fixture_restore = finalTrip.revision;
  case11b.final_time_after_fixture_restore = findTargetItem(finalTrip).start_time;
  await recordScreenshot(copiedPage, 'TRV-11b', '390-B-restored-fixture');
  evidence.browser_assertions = 'PASSED_WITH_CONDITIONAL_11B';
  evidence.finished_at = new Date().toISOString();
  evidence.final_fixture_revision = finalTrip.revision;
  evidence.final_fixture_document_sha256 = createHash('sha256').update(JSON.stringify(finalTrip.document)).digest('hex');
  await writeEvidence();
  console.log('浏览器断言已完成；数据库账行和适用业务 Trace 仍待只读对账，整体验收保持 UNVERIFIED。');
  console.log('证据：' + evidencePath);
} catch (error) {
  evidence.browser_assertions = 'FAILED_OR_BLOCKED';
  evidence.finished_at = new Date().toISOString();
  evidence.failure = String(error?.message || error).slice(0, 600);
  const postedTripOperations = collector.requests.filter((event) =>
    event.method === 'POST' && event.path.startsWith(apiTripPath),
  );
  evidence.fixture_cleanup = {
    formal_document_restored_to_baseline: evidence.fixture_document_restored,
    trip_scoped_post_count: postedTripOperations.length,
    operator_read_only_review_required: postedTripOperations.length > 0 && !evidence.fixture_document_restored,
    automatic_recovery_attempted: false,
    instruction: '若已发出 POST，先只读核对隔离数据库；不要在未确认当前版本前复跑。',
  };
  await writeEvidence().catch(() => {});
  console.error('[P6 browser batch] ' + evidence.failure);
  console.error('已保存（如目录已创建）证据：' + evidencePath);
  process.exitCode = 1;
} finally {
  await independentContext?.close().catch(() => {});
  await ownerContext?.close().catch(() => {});
  await browser?.close().catch(() => {});
}
