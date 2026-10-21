// Parcours navigateur (Playwright, Chromium systeme/ms-playwright) sur la pile de TEST. Usage : node e2e/ui.mjs
// *.jdr.test:443 est mappe vers 127.0.0.1:18443 par le navigateur : les origines restent sans port (SSO exact).
import { chromium } from 'playwright-core';
import fs from 'node:fs'; import path from 'node:path'; import os from 'node:os';
const root = process.env.RPG_E2E_ROOT || path.resolve(path.dirname(new URL(import.meta.url).pathname), '../../rpg-platform-test');
if(path.basename(root)!=='rpg-platform-test')throw new Error('E2E requires isolated test directory');
const users = JSON.parse(fs.readFileSync(root + '/.local/e2e-users.json'));
const world = JSON.parse(fs.readFileSync(root + '/.local/world.json'));
const out = root + '/e2e/results/ui-' + Date.now(); fs.mkdirSync(out, { recursive: true });
const exe = fs.readdirSync(os.homedir() + '/.cache/ms-playwright').filter(d => /^chromium-1217$/.test(d)).map(d => os.homedir() + '/.cache/ms-playwright/' + d + '/chrome-linux64/chrome')[0];
const res = []; const rec = (name, ok, detail = '') => { res.push({ name, ok, detail }); console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ' <- ' + detail)); };
const b = await chromium.launch({ executablePath: exe, headless: true, args: ['--host-resolver-rules=MAP *.jdr.test:443 127.0.0.1:18443', '--ignore-certificate-errors', '--no-sandbox'] });
const ctx = await b.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1280, height: 900 } });
const page = await ctx.newPage(); page.setDefaultTimeout(20000);
const shot = async n => page.screenshot({ path: `${out}/${n}.png`, fullPage: true });
try {
  await page.goto('https://hub.jdr.test/login');
  await page.locator('input:not([type=password])').first().fill('e2e-mj');
  await page.locator('input[type=password]').first().fill(users['e2e-mj']);
  const loginReply = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/auth/login' && r.request().method() === 'POST');
  await page.locator('button[type=submit], form button').first().click();
  const expectedSubject = (await (await loginReply).json()).user.id;
  if (!expectedSubject) throw new Error('Login did not establish a subject');
  await page.waitForURL(/dashboard/); await shot('01-dashboard');
  rec('hub UI: connexion du MJ, tableau de bord', /dashboard/.test(page.url()));
  const txt = await page.locator('main').innerText();
  rec('hub UI: la campagne e2e est listee', /E2E campaign|Campagne e2e/i.test(txt), txt.slice(0, 200));
  await page.goto('https://hub.jdr.test/campaigns/' + world.cuuid); await page.waitForLoadState('networkidle'); await shot('02-campagne');
  rec('hub UI: page campagne', (await page.locator('main').innerText()).length > 20);
  await page.goto('https://hub.jdr.test/sessions/' + world.session + '/journal'); await page.waitForLoadState('networkidle'); await page.waitForTimeout(1500); await shot('03-journal');
  const jt = await page.locator('main').innerText();
  rec('hub UI: journal de partie affiche des entrees', jt.length > 200, jt.slice(0, 200));
  for (const svc of ['characters', 'codex']) {
    await page.goto(`https://${svc}.jdr.test/`);
    const anonymous = await page.goto(`https://${svc}.jdr.test/auth/me`);
    if (anonymous.status() !== 401) throw new Error(`${svc}: fresh context should be anonymous, got ${anonymous.status()}`);
    await page.goto(`https://${svc}.jdr.test/`);
    await page.getByRole('button', {name: 'Se connecter avec RPG Hub', exact: true}).click();
    await page.waitForLoadState('networkidle');
    if (new URL(page.url()).hostname === 'hub.jdr.test') {
      await page.getByRole('button', {name: 'Continuer / Continue', exact: true}).click();
    }
    await page.waitForURL(u => u.hostname === `${svc}.jdr.test` && u.pathname === '/');
    await page.waitForLoadState('networkidle');
    // Navigate to the same-origin API: the server-rendered landing deliberately
    // has connect-src 'none', so evaluating fetch there is blocked by its CSP.
    const me = await page.goto(`https://${svc}.jdr.test/auth/me`);
    const principal = await me.json();
    const identity = {status: me.status(), subject: principal.subject};
    await page.goto(`https://${svc}.jdr.test/`);
    await shot('04-' + svc);
    const text = await page.locator('body').innerText();
    rec(`SSO ${svc}: callback et identité MJ authentifiée`,
      identity.status === 200 && identity.subject === expectedSubject && text.includes('Connexion active pour'),
      JSON.stringify({url: page.url(), status: identity.status, subject: identity.subject}));
  }
} catch (e) { rec('exception', false, String(e).slice(0, 300)); await shot('99-erreur').catch(() => {}); }
fs.writeFileSync(out + '/results.json', JSON.stringify(res, null, 1)); console.log('UI RESULTS', out);
await b.close();
if(res.some(item=>!item.ok))process.exitCode=1;
