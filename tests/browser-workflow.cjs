/* Run with NODE_PATH pointing to Playwright and MINIWORLDS_TEST_URL pointing to an isolated test server. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const base = process.env.MINIWORLDS_TEST_URL || 'http://127.0.0.1:8896';
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}), args:['--no-sandbox']});
  try {
    const context = await browser.newContext({ignoreHTTPSErrors:true});
    const page = await context.newPage(), errors=[];
    page.setDefaultTimeout(15000);
    page.on('pageerror', e=>errors.push(e.message));
    const post = async (path, data, csrf) => {
      const response = await context.request.post(base+path,{data,headers:csrf ? {'X-CSRF-Token':csrf} : {}});
      assert.equal(response.status(),200,await response.text()); return response.json();
    };
    const admin = await post('/api/auth/login',{email:process.env.MINIWORLDS_TEST_ADMIN || 'admin@example.test',password:process.env.MINIWORLDS_TEST_PASSWORD || 'local-test-password',role:'admin'});
    // Administrative quota fields display MB and persist bytes without changing the limits.
    await page.goto(base+'/admin');
    await page.evaluate(csrf=>sessionStorage.setItem('csrf',csrf),admin.csrf);
    const settings=await (await context.request.get(base+'/api/admin/settings')).json();
    await page.waitForFunction(()=>document.querySelector('[name=teacher_quota_cap]').value!=='');
    assert.equal(Number(await page.locator('[name=teacher_quota_cap]').inputValue()),settings.teacher_quota_cap/1048576);
    const saved=page.waitForResponse(r=>r.url().endsWith('/api/admin/settings') && r.request().method()==='PATCH');
    await page.locator('#settings-form button').click();assert.equal((await saved).status(),200);
    assert.deepEqual(await (await context.request.get(base+'/api/admin/settings')).json(),settings);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.setViewportSize({width:1280,height:900});
    const invite = await post('/api/admin/invites',{school:'Browser-Regressionsprüfung'},admin.csrf);
    const teacher = await post('/api/auth/claim',{invite_code:invite.code,email:`browser-${Date.now()}@example.test`,password:'browser-test-password'});
    await page.addInitScript(() => {
      sessionStorage.setItem('miniworlds-answers:legacy:1', JSON.stringify({'1':{text:'PRIVATE_LOCAL_ANSWER'},'2':{checked:true,text:'PRIVATE_LOCAL_ANSWER'}}));
    });
    await page.goto(base+'/teacher');
    assert.deepEqual(await page.evaluate(()=>JSON.parse(sessionStorage.getItem('miniworlds-answers:legacy:1'))),{'2':{checked:true}});
    await page.evaluate(()=>sessionStorage.removeItem('miniworlds-answers:legacy:1'));
    await page.locator('#course-create-form [name=title]').fill('Informatik Browserklasse');
    await page.locator('#course-create-form [name=school_year]').fill('2026/27');
    await page.locator('#course-create-form button').click();
    await page.locator('#courses-list').getByText(/Informatik Browserklasse/).waitFor();
    const courses = await (await context.request.get(base+'/api/teacher/courses')).json();
    const cid = courses.courses[0].id;
    await page.locator('#project-create-form [name=count]').fill('2');
    await page.locator('#project-create-form [name=course_id]').selectOption(String(cid));
    await page.locator('#project-create-form button').click();
    await page.locator('#projects-table tbody tr').nth(1).waitFor();
    const codes=(await page.locator('#new-codes').innerText()).trim().split('\n');assert.equal(codes.length,2);
    const [pseudonym, code] = codes[0].split(' · ');
    // Aktivitätsanzeige: ein Speichervorgang ist ein Commit und erscheint als Kästchen im Kalender.
    const student = await post('/api/claim', {code});
    const play = await (await context.request.get(base + '/api/play/project', {headers:{Authorization:`Bearer ${student.token}`}})).json();
    const saveResponse = await context.request.put(base + '/api/play/save',
      {data:{source:"print('hallo')", db:null, base_revision:play.revision}, headers:{Authorization:`Bearer ${student.token}`}});
    assert.equal(saveResponse.status(), 200, await saveResponse.text());
    const withCodes = await (await context.request.get(base + '/api/teacher/projects?with_code=true')).json();
    const owner = withCodes.projects.find(project => project.code === code);
    assert.ok(owner, 'Projekt zum Code nicht gefunden');
    const rows = page.locator('#projects-table tbody tr');
    let ownerRow = null;
    for (let index = 0; index < await rows.count(); index++) {
      if ((await rows.nth(index).locator('.project-id').innerText()).trim() === '#' + owner.id) ownerRow = rows.nth(index);
    }
    assert.ok(ownerRow, 'Projektzeile für die Aktivitätsanzeige nicht gefunden');
    await ownerRow.locator('.row-menu').click();
    await page.locator('dialog.action-dialog[open] button:has-text("Aktivität")').click();
    await page.locator('.activity-grid').waitFor();
    assert.equal(await page.locator('.activity-grid .activity-cell').count(), 371);
    assert.match(await page.locator('.activity-summary').innerText(), /^1 Tag mit Arbeit · 1 Speicherung/);
    assert.ok(await page.locator('.activity-cell[aria-label]').count() > 0);
    await page.locator('dialog.activity-dialog').getByRole('button', {name:'Schließen', exact:true}).click();
    await page.locator('dialog.activity-dialog').waitFor({state:'detached'});
    assert.match(pseudonym, /\d{3}$/);
    const xlsx = await context.request.get(new URL(await page.locator('#download-name-mapping').getAttribute('href'), base).href);
    assert.equal(xlsx.status(), 200);
    const cards = await context.request.get(new URL(await page.locator('#download-code-cards').getAttribute('href'), base).href);
    assert.equal(cards.status(), 200);
    const updatedMapping = await page.evaluate(bytes => {
      const workbook = XLSX.read(new Uint8Array(bytes), {type:'array'});
      const sheet = workbook.Sheets[workbook.SheetNames[0]];
      XLSX.utils.sheet_add_aoa(sheet, [['Lokaler Testname']], {origin:'C2'});
      return [...new Uint8Array(XLSX.write(workbook, {type:'array', bookType:'xlsx'}))];
    }, [...await xlsx.body()]);
    await page.locator('summary').getByText('Export und Namenszuordnung', {exact:true}).click();
    await page.locator('#namejoin-file').setInputFiles({
      name:'namenszuordnung.xlsx', mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      buffer:Buffer.from(updatedMapping),
    });
    await page.getByRole('cell', {name:'Lokaler Testname', exact:true}).waitFor();
    await page.locator('#project-filter-type').selectOption('teacher');
    await page.getByText('Keine passenden Projekte.').waitFor();
    await page.locator('#project-filter-type').selectOption('student');
    assert.equal(await page.locator('#bulk-lock').isDisabled(),true);
    await page.locator('.project-select').first().check();assert.equal(await page.locator('#bulk-lock').isEnabled(),true);
    await page.locator('.project-select').first().uncheck();
    await page.locator('.row-menu').first().click();
    await page.getByRole('button',{name:'Zugang einstellen'}).first().click();
    await page.locator('dialog [name=days]').fill('180');
    await page.locator('dialog.access-dialog button').getByText('Speichern',{exact:true}).click();
    await page.locator('dialog.access-dialog').waitFor({state:'detached'});
    assert.equal((await (await context.request.get(base+'/api/teacher/projects')).json()).projects.find(p=>p.code_readonly_days===180)?.code_readonly_days,180);
    // Ein-Klick-Freigabe: nach dem Zugangs-Dialog wurde die Tabelle neu gerendert — Verwalten-Menü erst öffnen
    await page.locator('.row-menu').first().click();
    await page.getByRole('button',{name:'Als Beispiel öffentlich teilen'}).first().click();
    const pub=page.locator('dialog.access-dialog');
    await pub.locator('[name=slug]').fill('browser-beispiel');
    await pub.locator('[name=declaration]').check();
    await pub.getByRole('button',{name:'Teilen',exact:true}).click();
    await pub.locator('.publish-result a').first().waitFor();
    assert.ok((await pub.locator('.publish-result a').first().getAttribute('href')).includes('/p/browser-beispiel'));
    await pub.locator('[data-cancel]').click();
    await page.locator('.project-actions a',{hasText:'Öffentlich'}).first().waitFor();
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.setViewportSize({width:1280,height:900});
    await page.locator('[data-tab=tasks]').click();
    await page.locator('#task-create-form [name=title]').fill('Bau ein Spiel');
    await page.locator('#task-create-form [name=course_id]').selectOption(String(cid));
    await page.locator('#task-create-form [name=description]').fill('Entwickle eine Bewegung.');
    await page.locator('#task-create-submit').click();
    const card=page.locator('#tasks-list article').first();await card.getByRole('heading',{name:'Bau ein Spiel',exact:true}).waitFor();
    assert.equal(await card.locator('select[name=kind] option[value=textarea]').count(),0);
    await card.locator('select[name=kind]').selectOption('checkbox');
    await card.locator('input[name=prompt]').fill('Programm getestet');
    await card.getByRole('button',{name:'Aufgabenteil hinzufügen'}).click();
    await page.locator('#tasks-list').getByText('Programm getestet',{exact:false}).waitFor();
    await card.getByRole('button',{name:'Klasse und neuen Projekten zuweisen'}).click();
    await page.waitForFunction(()=>document.getElementById('tasks-list').textContent.includes('2 Zuweisungen'));
    assert.ok(await page.locator('#tasks-list').getByText('Programm getestet', {exact:false}).count());
    const outside = await post('/api/teacher/projects', {count:1}, teacher.csrf);
    const classLink = (await post('/api/teacher/projects', {access_mode:'moodle_link', course_id:cid}, teacher.csrf)).projects[0];
    const outsideLink = (await post('/api/teacher/projects', {access_mode:'moodle_link'}, teacher.csrf)).projects[0];
    await page.goto(base + '/teacher');
    await page.getByRole('button', {name:'Schülercodes für Informatik Browserklasse · 2026/27'}).click();
    await page.getByRole('cell', {name:code, exact:true}).waitFor();
    assert.equal(await page.locator('.project-select').count(), 2);
    await page.locator('#select-all-projects').check();
    page.once('dialog', dialog => dialog.accept());
    await page.locator('#bulk-revoke-codes').click();
    await page.getByRole('cell', {name:'Gelöscht', exact:true}).last().waitFor();
    assert.equal(await page.getByRole('cell', {name:'Gelöscht', exact:true}).count(), 2);
    await post('/api/claim', {code:outside.projects[0].code});
    const templateCodes = page.locator('#template-codes');
    assert.ok((await templateCodes.innerText()).includes(classLink.code));
    assert.ok(!(await templateCodes.innerText()).includes(outsideLink.code));
    page.once('dialog', dialog => dialog.accept());
    await templateCodes.getByRole('button', {name:'Kopiercodes und Moodle-Links löschen'}).click();
    await templateCodes.getByText('Keine Kopiercodes oder Moodle-Links.').waitFor();
    await page.locator('#project-filter-course').selectOption('none');
    await templateCodes.getByText(outsideLink.code, {exact:false}).waitFor();
    await page.goto(base + '/play/card#' + code);
    assert.equal(await page.locator('#card-code').inputValue(), code);
    assert.equal(new URL(page.url()).hash, '');

    // Nachladen lässt sich per Tastatur bedienen. Fehlgeschlagene Filter zeigen keine alten Treffer.
    let searchFailed = true;
    await page.route(/\/api\/gallery\?/, async route => {
      const params = new URL(route.request().url()).searchParams;
      if (params.get('q') && searchFailed) {
        await route.fulfill({status:503});
        return;
      }
      const next = params.get('offset') === '1';
      const title = next ? 'Zweites Beispiel' : 'Erstes Beispiel';
      await route.fulfill({json:{
        total:params.get('q') ? 0 : 2,
        categories:[],
        discovery:{groups:[], topics:['grafik']},
        entries:params.get('q') ? [] : [{title, slug:next ? 'zweites' : 'erstes', tags:['grafik','leicht'], page_url:'/p/erstes', github_url:'https://github.com/asbl/example'}],
      }});
    });
    await page.goto(base + '/gallery');
    await page.getByRole('heading', {name:'Erstes Beispiel'}).waitFor();
    const more = page.getByRole('button', {name:'Mehr laden'});
    await more.focus();
    await page.keyboard.press('Enter');
    const next = page.getByRole('heading', {name:'Zweites Beispiel'});
    await next.waitFor();
    assert.equal(await next.evaluate(element => document.activeElement === element), true);
    await page.getByRole('searchbox', {name:'Suche'}).fill('Neue Suche');
    await page.getByText('Die Galerie konnte nicht geladen werden.').waitFor();
    assert.equal(await page.locator('.gallery-card').count(), 0);
    searchFailed = false;
    await page.getByRole('button', {name:'Erneut versuchen'}).click();
    await page.getByText('Keine Beispiele gefunden.').waitFor();
    assert.equal(new URL(page.url()).searchParams.get('q'), 'Neue Suche');
    await page.getByRole('button', {name:'Filter zurücksetzen'}).click();
    await page.getByRole('button', {name:'Grafik'}).click();
    assert.equal(new URL(page.url()).searchParams.get('topic'), 'grafik');
    await page.getByRole('combobox', {name:'Niveau'}).selectOption('leicht');
    await page.reload();
    await page.getByRole('heading', {name:'Erstes Beispiel'}).waitFor();
    assert.equal(await page.locator('#g-level').inputValue(), 'leicht');
    assert.equal(await page.locator('#g-topic').inputValue(), 'grafik');
    assert.equal(await page.locator('#g-trail, #g-trails, .gallery-tasks-link').count(), 0);
    assert.equal(await page.getByText('Code ansehen').count(), 0);
    assert.equal(await page.getByRole('link', {name:'Auf GitHub ansehen'}).count(), 1);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors, []);
    console.log('PASS: Admin-Einstellungen, Klassen, Projektcodes, Zugang, Aufgaben und Zuweisungen. Schüler- und Vorschauabläufe werden mit dem vollständigen Editor geprüft.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
